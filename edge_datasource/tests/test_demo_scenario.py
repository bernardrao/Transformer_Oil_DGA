#!/usr/bin/env python3
"""test_demo_scenario.py — 模拟源的演示场景**真的会产生报警事件**吗

═══════════════════════════════════════════════════════════════════════════
这条测试守的是什么
═══════════════════════════════════════════════════════════════════════════
2026-12-09 实测：三台变压器的数字一直在动、链路全绿、systemctl 全绿，
而 `center.alert_events` 整表为空、中心 SOE 页一片空白。原因是
★报警掩码按**类别**编码★（bit1 = 五种气体任一越阈），所以

        "测点的数字在变" ≠ "掩码在变" ≠ "有 SOE 事件"

原来那套 20 秒锯齿的振幅恰好让三台的掩码都几乎恒定：
T1 恒 0、T3 的 c2h4>50 / 总烃≥150 / 油温≥85 全程成立、只有 T2 的乙炔
跨 danger=2 那一下会动一次。于是演示环境装完是"空的"，★而且不报错★ ——
页面只说"没有数据"，看不出是真没事件还是链路断了。

于是加了 `DGA_SCENARIO=tour`。本测试钉的就是它：**掩码确实在动**。

═══════════════════════════════════════════════════════════════════════════
为什么要绕这么一圈（dump → C++ 评估器 → Python 只做 diff）
═══════════════════════════════════════════════════════════════════════════
链条上有三样东西，本测试一样都不复制：

  ① 测点取值     跑真的 `dga_61850_server`，用它的 DGA_DUMP_SEC 模式
                 （只算不发、不开端口）。★dump 与实跑共用 scenarioValues()★，
                 所以验的就是现场跑的那份。
  ② 阈值 + 判据  交给真的 `alert_fixture_dump`，它调采集器自己的
                 `evaluateAlerts()`，阈值走采集器自己的 stack.json 解析路径。
                 ★绝不在 Python 里再写一份判据★ —— 那就成了第二套口径，
                 而漂移的表现是"采集器判了告警、测试说没事"。
  ③ SOE 去抖     Python 只做这一层：最近 5 拍按位或 + 相邻行 diff，
                 与 center_sink/di/schema.sql 的 alert_events 视图同构。

少任何一环，这条测试就会变成"自己跟自己对账"。

用法：python3 edge_datasource/tests/test_demo_scenario.py
      缺二进制时 ★退出码 2 并明说"没跑"★，不算通过。
"""
import json
import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))

#: 产物树。与 install.sh / stack.sh 同名同义（IC_OUT / IC_BUILD）。
IC_OUT = os.environ.get("IC_OUT", "/projects/91_transformer_algorithm")
IC_BUILD = os.environ.get("IC_BUILD", os.path.join(IC_OUT, "build"))

SIM = os.path.join(IC_BUILD, "dga_61850_server")
EVAL = os.path.join(IC_BUILD, "alert_fixture_dump")
STACK = os.path.join(_ROOT, "edge_collector", "config", "stack.json")

def _read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


#: ★这三个数一个都不在本文件里写死★ 写死的话它们就是"第二份口径"：
#: 哪天视图把 ROWS BETWEEN 4 PRECEDING 改成 9、或者 poll_interval 从 5 秒
#: 改成 60 秒，本测试照样用老数算、照样全绿，而现场的事件数早就变了。
#: 解析失败就直接 die_not_run —— ★"读不到" 不许退化成 "用默认值"★。
def _poll_sec():
    """采集器的 poll_interval。一拍 = 一行 cache_ring = SOE 的一个采样。"""
    import json as _j
    d = _j.loads(_read(STACK))
    vals = {dv["iec61850"]["poll_interval"] for dv in d["devices"]
            if dv.get("iec61850")}
    if len(vals) != 1:
        die_not_run(f"三台的 poll_interval 不一致：{vals} —— "
                    "SOE 去抖是按**拍**算的，节奏不同就没有单一的"
                    "「几秒钟等于 5 拍」，这条测试的前提不成立")
    return float(vals.pop())


def _hold_samples():
    """SOE_HOLD_SAMPLES：从视图的 `ROWS BETWEEN n PRECEDING` 反推（n+1）。"""
    import re as _r
    s = _read(os.path.join(_ROOT, "center_sink", "di", "schema.sql"))
    m = _r.search(r"ROWS\s+BETWEEN\s+(\d+)\s+PRECEDING\s+AND\s+CURRENT\s+ROW", s)
    if not m:
        die_not_run("schema.sql 里找不到 alert_events 的 "
                    "`ROWS BETWEEN n PRECEDING`（去抖窗口）")
    return int(m.group(1)) + 1


