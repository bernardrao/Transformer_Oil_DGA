"""从 cache_ring 取"当前值"与"趋势" —— 8 个页面共用。

★为什么集中在这里★ 每页各写一遍 SQL，就会有人写出
`GROUP BY device_id` 求最新（整环 300 万行扫描）或者漏掉 LIMIT。
这两种错误在 3 台 / 演示库上都跑得飞快，现场才暴露。
"""

import datetime as _dt
from typing import Any, Dict, List, Optional

from .db import MAX_LIMIT, QueryError, clamp, ring_columns, run

# 时间窗上限：参考界面最长就是"最近一个月"。
MAX_HOURS = 24 * 30


def _quote(cols: List[str]) -> str:
    known = set(ring_columns())
    bad = [c for c in cols if c not in known]
    if bad:
        # ★点名写错要报错，不能悄悄返回 NULL★
        # 返回 NULL 会被界面渲染成"—"，与"传感器没接"完全一样，没人会去查。
        raise QueryError(f"环里没有这些列：{', '.join(bad)}（本机冻结清单未包含）")
    return ", ".join(f'"{c}"' for c in cols)


def latest(device: str, cols: List[str]) -> Optional[Dict[str, Any]]:
    """某台的最新一行。

    ★靠 idx_ring_seq 倒序早停★：seq 是单调递增的传输序，环写满一圈后
    slot 复用但 seq 继续增长，所以 `ORDER BY seq DESC` 永远是"最新在前"。
    加了 LIMIT 1 之后，SQLite 沿索引倒着走、命中第一条该设备的行就停。
    """
    # cols 可以为空（system 页只要时刻与报警位），此时不能留下多余的逗号
    extra = f", {_quote(cols)}" if cols else ""
    rows = run(
        f"SELECT seq, ts, quality_mask, event_warn, event_alarm{extra} "
        "FROM cache_ring WHERE device_id = :dev ORDER BY seq DESC LIMIT 1",
        {"dev": device},
    )
    return rows[0] if rows else None


def trend(device: str, cols: List[str], hours: int, buckets: int = 240
          ) -> Dict[str, Any]:
    """时间窗内的趋势，按等距时间桶聚合。

    ★读取行数随"请求的窗口"增长，不随环容量增长★ —— 这是本模块的判据。
    生产节拍（15 分钟一拍）下，一个月 = 2,880 行/台，微不足道。
    ⚠️ 演示环境的节拍快得多（约 5 秒一拍），同样的"最近一个月"会扫到几十万行，
    看起来慢 —— 那是演示数据源的节拍造成的，不是这条查询的问题。

    桶内取平均。★桶内全 NULL 就是 NULL，不补 0★（AVG 会自动忽略 NULL，
    全 NULL 时返回 NULL，正是要的行为）。
    """
    hours = clamp(hours, 24, MAX_HOURS)
    buckets = clamp(buckets, 240, MAX_LIMIT)
    since = (_dt.datetime.now(_dt.timezone.utc)
             - _dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    # 桶宽（秒）。用 strftime('%s') 把 ISO8601 转 epoch 再整除。
    width = max(1, hours * 3600 // buckets)
    aggs = ", ".join(f'AVG("{c}") AS "{c}"' for c in cols)
    _quote(cols)   # 仅做列名校验

    rows = run(
        f"SELECT MIN(ts) AS ts, {aggs}, "
        f"       MAX(event_warn) AS event_warn, MAX(event_alarm) AS event_alarm, "
        f"       COUNT(*) AS n "
        "FROM cache_ring "
        "WHERE device_id = :dev AND ts >= :since "
        f"GROUP BY CAST(strftime('%s', substr(ts,1,19)) AS INTEGER) / {width} "
        "ORDER BY ts ASC",
        {"dev": device, "since": since},
    )
    return {"hours": hours, "bucket_sec": width, "rows": rows}


def unavailable(subsystem: str, reason: str) -> Dict[str, Any]:
    """★声明式的"不可用"，不是空数组★

    参考界面里局放/振动/负荷都是完整页面，而我们**没有采集点位**。
    如果这些端点返回 `[]` 或 `{"rows": []}`，三种状态会渲染成同一个样子：
        ① 子系统未接入（今天的真实状态）
        ② 已接入但通信中断 / 本轮没数据
        ③ 后端挂了
    今天 ① 无害，但等局放真接上、某天链路断了，页面还是显示"暂无数据",
    没有人会去查 —— 那就是**我们亲手造的静默失效通道**。

    所以这里返回 available=false + 明确的 reason，界面渲染这句话本身。
    `available` 写进 contract.py，将来翻成 true 是一次**显式的契约变更**，
    contract_check 会盯着它，不会悄悄漂移。
    """
    return {"available": False, "subsystem": subsystem, "reason": reason,
            "rows": []}
