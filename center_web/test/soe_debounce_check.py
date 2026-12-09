#!/usr/bin/env python3
"""soe_debounce_check.py — 报警 SOE 去抖（复位保持）回归

═══════════════════════════════════════════════════════════════════════════
★这个测试存在的唯一理由：同一份派生逻辑写了两遍★
═══════════════════════════════════════════════════════════════════════════
中心侧不存报警事件，靠"相邻行掩码 diff"现算。而它有**两个实现**：

  · `center_sink/di/schema.sql` 的 `center.alert_events` 视图 —— 人工排查用；
  · `center_web/api/alerts.py` 内联的那段 SQL           —— 页面用（视图挡谓词下推，
    3000 台会把页面拖死，所以页面必须自己内联、先切时间再开窗）。

两处分头改的表现是：**页面清爽了、人工排查还在刷屏**（或反过来），而且
不会有任何报错 —— 两边都"能跑、有结果"，只是讲的不是同一个故事。
TODO 里记着它们曾**手工**对过一次账（同 24h 窗口 8639 条、指纹逐位相同）；
加了去抖之后分叉面翻倍，手工对账不能再算数了。

═══════════════════════════════════════════════════════════════════════════
★怎么测：临时库 + 独立的 Python 参考实现★
═══════════════════════════════════════════════════════════════════════════
① 建一个**一次性数据库** `center_soe_test`（表就叫 readings，好让 alerts.py 的
   SQL 原样指过来），灌一段人工构造的波形，跑完就 DROP。
   ★绝不碰 center.readings★ —— 本项目有过 `DROP TABLE center.readings` 的事故记录。
② 两段 SQL 都**从源文件里抠出来跑**，不在测试里另抄一份：
   抄一份的话，源文件改了而测试照旧通过，正是它要防的那种失效。
③ 期望值由本文件里一个二十行的 Python 参考实现算出来 —— 独立于 SQL。
   只对比"两段 SQL 彼此相等"是不够的：两边一起写错时它照样绿。

═══════════════════════════════════════════════════════════════════════════
★波形里每一段都在钉一条具体的召回性质★
═══════════════════════════════════════════════════════════════════════════
  A 抖动段    → 只该有 1 条 SET，不该有 CLEAR      （现场刷屏的那个场景）
  B 真复位段  → 连续 N 拍正常之后，CLEAR 必须出现  （★去抖不能把复位吃掉★）
  C 持续报警  → SET 必须在**第一拍**出现           （★绝不延迟进入报警★）
  D 换位段    → 相邻两拍是不同的位                 （★groupBitOr 不是 max★：
                                                    max(2,16777216) 会吞掉 bit1）
"""
import os
import re
import sys
import datetime

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

TEST_DB = "center_soe_test"

# ★口令不写进仓库★ 由环境变量或凭据文件给：
#     export DI_PASSWORD=...   或   . /etc/dga/center-web.env
# ★缺口令时明确退出，不静默跳过★ —— 静默跳过的测试和通过的测试在汇总里长得
# 一模一样，而这份测试守的是 SOE 去抖会不会把复位吃掉（B 段），
# 那条一旦回归，现场看到的是"报警永远不消"，没有任何一行报错。
if not os.environ.get("DI_PASSWORD"):
    print("✗ 未配置 DI_PASSWORD —— 本测试需要一个可建库的 DI 库 账号。")
    print("  给法：export DI_PASSWORD=...  或  . /etc/dga/center-web.env")
    print("  ★这是「没跑」，不是「通过」★")
    sys.exit(2)

os.environ["DI_DB"] = TEST_DB          # ★必须在 import db 之前★

#: "线上"那份视图/数据在哪个库 —— ★只读用途★（SHOW CREATE VIEW、⑤ 的真实数据对照）。
#: 默认 center。做成可覆盖，是为了能在没有 center 库的实例（如隔离测试实例）上，
#: 拿一个刚用 db_schema 部署出来的库当"线上"，把这些对账真跑起来。
#: ★建表/删库永远只用 TEST_DB，不受它影响★
LIVE_DB = os.environ.get("DI_LIVE_DB", "center")
from center_web.common import db                                    # noqa: E402
from center_web.api.alerts import SOE_HOLD_SAMPLES                  # noqa: E402

# ★这条断言挡的是"测试跑到生产库上去"★
# 上面那行 os.environ["DI_DB"] 与 db.py 里读环境变量的那行**必须同名**。
# 一旦哪次改名只改了一边（比如 DI_DB 改成别的而这里没跟上），db.DI_DB 会**静默
# 回落到默认值 center** —— 而本文件接下来要 DROP/CREATE 一串表和视图。
# 那就是 2026 年那次 `DROP TABLE center.readings` 的翻版：没有报错，只有数据没了。
assert db.DI_DB == TEST_DB, (
    f"★拒绝运行★ 期望测试库 {TEST_DB}，实际 db.DI_DB={db.DI_DB!r}。"
    "说明环境变量名两边对不上了，再跑下去会在生产库上建表删表。")