def _knots():
    """模拟源的 TOUR_KNOTS。"""
    import re as _r
    s = _read(os.path.join(_ROOT, "edge_datasource", "src", "dga_61850_server.c"))
    m = _r.search(r"#define\s+TOUR_KNOTS\s+(\d+)", s)
    if not m:
        die_not_run("dga_61850_server.c 里找不到 #define TOUR_KNOTS")
    return int(m.group(1))

_fail = 0
_pass = 0


def chk(cond, msg):
    global _fail, _pass
    if cond:
        _pass += 1
        print(f"      \033[0;32m✓\033[0m {msg}")
    else:
        _fail += 1
        print(f"      \033[0;31m✗ {msg}\033[0m")


def hdr(t):
    print(f"\n  \033[0;36m{t}\033[0m")


def die_not_run(msg):
    """★"没跑"必须与"通过"分得开★ 退出码 2，而且话说明白。"""
    print(f"\033[0;31m✗ {msg}\033[0m")
    print("  ★这是「没跑」，不是「通过」★")
    sys.exit(2)


# ── ① 跑真的模拟源 + 真的评估器 ─────────────────────────────────────────────
def masks(scenario, step_sec, seconds):
    """→ {tx: [(t, warn, alarm), …]}，掩码由**采集器自己那份评估器**算出。"""
    env = dict(os.environ,
               DGA_SCENARIO=scenario,
               DGA_TOUR_STEP_SEC=str(step_sec),
               DGA_DUMP_SEC=str(seconds),
               DGA_DUMP_STEP=str(POLL_SEC))
    csv = subprocess.run([SIM], env=env, capture_output=True, text=True)
    if csv.returncode != 0:
        die_not_run(f"模拟源 dump 失败（退出 {csv.returncode}）：{csv.stderr.strip()[:300]}")
    ev = subprocess.run([EVAL, STACK, "/dev/stdin"], input=csv.stdout,
                        capture_output=True, text=True)
    if ev.returncode != 0:
        die_not_run(f"alert_fixture_dump 失败：{ev.stderr.strip()[:300]}")
    out = {}
    for row in json.loads(ev.stdout):
        # 标签形如 补充-tour-T2-t=004200.0
        parts = row["label"].split("-")
        tx = parts[2]
        t = float(parts[3].split("=")[1])
        out.setdefault(tx, []).append((t, row["event_warn"], row["event_alarm"]))
    for v in out.values():
        v.sort(key=lambda r: r[0])
    return out


# ── ② SOE：与 alert_events 视图同构 ────────────────────────────────────────
def soe(rows):
    """最近 HOLD 拍按位或 → 相邻行 diff。

    ★必须是按位或，不能取最大值★ max(2, 16777216)=16777216 会把 bit1 悄悄
    丢掉 —— 掩码是位集合。（schema.sql 里同一句话。）
    首行的 prev 默认 0：若首行即在报警，会产出一条 0→X 的 SET（保守，
    不隐藏既存报警），与视图的 lagInFrame 默认值一致。
    """
    out = []
    prev = (0, 0)
    for i, (t, w, a) in enumerate(rows):
        lo = max(0, i - (HOLD - 1))
        hw = ha = 0
        for _, ww, aa in rows[lo:i + 1]:
            hw |= ww
            ha |= aa
        held = (hw, ha)
        if held != prev:
            # 新增了位 → SET（进入/升级报警）；只减位 → CLEAR（恢复）
            kind = "SET" if (hw & ~prev[0]) or (ha & ~prev[1]) else "CLEAR"
            out.append((t, kind, prev, held))
        prev = held
    return out


def bits(m):
    return sorted(i for i in range(32) if m >> i & 1)


def show(events):
    """★warn 和 alarm 都要打★ 只打 warn 的话，"某个量从一级升到二级"这种
    跳变会显示成 `[0,1] → [0,1]`（看起来没变），因为变的是 alarm 那条掩码。
    排查时会以为测试在报假事件。"""
    for t, kind, prev, held in events:
        print(f"        t={t:7.0f}s {kind:5s} "
              f"warn {bits(prev[0])}→{bits(held[0])}  "
              f"alarm {bits(prev[1])}→{bits(held[1])}")


# ══════════════════════════════════════════════════════════════════════════
if not os.access(SIM, os.X_OK):
    die_not_run(f"没有可执行的模拟源 {SIM}\n"
                f"  编一下：bash {_ROOT}/scripts/install.sh build_datasource")
if not os.access(EVAL, os.X_OK):
    die_not_run(f"没有可执行的 {EVAL}\n"
                f"  编一下：cd {IC_BUILD} && cmake --build . --target alert_fixture_dump")
