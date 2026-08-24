"""
api/alerts.py — 报警事件（SOE）后端  ↔  frontend/src/pages/alerts/index.vue

中心侧**不存事件**，靠相邻行掩码 diff 还原 SET/CLEAR。
边缘每行 cache_ring 都带 event_warn / event_alarm 两个 32 位掩码
（★alarm 位是 warn 的子集★，码表见根 ALERT_CODES.md）。

★永远分页、永远限时间窗★——**没有"全部事件"这个接口**。
demo 数据里单台六天就有 16,296 条（锯齿波反复穿阈值）；3000 台真机上，
一个不限量的事件列表会在第一天把浏览器和 ClickHouse 一起拖死。

★这是本模块唯一随历史增长的查询★
其余端点的读取行数都等于"台数"，只有这条按**时间窗**扫。触发线
（台数 × 单台日行数 × 窗口小时 / 24 > 约 1000 万行）与改造方案
（入库时物化 center.alert_soe）见 center_web/README.md 与 TODO.md。
"""
from flask import request

from ..common.db import CH_DB, clamp, run, where_company
from ..common.route import api, page_blueprint
from ..common.scope import scope_company

bp = page_blueprint("alerts")

#: ★复位保持（去抖）：连续这么多拍都不再置位，才认一次"复位"★
#:
#: 报警链路里从来没有滞回/死区这一层，任何**稳态贴着某一级阈值**的量都会每拍翻一次。
#: 实测 T2 的乙炔在 1.58~2.18 之间摆而 danger=2 正落在中间，6 小时 2158 条 SOE
#: （T1/T3 都是 0）。代价不在存储（SOE 是派生的、不落表），在
#: ★同一条事件把真事件刷没了 —— "天天都在告警" ＝ "从不告警"★。
#:
#: ★非对称，而且必须非对称★：置位当拍立即透出（延迟任何一次进入报警都是漏报方向），
#: 只有复位要等。所以这个常数调大调小都不会漏报，只会让"恢复正常"晚几拍显示。
#:
#: ★按"拍"不按"秒"★ ClickHouse 21.8 的 RANGE+INTERVAL 帧对 DateTime64 未实现
#: （实测报错），只能 ROWS —— 而这恰好是对的：真机色谱可能一小时一拍，定成
#: "5 分钟"在那种节奏下等于一拍就放行、完全不过滤。"连续 N 拍正常"在任何采样
#: 节奏下都是同一句话。N=5 的依据：T2 的"连续未置位"游程实测只有 2/3 拍两种，
#: N=4 就够跨过去，取 5 留一拍余量。
#:
#: ★这个数在 `center_sink/clickhouse/schema.sql` 的 alert_events 视图里还有一份★
#: （SQL 里没法 import 常量）。两处不一致 = 页面与人工排查各讲一个故事，
#: 由 `center_web/test/soe_debounce_check.py` 逐字比对守着。
SOE_HOLD_SAMPLES = 5