SCHEMA_SQL = os.path.join(_ROOT, "center_sink", "di", "schema.sql")
ALERTS_PY = os.path.join(_ROOT, "center_web", "api", "alerts.py")

BIT1 = 2            # 某个低位（气体越限类）
BIT24 = 16777216    # ALERT_KEYGAS_DANGER —— 中心据它筛高危

_pass = _fail = 0


def chk(cond, msg):
    global _pass, _fail
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if cond:
        _pass += 1
    else:
        _fail += 1


def hdr(t):
    print("\n" + "─" * 74 + f"\n{t}\n" + "─" * 74)


# ── 波形 ─────────────────────────────────────────────────────────────────────
# 5 秒一拍。★第 0 拍必须是 0★：两段 SQL 对"分区首行"的处理都是 prev 默认 0，
# 首行若已置位，一边会吐 0→X 的 SET 而另一边（带引子时）不会，那是**测试自造**
# 的差异，不是产品差异。
def waveform():
    m = []
    m += [0] * 3                                  # 静默
    for _ in range(3):                            # A 抖动：1 拍置位 + 3 拍正常
        m += [BIT24 | BIT1, 0, 0, 0]
    m += [0] * 10                                 # B 真复位：连续 10 拍正常
    m += [BIT1] * 8                               # C 持续报警（从第一拍就该有 SET）
    m += [BIT24, BIT1, BIT24, BIT1]               # D 相邻两拍换位（max 会吞位）
    m += [0] * 10                                 # 收尾：让 D 也能复位
    return m


def reference(masks, n):
    """参考实现：最近 n 拍按位或（保持），再对相邻值 diff。

    ★与 SQL 无关地写一遍★ —— 它是"我们想要什么"的定义，SQL 只是实现。
    """
    held, prev, out = [], 0, []
    for i, _ in enumerate(masks):
        held.append(0)
        for k in range(max(0, i - n + 1), i + 1):
            held[i] |= masks[k]
    for i, h in enumerate(held):
        if h != prev:
            out.append((i, prev, h))
        prev = h
    return out


# ── 从源文件里抠 SQL ─────────────────────────────────────────────────────────
def view_sql(table):
    """schema.sql 里 alert_events 视图的 SELECT 体，表名换成临时表。"""
    src = open(SCHEMA_SQL, encoding="utf-8").read()
    m = re.search(r"CREATE VIEW IF NOT EXISTS center\.alert_events AS\s*(.*?);\s*$",
                  src, re.S | re.M)
    if not m:
        raise SystemExit("schema.sql 里找不到 alert_events 视图定义 —— "
                         "★视图改了名或换了写法，本测试必须跟着改★")
    body = m.group(1)
    if "center.readings" not in body:
        raise SystemExit("视图体里没有 center.readings，无法重定向到临时表")
    return body.replace("center.readings", table)


def api_sql(table, hours):
    """alerts.py 里那段内联 SQL，按 f-string 求值（表名/参数换成测试值）。"""
    src = open(ALERTS_PY, encoding="utf-8").read()
    m = re.search(r'rows = run\(f"""(.*?)""",', src, re.S)
    if not m:
        raise SystemExit("alerts.py 里找不到那段内联 SQL —— ★它改了写法，本测试必须跟着改★")
    tmpl = m.group(1)
    ns = {"DI_DB": table.rsplit(".", 1)[0], "where": "1=1", "hours": hours,
          "limit": 10000, "offset": 0, "SOE_HOLD_SAMPLES": SOE_HOLD_SAMPLES}
    # 源里写的是 {DI_DB}.readings；临时库的表也叫 readings，天然对上
    return eval('f"""' + tmpl.replace('"""', '') + '"""', {}, ns)


def q(sql):
    """查询走**生产的那条只读通道**（common/db.py）—— 连它的 settings 一起测到。"""
    return db.run(sql)