if not os.path.isfile(STACK):
    die_not_run(f"没有 {STACK}（阈值从这里读，★不在本测试里内置任何阈值数字★）")

#: 一拍几秒（采集器 stack.json）、几拍算复位（视图的去抖窗）、一轮几个台阶（C 源）
POLL_SEC = _poll_sec()
HOLD = _hold_samples()
KNOTS = _knots()
print(f"口径（都是从源文件读的，本文件不写死）："
      f"poll_interval={POLL_SEC:g}s  SOE_HOLD_SAMPLES={HOLD}  TOUR_KNOTS={KNOTS}")

STEP = 600.0                       # 模拟源的默认台阶
CYCLE = STEP * KNOTS               # 一轮 = 5400 秒 = 90 分钟
print(f"场景 tour：台阶 {STEP:.0f}s × {KNOTS} = 一轮 {CYCLE/60:.0f} 分钟；"
      f"按 {POLL_SEC:.0f}s 一拍采样，去抖 HOLD={HOLD}（≈{POLL_SEC*HOLD:.0f}s）")

M = masks("tour", STEP, CYCLE * 2)          # 跑两轮，验周期性
E = {tx: soe(rows) for tx, rows in M.items()}

hdr("① alarm ⊆ warn（全系统都靠这条不变量）")
bad = [(tx, t, w, a) for tx, rows in M.items() for t, w, a in rows if a & ~w]
chk(not bad, f"每一行的 event_alarm 都是 event_warn 的子集"
             f"（{len(bad)} 行违反）{bad[:2]}")

# ★只许出现这几位★ 这条钉的是模拟源里那组"恒定正常"的辅助量常数（AUX[]）：
# CO/CO2 = 120/1500 = 0.08，而 co_over_co2 的 alarm 是 0.1 —— ★只差 0.02★。
# 谁把 CO2 调成 1100，现场就会多一个**永久置位**的 bit6（纤维素降解），
# 而没有任何东西会报出来：掩码里多一位，页面只是多亮一个灯。
# 允许的位：0 乙炔检出 / 1 特征气体越限 / 3 总烃 / 8 油温 / 24 第三级 / 25 第四级
ALLOWED = {0, 1, 3, 8, 24, 25}
seen_all = set()
for rows in M.values():
    for _, w, a in rows:
        seen_all |= set(bits(w)) | set(bits(a))
extra = sorted(seen_all - ALLOWED)
chk(not extra,
    f"掩码里只出现预期的位 {sorted(seen_all)}（多出来的：{extra}）—— "
    "多一位就说明某个'恒定正常'的辅助量越线了："
    "bit2 质量/bit4 含气量/bit5 CO/bit6 纤维素比值/bit7 TDCG/"
    "bit9 油位/bit10 微水/bit16-17 接地电流")

hdr("② T1 是干净的正常台：一个事件都不该有")
# ★这台的价值就是"不报"★ 演示屏上必须有一台始终安静的，否则没法说明
# "报警"和"背景噪声"的区别；它也是"误报有没有被引入"的对照。
t1 = E.get("T1", [])
chk(len(t1) == 0, f"T1 的 SOE 事件数 = {len(t1)}（应为 0）"
                  + (f" ← 多出来的：{t1[:3]}" if t1 else ""))
chk(all(w == 0 and a == 0 for _, w, a in M.get("T1", [])),
    "T1 的掩码全程为 0（乙炔恒 0、其余在正常带内）")

hdr("③ T2 局放：严重度梯子**逐级**走完，每一级一个事件")
t2 = E.get("T2", [])
sets2 = [e for e in t2 if e[1] == "SET"]
clears2 = [e for e in t2 if e[1] == "CLEAR"]
show(t2)
# 一轮里乙炔跨 检出/warn/alarm/danger/trip 五道线 → 至少 5 次 SET；跑两轮 ≥10
chk(len(sets2) >= 10, f"两轮共 {len(sets2)} 次 SET（每轮应 ≥5：检出/一级/二级/三级/四级）")
chk(len(clears2) >= 1, f"有 CLEAR 事件（{len(clears2)} 次）—— "
                       "检修复原那一段必须能退回正常")
# 逐级升级：每次 SET 都必须**新增**位，且第一轮里出现过 bit24 和 bit25
seen = set()
for _, kind, _, held in t2:
    if kind == "SET":
        seen |= set(bits(held[0]))
chk(24 in seen, "出现过 bit24（到达阈值梯子第 3 级）")
chk(25 in seen, "出现过 bit25（第 4 级）—— ★这一级默认几乎全未标定，"
                "乙炔是少数标到 trip 的量，演示里必须走到★")