@bp.route("/api/alerts")
@api
def alert_events():
    where, p = where_company(scope_company())
    station = request.args.get("station")
    transformer = request.args.get("transformer")
    if station:
        where += " AND station_id = {station:String}"
        p["station"] = station
    if transformer:
        where += " AND transformer_id = {transformer:String}"
        p["transformer"] = transformer

    # ★时间窗上限取决于是否下钻到单台★
    # 720h × 3000 台 = 一次页面加载扫掉几千万行。单台明细才准开长窗口。
    # 收窄后必须把**实际生效的 hours** 回给前端由它如实回显 —— 用户选"近 7 天"
    # 却只查了 3 天而界面仍写着 7 天，这个谎恰好谎在 SOE 这条漏报兜底链路上。
    hi = 24 * 30 if transformer else 72
    hours = clamp(request.args.get("hours", 24), 24, hi)
    limit = clamp(request.args.get("limit", 100), 100)
    offset = max(0, int(request.args.get("offset") or 0))

    # ★不查 center.alert_events 视图★
    # 视图把 lagInFrame 算在**全表**上，外层再按 ts 过滤 —— 窗口函数挡住了谓词下推，
    # 于是 `hours=24` 也要读完整张 readings（实测 275,819 行 / 140ms @ 3 台）。
    # 3 台看不出来，3000 台就是这一条查询拖垮页面。所以把窗口内联，先切时间再开窗。
    #
    # 三个必须成对出现的细节：
    #   1) 多扫 1 小时"引子"，外层再收回真实窗口。lagInFrame 对分区首行返回默认值 0，
    #      不留引子的话，**当前正处于告警中**的变压器每次翻页都会在窗口边缘伪造一条
    #      "置位" —— 噪声恰好集中在最该被信任的那批台账上。
    #      （整整一小时无数据的台仍会有这个假事件：属误报方向，本项目可接受。）
    #   2) ROWS BETWEEN 1 PRECEDING：lag(1) 只需要前一行，UNBOUNDED 会把整个分区
    #      物化进窗口帧。
    #   3) ★不加 FINAL★：ReplacingMergeTree 的重复行是同 (c,s,t,ts) 的，掩码相同 →
    #      prev == cur 被下面的 WHERE 滤掉；真实跳变的两行仍然相邻。所以去掉 FINAL
    #      只可能多出事件、不可能漏掉事件 —— 漏报方向是安全的。
    #      实测（表内确有 1,395 行重复键）：FINAL 与非 FINAL 同窗口均为 8,640 条，
    #      且与旧视图的整行指纹逐位相同。
    #   4) ★复位保持（去抖）★ 见 SOE_HOLD_SAMPLES 的注释。diff 的不是原始掩码，
    #      而是最近 N 拍的按位或：置位当拍透出，复位要连续 N 拍不再置位才认账。
    #      ★保持窗是向后看的★（N-1 PRECEDING），所以它和上面那 1 小时"引子"天然
    #      配合 —— 引子里的行只用来喂保持窗与 lag，不会被外层的时间收窄放出来。
    #      前提：引子要够 N 拍。5s 一拍时 1 小时 = 720 拍，绰绰有余；真机若是
    #      一小时一拍，引子只有 1 拍 —— 那时窗口边缘最多多出一条 SET（误报方向）。
    rows = run(f"""
        SELECT company_id, station_id, transformer_id, ts,
               prev_warn, event_warn, prev_alarm, event_alarm
        FROM (
            SELECT company_id, station_id, transformer_id, ts, event_warn, event_alarm,
                   lagInFrame(event_warn)  OVER w AS prev_warn,
                   lagInFrame(event_alarm) OVER w AS prev_alarm
            FROM (
                SELECT company_id, station_id, transformer_id, ts,
                       -- ★groupBitOr 不是 max★：掩码是位集合，max(2,16777216)
                       -- 会把 bit1 悄悄丢掉。
                       groupBitOr(event_warn)  OVER h AS event_warn,
                       groupBitOr(event_alarm) OVER h AS event_alarm
                FROM {CH_DB}.readings
                WHERE {where} AND ts > now() - INTERVAL {hours + 1} HOUR
                WINDOW h AS (PARTITION BY company_id, station_id, transformer_id
                             ORDER BY ts ASC
                             ROWS BETWEEN {SOE_HOLD_SAMPLES - 1} PRECEDING AND CURRENT ROW)
            )
            WINDOW w AS (PARTITION BY company_id, station_id, transformer_id
                         ORDER BY ts ASC ROWS BETWEEN 1 PRECEDING AND CURRENT ROW)
        )
        WHERE (event_warn != prev_warn OR event_alarm != prev_alarm)
          AND ts > now() - INTERVAL {hours} HOUR
        ORDER BY ts DESC
        LIMIT {limit} OFFSET {offset}
    """, p)
    return {"hours": hours, "limit": limit, "offset": offset, "rows": rows}