def ddl(sql):
    """建表/灌数/删库。★不走 db.py★：那是只读展示层，给它加 DDL 能力是开错门；
    而且它会把 `database=` 指到还不存在的临时库上（第一版就栽在这）。"""
    import urllib.parse
    import urllib.request
    url = db.DI_URL + "/?" + urllib.parse.urlencode(
        {"user": db.DI_USER, "password": db.DI_PASSWORD, "database": "default"})
    req = urllib.request.Request(url, data=sql.encode("utf-8"), method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8", "replace")


def main():
    print("=" * 74)
    print("报警 SOE 去抖（复位保持）回归")
    print("=" * 74)

    hdr("① 两处实现的保持拍数必须一致（SQL 里没法 import 常量）")
    sch = open(SCHEMA_SQL, encoding="utf-8").read()
    m = re.search(r"ROWS BETWEEN (\d+) PRECEDING AND CURRENT ROW\s*--\s*SOE_HOLD_SAMPLES", sch)
    chk(m is not None,
        "schema.sql 的保持窗带着 SOE_HOLD_SAMPLES 标记（改了窗口忘了标记，这里就断）")
    if m:
        chk(int(m.group(1)) + 1 == SOE_HOLD_SAMPLES,
            f"schema.sql 的 {m.group(1)} PRECEDING == alerts.py 的 "
            f"SOE_HOLD_SAMPLES={SOE_HOLD_SAMPLES} - 1"
            " —— ★两处不一致 = 页面与人工排查各讲一个故事★")

    hdr("①′ ★线上那份视图也得是新的★（第三份拷贝，最容易被忘）")
    # schema.sql 写的是 `CREATE VIEW IF NOT EXISTS` —— 对**已存在**的视图它是
    # 静默空操作：重跑 schema.sql 不报错、不生效，线上留着旧的无去抖版本。
    # 于是"两处一起改"变成了三处，而第三处（部署态）没有任何东西守。
    # ★重新部署这个视图必须先 DROP 再 CREATE★（同 DI 库-mv-frozen-select 那条坑的普通视图版）。
    # ★LIVE_DB 在文件开头定义★（DI_LIVE_DB，默认 center）
    live = ddl(f"SHOW CREATE VIEW {LIVE_DB}.alert_events")
    chk("groupBitOr" in live,
        "线上视图里有 groupBitOr —— ★没有就是 schema.sql 改了但没重新部署★"
        "（CREATE VIEW IF NOT EXISTS 对已存在的视图是静默空操作，必须先 DROP）")
    lm = re.search(r"ROWS BETWEEN (\d+) PRECEDING AND CURRENT ROW", live)
    chk(lm is not None and int(lm.group(1)) + 1 == SOE_HOLD_SAMPLES,
        f"线上视图的保持窗 = {lm.group(1) if lm else '无'} PRECEDING，"
        f"与 SOE_HOLD_SAMPLES={SOE_HOLD_SAMPLES} 对得上")

    masks = waveform()
    exp = reference(masks, SOE_HOLD_SAMPLES)

    hdr(f"② 造临时库 {TEST_DB}（★一次性，跑完 DROP，绝不碰 center.readings★）")
    ddl(f"DROP DATABASE IF EXISTS {TEST_DB}")
    ddl(f"CREATE DATABASE {TEST_DB}")
    ddl(f"""
        CREATE TABLE {TEST_DB}.readings (
            company_id LowCardinality(VARCHAR), station_id LowCardinality(VARCHAR),
            transformer_id LowCardinality(VARCHAR), ts datetimep(3,'UTC'),
            device_id LowCardinality(VARCHAR),
            event_warn UInt32, event_alarm UInt32, ingest_ts datetimep(3,'UTC')
        ) ENGINE = DedupSkStore(ingest_ts)
        SORT BY (company_id, station_id, transformer_id, ts)""")

    # 全部落在最近半小时内，好让 alerts.py 的时间窗收得住
    t0 = datetime.datetime.utcnow() - datetime.timedelta(seconds=5 * len(masks) + 60)
    vals = []
    for i, mk in enumerate(masks):
        ts = (t0 + datetime.timedelta(seconds=5 * i)).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        vals.append(f"('C','S','TX','{ts}','dev',{mk},{mk},'{ts}')")
    ddl(f"INSERT INTO {TEST_DB}.readings VALUES " + ",".join(vals))
    print(f"  灌入 {len(masks)} 拍（5 秒一拍），期望事件 {len(exp)} 条")

    try:
        hdr("③ 两段 SQL 都从源文件抠出来跑，且都必须等于参考实现")
        idx_of = {}
        for i, mk in enumerate(masks):
            ts = (t0 + datetime.timedelta(seconds=5 * i)).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            idx_of[ts] = i

        def norm(rows):
            out = []
            for r in rows:
                ts = str(r["ts"])[:23]
                out.append((idx_of.get(ts, -1), int(r["prev_alarm"]), int(r["event_alarm"])))
            return sorted(out)

        v_rows = norm(q(view_sql(f"{TEST_DB}.readings")))
        a_rows = norm(q(api_sql(f"{TEST_DB}.readings", hours=24)))
        want = sorted(exp)

        chk(v_rows == want,
            f"视图（schema.sql）== 参考实现（{len(v_rows)} vs {len(want)} 条）"
            + ("" if v_rows == want else f"\n      视图={v_rows}\n      期望={want}"))
        chk(a_rows == want,
            f"页面 SQL（alerts.py）== 参考实现（{len(a_rows)} vs {len(want)} 条）"
            + ("" if a_rows == want else f"\n      页面={a_rows}\n      期望={want}"))
        chk(v_rows == a_rows, "★两段 SQL 逐行相等★（这条一红就是两处分头改了）")

        hdr("④ 波形里每一段钉的那条召回性质")
        # A 抖动段：3~14 拍。只该有第 3 拍那一条 SET，中间不该有 CLEAR
        a_seg = [e for e in want if 3 <= e[0] <= 14]
        chk(len(a_seg) == 1 and a_seg[0][0] == 3 and a_seg[0][1] == 0,
            f"A 抖动段（3 拍置位 / 每次只隔 3 拍正常）只产生 1 条 SET：{a_seg}"
            " —— ★这就是现场刷屏的那个场景★")

        # B 真复位段：最后一次置位在第 14 拍，连续正常之后必须出现 CLEAR
        clears = [e for e in want if e[2] == 0]
        chk(len(clears) >= 1, f"B 真复位段确实产生了 CLEAR：{clears[:2]}"
                              " —— ★去抖绝不能把复位整个吃掉★")
        if clears:
            first_clear = clears[0][0]
            chk(first_clear == 11 + SOE_HOLD_SAMPLES,
                f"CLEAR 落在最后一次置位（第 11 拍）之后正好 {SOE_HOLD_SAMPLES} 拍"
                f"（实得第 {first_clear} 拍）")

        # C 持续报警：第 25 拍开始持续置 BIT1，SET 必须在**第一拍**出现
        c_start = 3 + 12 + 10
        c_set = [e for e in want if e[0] == c_start]
        chk(len(c_set) == 1 and (c_set[0][2] & BIT1),
            f"C 持续报警的 SET 出现在第一拍（第 {c_start} 拍）：{c_set}"
            " —— ★置位一拍都不许延迟，那是漏报方向★")

        # D 换位段：相邻两拍分别是 BIT24 / BIT1，保持后必须两位都在
        both = [e for e in want if (e[2] & BIT1) and (e[2] & BIT24)]
        chk(len(both) >= 1,
            f"D 换位段保持后同时含 bit1 与 bit24：{both[:2]}"
            " —— ★用 max 而不是 groupBitOr 的话 max(2,16777216) 会把 bit1 吞掉★")

        hdr(f"⑤ 去抖对真实数据的效果（{LIVE_DB}.readings，只读）")
        real = db.run(f"""
            SELECT countIf(event_alarm != prev_raw) AS raw,
                   countIf(h != prev_h)             AS held
            FROM (
              -- ★窗口函数必须是**裸列**★ 21.8 不接受把 lagInFrame(...) 直接写进
              -- 比较表达式再取别名（实测 Unknown identifier）；得先当列算出来再比。
              SELECT event_alarm, h,
                     lagInFrame(event_alarm) OVER w AS prev_raw,
                     lagInFrame(h)           OVER w AS prev_h
              FROM (
                SELECT ts, transformer_id, event_alarm,
                       groupBitOr(event_alarm) OVER (
                         PARTITION BY transformer_id ORDER BY ts
                         ROWS BETWEEN {SOE_HOLD_SAMPLES - 1} PRECEDING AND CURRENT ROW) AS h
                FROM {LIVE_DB}.readings
                WHERE transformer_id = 'T2' AND ts > now() - INTERVAL 6 HOUR)
              WINDOW w AS (PARTITION BY transformer_id ORDER BY ts
                           ROWS BETWEEN 1 PRECEDING AND CURRENT ROW))""")
        if real:
            raw, held = int(real[0]["raw"]), int(real[0]["held"])
            print(f"  T2 近 6 小时：去抖前 {raw} 条 → 去抖后 {held} 条")
            chk(held < raw or raw == 0,
                f"去抖确实压下来了（{raw} → {held}）"
                if raw else "T2 近 6 小时本来就没有跳变（演示数据可能已改）")
    finally:
        ddl(f"DROP DATABASE IF EXISTS {TEST_DB}")
        print(f"\n  临时库 {TEST_DB} 已删除")

    print("\n" + "=" * 74)
    print(f"通过 {_pass} / 失败 {_fail}")
    print("=" * 74)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