chk(1 in seen and 0 in seen, "出现过 bit0(乙炔检出) 与 bit1(特征气体越限)")
# 升级是单调的：SET 的持有掩码按位只增不减（同一轮内）
mono = True
cur = 0
for _, kind, _, held in t2:
    if kind == "CLEAR":
        cur = held[0]          # 复原后重新起算
        continue
    if held[0] & ~cur and (cur & ~held[0]):
        mono = False           # 同时增位又减位 = 不是"升级"
    cur = held[0]
chk(mono, "每次 SET 都是**纯新增**位（升级），没有一边升一边降的混杂跳变")

hdr("④ T3 过热：常置的位不重复报，会动的油温产生 SET + CLEAR")
t3 = E.get("T3", [])
show(t3)
sets3 = [e for e in t3 if e[1] == "SET"]
clears3 = [e for e in t3 if e[1] == "CLEAR"]
chk(len(sets3) >= 2, f"{len(sets3)} 次 SET（油温跨 alarm 与 danger 各一次 × 两轮）")
chk(len(clears3) >= 2, f"{len(clears3)} 次 CLEAR —— ★全系统的 CLEAR 只能由油温产生★，"
                       "气体不会自己变少")
# bit1(c2h4>50) 与 bit3(总烃≥150) 全程成立 → 只在首行那次 0→X 里出现一次
always = [i for i in (1, 3)
          if all(w >> i & 1 for _, w, _ in M.get("T3", []))]
chk(always == [1, 3], f"bit1/bit3 全程置位（{always}）—— 常置的位不该反复产生事件")
mid = [e for e in t3[1:] if set(bits(e[2][0])) ^ set(bits(e[3][0])) <= {8, 24}]
chk(len(mid) == len(t3) - 1,
    f"除首行那次 0→X 外，所有跳变只动 bit8/bit24（油温）—— "
    f"实际 {len(mid)}/{len(t3)-1}")

hdr("⑤ steady 为什么演示不了：★这条钉的是文件头那段结论★")
# 它不是"坏"，是 SOE 去抖那组实测数字的夹具，必须留着。但拿它当演示数据源
# 会得到一个空的 SOE 页，所以把"它确实几乎不产生事件"钉下来 ——
# 哪天有人顺手改了 steady 的振幅，这条会提醒他改的是夹具。
S = masks("steady", STEP, 1200)
Se = {tx: soe(rows) for tx, rows in S.items()}
tot = sum(len(v) for v in Se.values())
chk(tot <= 3, f"steady 在 20 分钟里总共只有 {tot} 个 SOE 事件"
              f"（T1={len(Se.get('T1',[]))} T2={len(Se.get('T2',[]))} "
              f"T3={len(Se.get('T3',[]))}）—— 演示请用 tour")
chk(len(Se.get("T1", [])) == 0, "steady 的 T1 同样一个事件都没有")

hdr("⑥ 台阶太短会**静默吃掉 CLEAR**，但一次 SET 都不少：方向安全")
# 去抖要连续 HOLD 拍不再置位才认账 ≈ POLL_SEC*HOLD 秒。台阶短于这个数，
# "退回正常"那一段跨不过去，CLEAR 就被吃掉 —— 而 SET 一次不少。
# ★这正是去抖的设计意图★：误报方向（恢复显示晚、甚至不显示）可以接受，
# 漏报方向（报警晚出现或不出现）绝不接受。
#
# ★别把这条写成"CLEAR 恒为 0"★ —— 实测台阶 5s 时 T3 仍漏出 2 次：
# 油温低于 85 的那一段正好横跨 5 个台阶 = 5 拍 = 刚够 HOLD。能不能跨过去
# 取决于台阶数与 HOLD 的整除关系，是个脆的数；要钉的是**方向**，不是个数。
SHORT = 5.0
Q = masks("tour", SHORT, SHORT * KNOTS * 2)     # 同样跑两轮，事件数可直接比
Qe = soe(Q["T3"])
qs = [e for e in Qe if e[1] == "SET"]
qc = [e for e in Qe if e[1] == "CLEAR"]
chk(len(qs) == len(sets3),
    f"台阶 {SHORT:.0f}s 时 SET 一次不少（{len(qs)} 对 {len(sets3)}）—— "
    "★去抖从不延迟、从不吞掉进入报警★")
chk(len(qc) < len(clears3),
    f"台阶 {SHORT:.0f}s 时 CLEAR 被吃掉了一部分（{len(qc)} < {len(clears3)}）—— "
    f"台阶要留足 > {POLL_SEC*HOLD:.0f}s，模拟源对 <30s 会打警告")

print()
if _fail:
    print(f"\033[0;31m✗ {_fail} 项失败\033[0m / {_pass} 项通过")
    sys.exit(1)
print(f"\033[0;32m✓ 全部 {_pass} 项通过\033[0m")
