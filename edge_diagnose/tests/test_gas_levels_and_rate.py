"""四级判别 + CO/CO2 + 速率判据的回归 —— 夹具全部来自 dga_2321.csv 的「补充-」行。

═══════════════════════════════════════════════════════════════════════════
夹具为什么放在 CSV 里
═══════════════════════════════════════════════════════════════════════════
这些行的**五种气体绝大多数抄自真实故障数据**（母本行号写在 make_dga_csv.py
里），造的只有 CO/CO2 和速率那三行的差值。把它们放进那份人人都会打开的 CSV，
现场专家能直接看到"我们拿什么样的数据在验判据"，也能自己改数再跑一遍；
埋在 .py 里的字面量没人会去核对。

★本文件不复制任何阈值★ 一律从 stack.json 的 alert_limits / rate_limits 读，
与采集器、界面同一份配置。测试里再抄一份阈值，就是第四份口径。

覆盖的六件事：
  ① 绝对值四级：异常(2) / 危险(3) 两级在真实数据上确实判得出来
  ② CO/CO2：比值三档、co2=0 的退化情形、CO 缺失时 TDCG 的"组分不全则不判"
  ③ 两份实现对账：同一批夹具喂给 C++ 采集器与 Python 界面，掩码必须一致
  ④ 绝对产气速率：日窗 >30ppm/天、月窗乙炔 >3ppm/月
  ⑤ ★相对★产气速率：DL/T 722-2014 总烃 >10%/月，以及它多出来的两条闸门
  ⑥ ★绝对★产气速率 mL/天：DL/T 722-2014，唯一按台算（要铭牌油量）的判据
  ⑦ 基线留存 + 日化 + 开复检单的完整链路（打真库）
  ④⑤⑥ 命中的那几行，★绝对值判据全部判为正常★——这正是速率判据存在的理由
"""
import csv
import datetime
import json
import os
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CSV_PATH = os.path.join(_ROOT, "dga_2321.csv")
STACK_JSON = os.path.join(_ROOT, "edge_collector", "config", "stack.json")

g_pass = g_fail = 0


def chk(cond, msg):
    global g_pass, g_fail
    if cond:
        g_pass += 1
        print(f"  ✓ {msg}")
    else:
        g_fail += 1
        print(f"  ✗ {msg}")


def hdr(t):
    print("\n" + "─" * 74 + f"\n{t}\n" + "─" * 74)


# ── 夹具 ────────────────────────────────────────────────────────────────────
def load_fixtures():
    """读 CSV 里以「补充-」开头的行。★空单元格 → None，绝不 0★"""
    out = {}
    with open(CSV_PATH, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            label = row["故障类型"]
            if not label.startswith("补充-"):
                continue
            rec = {}
            for k, col in (("h2", "H2"), ("ch4", "CH4"), ("c2h6", "C2H6"),
                           ("c2h4", "C2H4"), ("c2h2", "C2H2"),
                           ("co", "CO"), ("co2", "CO2")):
                v = row[col].strip()
                rec[k] = None if v == "" else float(v)
            out[label] = rec
    return out


def load_limits():
    with open(STACK_JSON, encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg["alert_limits"], cfg["rate_limits"]


FIX = load_fixtures()
ALERT_LIMITS, RATE_LIMITS = load_limits()

# alerts.evaluate 会去 meta.cache_columns 查每个点的质量位号（各盒子不同，
# 不许写死）。这里没有真库，用一份固定清单顶替，并把每个点的质量位都置 1
# ——本测试要验的是**阈值语义**，不是质量位的取位逻辑（那由 render_check 打
# 真实后端覆盖）。
_COLS = ["h2", "ch4", "c2h6", "c2h4", "c2h2", "co", "co2", "total_hc",
         "gas_content", "oil_temp", "oil_level", "micro_water",
         "core_current", "clamp_current"]

import adv_edge_web.common.db as _db          # noqa: E402
_db.ring_columns = lambda: _COLS              # type: ignore[assignment]
import adv_edge_web.common.alerts as alerts   # noqa: E402
alerts.ring_columns = lambda: _COLS           # type: ignore[assignment]

from shared import rate_rules                 # noqa: E402


def as_row(fx):
    """夹具 → 一行环数据。质量位：有值的点置 1，None 的点置 0（= 未采到）。"""
    qm = 0
    for i, c in enumerate(_COLS):
        if fx.get(c) is not None:
            qm |= 1 << i
    row = dict(fx)
    row["quality_mask"] = qm
    return row


POINTS = ["h2", "ch4", "c2h6", "c2h4", "c2h2", "co", "co2"]


def levels(label):
    row = as_row(FIX[label])
    per = alerts.evaluate(row, POINTS, ALERT_LIMITS)
    return row, per, {p: per[p]["level"] for p in POINTS}


# ── ① 绝对值四级 ─────────────────────────────────────────────────────────────
hdr("① 绝对值四级：异常(2) / 危险(3) 在真实故障数据上判得出来")

row, per, lv = levels("补充-正常-全项正常")
chk(all(lv[p] == 0 for p in POINTS),
    f"全项正常：七个点全部电平 0（判过且合格）  {lv}")

row, per, lv = levels("补充-中温过热-异常级")
chk(lv["c2h6"] == 2 and lv["c2h4"] == 2,
    f"中温过热：C2H6/C2H4 到★异常(2)★  c2h6={lv['c2h6']} c2h4={lv['c2h4']}")
chk(max(lv.values()) == 2, f"该行最高只到 2，不越级到危险  {lv}")

row, per, lv = levels("补充-高能放电-危险级")
# ★2026-08-07 按手册 v2 换阈之后，同一行的 H2/C2H2 升到第 4 级（停运）★
# H2 梯子 100/300/—/700，C2H2 梯子 1/2/3/5；C2H6 手册没管，仍是 65/100/150
# 三级，所以它停在 3 —— ★同一行里三个不同电平，正是要钉的东西★：
# 若哪天 dv/tv 读错、四级塌回三级，这一条会立刻变色。
chk(lv["h2"] == 4 and lv["c2h2"] == 4 and lv["c2h6"] == 3,
    f"高能放电：H2/C2H2 到★停运(4)★、C2H6 到★危险(3)★  {lv}")
chk(lv["c2h4"] == 0,
    "★同一行里必须有正常点★ 全都红了就分不出是判出来的还是整行坏了"
    f"（C2H4=44.7 ≤50 → 电平 {lv['c2h4']}）")

# ★每一级都必须真的标定过★ 没标定的那一级永远出不来，而"出不来"和"没越限"
# 在界面上长得一模一样。H2 的第 3 级是**故意空着的**（手册写 '—'，且既有的
# 1800 高于 trip=700 会让梯子倒挂），所以这里改钉第 4 级 —— 它是 H2 现在
# 能到达的最高一级，塌掉就等于最严重的那档静默消失。
chk(alerts._dv(ALERT_LIMITS["h2"]) is None and alerts._tv(ALERT_LIMITS["h2"]) == 700.0,
    "H2 第 3 级空着（手册 '—' + 单调性置空）、第 4 级从配置里读到 700")
chk(alerts._dv(ALERT_LIMITS["c2h2"]) == 2.0 and alerts._tv(ALERT_LIMITS["c2h2"]) == 5.0,
    "C2H2 四级全部标定（0.3/1/2/5）—— ★全系统第一个四级都有数的点位★")

# ── ② CO / CO2 ──────────────────────────────────────────────────────────────
hdr("② CO/CO2：比值三档 + 退化情形 + 组分不全则不判")

# ★2026-08-07 起 co_over_co2 是 {warn:null, alarm:0.10, danger:0.33}★
# 梯子从上往下填、null 留给低档（danger > alarm > warn）。判据的**分界值没变**
# （还是 0.10 与 0.33），变的是这两个分界各自对应第几级：整体上移一档。
# 这比原来更贴合现场处置：CO/CO2 越 0.10 意味着纸绝缘已在较高温度下降解，
# 那本来就不该只是"注意"；而原来的填法让这一项**永远到不了第 3 级**。
for label, want_lvl, desc in (
        ("补充-正常-全项正常", 0, "0.08 ≤0.10 正常"),
        ("补充-高温过热-纤维素降解", 2, "0.15 >0.10 较高温度下纤维素降解（第 2 级）"),
        ("补充-高温过热-严重过热", 3, "0.38 >0.33 可能严重过热，立即检修（第 3 级，置 bit24）")):
    r = alerts.co_over_co2(as_row(FIX[label]), ALERT_LIMITS)
    chk(r["level"] == want_lvl,
        f"{label}：CO/CO2={r['value']} → 电平 {r['level']}（期望 {want_lvl}，{desc}）")

r = alerts.co_over_co2(as_row(FIX["补充-高能放电-CO2为零"]), ALERT_LIMITS)
chk(r["level"] == -1 and r["value"] is None,
    "★co2=0 且 co>0 → 不表态(-1)，绝不是正常★ 算术上最坏却除不出来，"
    f"给绿色就是屏幕上的漏报（实得 level={r['level']}）")

fx = FIX["补充-低温过热-CO缺失"]
t = alerts.derived_tdcg(as_row(fx), ALERT_LIMITS)
chk(fx["co"] is None and t["level"] == -1 and t["value"] is None,
    "★CO 缺失 → TDCG 不判(-1)★ 少算一截就是低估，低估就是漏报")
_, _, lv = levels("补充-低温过热-CO缺失")
chk(lv["h2"] == 1 and lv["ch4"] == 1 and lv["c2h6"] == 1,
    f"★但五种气体照常判★ CO 传感器坏不该连累它们  {lv}")

# TDCG ≠ 总烃
fx = FIX["补充-局部放电-TDCG越限总烃正常"]
row = as_row(fx)
t = alerts.derived_tdcg(row, ALERT_LIMITS)
thc = alerts.derived_total_hc(row, ALERT_LIMITS)
chk(t["level"] == 1 and thc["level"] == 0,
    f"★TDCG≠总烃★ TDCG={t['value']:.1f}>720 判须注意，"
    f"而总烃={thc['derived_sum']:.1f}<150 判正常 —— 拿总烃冒充 TDCG 就漏了这条")

# ── ③ ★两份实现对账：C++ 采集器 vs Python 界面★ ──────────────────────────────
hdr("③ 同一批夹具喂给两份实现，掩码必须一致（这是这套设计唯一的真风险）")

# alerts.py 是 alert_codes.h 的**第二份实现**（掩码按类别编码，界面要给每根柱子
# 上色只能自己再判一次）。两份漂移的后果是：采集器判了告警、屏幕上画成绿色。
# 所以让 C++ 那份吃同一批夹具、同一份 stack.json，把它算的掩码拿回来对账。
DUMP = "/projects/91_transformer_algorithm/build/alert_fixture_dump"
if not os.path.exists(DUMP):
    chk(False, f"★缺 {os.path.basename(DUMP)}★ 两份实现的对账没跑成 "
               "(cmake --build . --target alert_fixture_dump)")
else:
    import subprocess
    raw = subprocess.run([DUMP, STACK_JSON, CSV_PATH], capture_output=True,
                         text=True, check=True).stdout
    cpp = {d["label"]: d for d in json.loads(raw)}
    chk(len(cpp) == len(FIX), f"C++ 侧算出了全部 {len(cpp)} 行夹具的掩码")

    BIT24 = 1 << 24
    for label, fx in FIX.items():
        row = as_row(fx)
        row["event_warn"] = cpp[label]["event_warn"]
        row["event_alarm"] = cpp[label]["event_alarm"]
        per = alerts.evaluate(row, POINTS, ALERT_LIMITS)
        cc = alerts.cross_check(row, per,
                                alerts.derived_total_hc(row, ALERT_LIMITS),
                                alerts.co_over_co2(row, ALERT_LIMITS),
                                alerts.derived_tdcg(row, ALERT_LIMITS))
        chk(cc["agrees"], f"{label}：C++ 与界面口径一致 "
                          f"(warn=0b{row['event_warn']:b})"
            + ("" if cc["agrees"] else f"  ← {cc['reason']}"))

    # 第三级只能靠 bit24 承载（双掩码装不下四级），且必须同时在两条掩码里
    d = cpp["补充-高能放电-危险级"]
    chk(d["event_warn"] & BIT24 and d["event_alarm"] & BIT24,
        "★危险级旗子 bit24 同时进 warn 和 alarm★（否则破坏 alarm ⊆ warn）")
    chk((d["event_alarm"] & ~d["event_warn"]) == 0,
        "★alarm ⊆ warn 这条全系统不变量成立★")
    n = cpp["补充-中温过热-异常级"]
    chk(not (n["event_warn"] & BIT24),
        "异常级(2)不置危险旗 —— 两级的处置动作不同，混在一起就白分了")

# ── ④ 速率判据 ───────────────────────────────────────────────────────────────
hdr("④ 速率判据：绝对值判据完全沉默的那一类")

base = FIX["补充-正常-速率基线"]
day = FIX["补充-正常-日增速命中"]
mon = FIX["补充-正常-月增速乙炔命中"]

# ★先证明"绝对值判不出来"★ 否则日窗这套速率判据就是多余的
_, _, lv = levels("补充-正常-日增速命中")
chk(all(v == 0 for v in lv.values()),
    f"补充-正常-日增速命中：★绝对值判据全部判正常★ {lv} —— 只看绝对值就是漏报")

# ★乙炔那条不再成立，而这是好事★（2026-08-06 乙炔阈值定为 1/5/35）
# 以前 c2h2=4.0 在绝对值上是"正常"（旧阈 warn=35），只有月速率抓得到；
# 现在 warn=1 意味着 4.0 在绝对值上就判"注意"。
# 所以这一行不能再用来证明"绝对值沉默"。★但夹具不删★ —— 月速率判据仍有
# 绝对值报警给不了的东西：命中会**开复检单**（diagnosis(job_type='rate') +
# review_event，只有人工 ACK 能关），而绝对值越限只置一个掩码位、没人签字。
_, _, lv = levels("补充-正常-月增速乙炔命中")
# ★2026-08-07 再收一档★：乙炔梯子由 1/5/35 改成手册 v2 的 1/2/3/5，
# 4.0 从"注意(1)"升到"报警(3)"。★召回没变★（warn 仍是 1，4.0 两次都报得出来），
# 变的只是这一行的严重程度。
chk(lv["c2h2"] == 3 and all(lv[p] == 0 for p in POINTS if p != "c2h2"),
    f"补充-正常-月增速乙炔命中：乙炔 4.0 绝对值判★报警(3)★（手册梯子 1/2/3/5）"
    f"，其余六项仍正常 {lv}")

res = rate_rules.evaluate(day, base, 1.0, RATE_LIMITS["daily"],
                          window="daily", min_days=RATE_LIMITS["min_days_daily"],
                          scale_days=1.0)
chk(res["h2"].level == 1 and abs(res["h2"].shown - 40.0) < 1e-9,
    f"日窗：H2 一天涨 {res['h2'].shown:.1f} ppm/天 > 30 → 命中（电平 {res['h2'].level}）")
chk(res["c2h4"].level == 0, "日窗：没涨的量判正常，不跟着一起报")

res = rate_rules.evaluate(mon, base, 30.0, RATE_LIMITS["monthly"],
                          window="monthly", min_days=RATE_LIMITS["min_days_monthly"],
                          scale_days=RATE_LIMITS["monthly_window_days"])
chk(res["c2h2"].level == 1 and abs(res["c2h2"].shown - 4.0) < 1e-9,
    f"月窗：乙炔一个月涨 {res['c2h2'].shown:.1f} ppm/月 > 3 → 命中 "
    "★这正是绝对阈从 1 放宽到 35 倍的对冲★")

# 四条"不判"的闸门
res = rate_rules.evaluate(day, base, 0.01, RATE_LIMITS["daily"], window="daily",
                          min_days=RATE_LIMITS["min_days_daily"], scale_days=1.0)
chk(res["h2"].level == -1,
    f"★时间差过小 → 不表态★（0.01 天算出来是 4000ppm/天 的假告警）：{res['h2'].reason}")

res = rate_rules.evaluate(base, day, 1.0, RATE_LIMITS["daily"], window="daily",
                          min_days=RATE_LIMITS["min_days_daily"], scale_days=1.0)
chk(res["h2"].level == 0 and res["h2"].shown < 0,
    f"★负增长按正常处理，不取绝对值★ 实得 {res['h2'].shown:.1f} ppm/天 "
    "（取了绝对值就会把恢复中的设备报成急速劣化）")

res = rate_rules.evaluate(day, None, None, RATE_LIMITS["daily"], window="daily",
                          min_days=RATE_LIMITS["min_days_daily"], scale_days=1.0)
chk(res["h2"].level == -1, f"★没有基线 → 不表态，绝不返回正常★：{res['h2'].reason}")

nocо = dict(FIX["补充-低温过热-CO缺失"])
res = rate_rules.evaluate(nocо, base, 1.0, RATE_LIMITS["daily"], window="daily",
                          min_days=RATE_LIMITS["min_days_daily"], scale_days=1.0)
chk(res["tdcg"].level == -1, f"★TDCG 组分不全 → 不判★：{res['tdcg'].reason}")
chk(res["h2"].level >= 0, "但同一行里 H2 照常判（一个组分缺失不该让别的量也失明）")

# co2 有意没有日速率阈：必须显示"未标定"，不能显示"正常"
chk("co2" not in RATE_LIMITS["daily"],
    "★co2 有意不设日速率阈★ 它不可燃、不在 TDCG 里，套 30ppm/天会天天报")
res = rate_rules.evaluate(day, base, 1.0, RATE_LIMITS["daily"], window="daily",
                          min_days=RATE_LIMITS["min_days_daily"], scale_days=1.0,
                          points=["co2"])
chk(res["co2"].level == -1 and "未标定" in res["co2"].reason,
    f"没有阈值的量 → 不表态 + 说明，不画绿色：{res['co2'].reason}")

# ── ⑤ 相对产气速率（DL/T 722-2014 总烃 >10%/月）──────────────────────────────
hdr("⑤ 相对产气速率：本底低的机器，三条绝对判据可以全程沉默着劣化")

rel = FIX["补充-正常-相对速率命中"]
REL_RULES = RATE_LIMITS["relative_monthly"]
MIN_DELTA = RATE_LIMITS["relative_min_delta_ppm"]
MW = RATE_LIMITS["monthly_window_days"]
MD = RATE_LIMITS["min_days_monthly"]

# ★总烃只有一份定义★ rate_rules 为了零依赖自己抄了一份 TOTAL_HC_PARTS。
# 三份实现（C++ ALERT_TOTAL_HC / alerts.derived_total_hc / rate_rules）漂移
# 的后果是同一台机器两个页面上总烃不一样，而没人知道该信哪个。
chk(rate_rules.TOTAL_HC_PARTS == ("ch4", "c2h6", "c2h4", "c2h2"),
    "总烃 = CH4+C2H6+C2H4+C2H2 —— ★不含 H2、不含 CO★（含了就成了 TDCG）")
_thc_a = rate_rules.total_hc_of(rel)
_thc_b = alerts.derived_total_hc(as_row(rel), ALERT_LIMITS)["derived_sum"]
chk(abs(_thc_a - _thc_b) < 1e-9,
    f"★两份总烃实现同值★ rate_rules={_thc_a} alerts={_thc_b}（漂了就是两个口径）")

# ★先证明三条绝对判据全沉默★ 否则这条相对判据就是多余的
_, _, lv = levels("补充-正常-相对速率命中")
chk(all(v == 0 for v in lv.values()),
    f"相对速率命中行：绝对值判据七项全正常 {lv}（总烃 {_thc_a} ≪ 150）")
_abs_d = rate_rules.evaluate(rel, base, MW, RATE_LIMITS["daily"], window="daily",
                             min_days=RATE_LIMITS["min_days_daily"], scale_days=1.0)
chk(all(r.level == 0 for r in _abs_d.values()),
    f"日增速也全正常（总烃一个月才涨 {_thc_a - rate_rules.total_hc_of(base):.2f}ppm，"
    f"合 {(_thc_a - rate_rules.total_hc_of(base)) / MW:.3f}ppm/天 ≪ 30）")
_abs_m = rate_rules.evaluate(rel, base, MW, RATE_LIMITS["monthly"], window="monthly",
                             min_days=MD, scale_days=MW)
chk(_abs_m["c2h2"].level == 0, "月增速乙炔也正常（这一行乙炔一点没动）")


def rel_eval(now, bse, elapsed, min_delta=None):
    return rate_rules.evaluate_relative(
        now, bse, elapsed, REL_RULES, min_days=MD, month_days=MW,
        min_delta=MIN_DELTA if min_delta is None else min_delta)


r = rel_eval(rel, base, MW)["total_hc"]
chk(r.level == 1 and abs(r.shown - 4.90 / 29.50 * 100.0) < 1e-9,
    f"★相对速率 {r.shown:.2f}%/月 > 10 → 命中★ 总烃 {r.value_base}→{r.value_now}"
    "（γr = Δ/基线 ÷ Δt(月) ×100%，DL/T 722-2014）")
chk(r.alarm is None,
    "★只有一个注意值，没有第二级★ 导则给了 10%/月 一个数，编第二个数就是编标准")

# 时间差不是整月：必须按真实天数折算，不能当成"一个月"
r = rel_eval(rel, base, 15.0)["total_hc"]
chk(abs(r.shown - 4.90 / 29.50 * 100.0 * 2.0) < 1e-9,
    f"半个月涨这么多 → 折成 {r.shown:.2f}%/月（★用真实时间差，不按名义整月★）")

# ── 相对速率比绝对速率多的两条闸门 ──
r = rel_eval(rel, dict(base, ch4=0.0, c2h6=0.0, c2h4=0.0, c2h2=0.0), MW)["total_hc"]
chk(r.level == -1 and "不是正常" in r.reason,
    f"★基线总烃=0 → 分母无定义，不表态★（给绿色就是屏幕上的漏报）：{r.reason[:40]}")

# 噪声底：基线很低时，10% 只有零点几 ppm，那是色谱的抖动不是产气
tiny_b = dict(base, ch4=0.40, c2h6=0.30, c2h4=0.20, c2h2=0.0)   # 总烃 0.90
tiny_n = dict(base, ch4=0.55, c2h6=0.35, c2h4=0.25, c2h2=0.0)   # 总烃 1.15，+27.8%
r = rel_eval(tiny_n, tiny_b, MW)["total_hc"]
chk(r.level == 0 and abs(r.delta - 0.25) < 1e-9,
    f"★噪声底★ 总烃 0.90→1.15 是 +27.8%/月，但只涨了 {r.delta:.2f}ppm "
    f"(<{MIN_DELTA}) → 判正常：{r.reason[:52]}")

# ★但噪声底绝不能变成"基线门槛"★ 这是这一整条判据最容易做错的地方
grow_n = dict(base, ch4=8.0, c2h6=6.0, c2h4=6.0, c2h2=0.0)      # 总烃 20.0
r = rel_eval(grow_n, tiny_b, MW)["total_hc"]
chk(r.level == 1,
    f"★同一个低基线 0.90，涨到 20.0 就必须报（{r.shown:.0f}%/月）★ "
    "—— 若按「基线低于 X 就不判」落地导则那句免责条款，这台确实在劣化的机器"
    "会在绝对值/绝对速率/相对速率三条判据下同时失明")
crit = MIN_DELTA / (REL_RULES["total_hc"]["warn"] / 100.0)
chk(abs(crit - 20.0) < 1e-9,
    f"噪声底的作用域可以算出来：只在总烃基线 < {crit:.0f}ppm 时才可能挡下一次命中"
    "（≥20 的机器完全不受它影响）")

# 与绝对速率共用的四条闸门，在相对速率上同样成立
chk(rel_eval(rel, base, 0.5)["total_hc"].level == -1,
    "★时间差小于 min_days_monthly → 不表态★")
chk(rel_eval(rel, None, MW)["total_hc"].level == -1, "★没有基线 → 不表态★")
r = rel_eval(base, rel, MW)["total_hc"]
chk(r.level == 0 and r.shown < 0,
    f"★负增长按正常，不取绝对值★ 实得 {r.shown:.1f}%/月")
r = rel_eval(dict(rel, c2h4=None), base, MW)["total_hc"]
chk(r.level == -1 and "组分不全" in r.reason, f"★总烃组分不全 → 不判★：{r.reason[:30]}")

# ★派生量必须走派生和，不许读采来的 total_hc 列★
# 基线表 gas_baseline 里根本没有 total_hc 这一列，若走 row.get 通道，
# 当前值读到采来的数、基线读到 None，判据会永远返回"不判"且一声不吭。
spiked = dict(rel, total_hc=999.0)
chk(abs(rate_rules.point_value(spiked, "total_hc") - _thc_a) < 1e-9,
    "行里带了一个 total_hc=999 的采集列，判据仍用四组分派生和 "
    f"{rate_rules.point_value(spiked, 'total_hc')}（读那一列 = 与采集器口径分叉）")

# ── ⑥ 绝对产气速率 mL/天（DL/T 722-2014，唯一按台算的判据）───────────────────
hdr("⑥ 绝对产气速率：油体积是线性因子，所以它必须按台算")

AG_RULES = RATE_LIMITS["absolute_gas"]
_NP = json.load(open(STACK_JSON, encoding="utf-8"))["devices"][0]["nameplate"]
_M, _RHO = float(_NP["oil_mass_kg"]), float(_NP["oil_density_kg_per_l"])
V = rate_rules.oil_volume_l(_M, _RHO)
# ★不写死 180★ 油量是台账数据，会随现场核对改（已经改过一次：180→18750）。
# 这里验的是"体积 = 质量/密度"这条算术，不是某一台机器当下填了多少。
chk(abs(V - _M / _RHO) < 1e-9,
    f"油体积 = 总油量/油密度 = {_M:g}kg / {_RHO:g}kg·L⁻¹ = {V:.0f} L "
    "★不换算成 t★（0.89kg/L=0.89t/m³ 是恒等式，180kg=0.18t 不是，两个数只换一个"
    "迟早被人「顺手都换了」）")

# ★这条判据的召回论证★ 把 mL/天 折回浓度速率：等效阈 = warn×1000/V ppm/天。
# 只要油体积 > 200 L 就比 IEEE 的 30 ppm/天 更严，而真实电力变压器没有低于 200L 的。
_equiv = AG_RULES["total_hc"]["warn"] * 1000.0 / V
chk(_equiv < 30.0,
    f"总烃 {AG_RULES['total_hc']['warn']}mL/天 在 {V:.0f}L 上等效 {_equiv:.3f} ppm/天，"
    f"比 IEEE 的 30 ppm/天 严 {30 / _equiv:.0f} 倍 —— ★召回增量几乎全在大机器上★")


_KEEP = object()          # ★哨兵不能用 None★ None 正是要测的"铭牌没填油量"


def ag_eval(now, bse, elapsed, vol=_KEEP):
    return rate_rules.evaluate_absolute_gas(
        now, bse, elapsed, AG_RULES, min_days=MD,
        volume_l=V if vol is _KEEP else vol)


# ★用月窗的基线★ 导则的 Δt 是"两次取样时间间隔中的实际运行时间"，说的是例行
# 色谱的周期。所以下面一律按 30 天算，min_days 也取 min_days_monthly。
hi = FIX["补充-高能放电-危险级"]          # 总烃 13634.7，月增 13605.2ppm
mid = FIX["补充-中温过热-异常级"]         # 总烃 436.0，月增 406.5ppm

res = ag_eval(hi, base, MW)
chk(res["total_hc"].level == 1 and res["c2h2"].level == 1,
    f"高能放电行：γa(总烃)={res['total_hc'].shown:.1f} >6、"
    f"γa(乙炔)={res['c2h2'].shown:.1f} >0.1 mL/天 → 两项都命中")

r = ag_eval(rel, base, MW)["total_hc"]
chk(r.level == 0,
    f"相对速率那行：月涨 4.9ppm → γa={r.shown:.4f} mL/天，远不到 6 → 不命中。"
    "★同一组数据相对速率报、绝对产气速率不报★ —— 两条判据抓的不是一回事")

# ★同样的浓度增长，大机器必须更早报★ 这是这条判据存在的全部理由。
# ★用显式体积，不用 T1 的★：T1 的油量是台账数据（会随现场核对改），而"γa 对
# 油量线性"是算法性质，不该被某一台设备当下填的数绑住 —— 绑住的话，改一次台账
# 就得改一次断言，而改断言的人未必知道这条断言原本在防什么。
SMALL = rate_rules.oil_volume_l(180.0, 0.89)      # 配电变压器，约 202 L
BIG = rate_rules.oil_volume_l(30000.0, 0.89)      # 30 t 主变，约 33708 L
r_s = ag_eval(mid, base, MW, vol=SMALL)["total_hc"]
r_b = ag_eval(mid, base, MW, vol=BIG)["total_hc"]
chk(r_s.level == 0 and r_b.level == 1,
    f"★同一组浓度数据，结论相反★ 月涨 406.5ppm：{SMALL:.0f}L 的机器 "
    f"γa={r_s.shown:.2f} 判正常，{BIG:.0f}L 的机器 γa={r_b.shown:.0f} 判命中")
chk(abs(r_b.shown / r_s.shown - BIG / SMALL) < 1e-6,
    f"★γa 对油量是严格线性的★（比值 {r_b.shown / r_s.shown:.1f} = 体积比）"
    " —— 铭牌把 180kg 填成 180t 不会报错，只会让这条判据永不触发")

# ★油量缺失 → 不表态，绝不正常★ T2/T3 铭牌整块留空就是这个情形
r = ag_eval(hi, base, MW, vol=None)["total_hc"]
chk(r.level == -1 and "没判" in r.reason,
    "★铭牌缺油量 → 不表态★ 同一组数据配了油量是命中(1)、没配是不表态(-1)，"
    f"绝不能是 0：{r.reason[:44]}")
chk(rate_rules.oil_volume_l(0.0, 0.89) is None
    and rate_rules.oil_volume_l(180.0, 0.0) is None
    and rate_rules.oil_volume_l(None, 0.89) is None,
    "油量或油密度为 0 / 缺失 → 体积 None（当成 0 会让 γa 恒为 0 = 永远正常）")

# 与另外两套速率共用的闸门
chk(ag_eval(hi, base, 1.0)["total_hc"].level == -1,
    f"★时间差 1 天 < min_days_monthly({MD}) → 不表态★ 例行色谱不是天天做")
chk(ag_eval(hi, None, MW)["total_hc"].level == -1, "★没有基线 → 不表态★")
chk(ag_eval(base, hi, MW)["total_hc"].level == 0, "★负增长按正常，不取绝对值★")

# 阈值取的是更严的那一栏
chk(AG_RULES["total_hc"]["warn"] == 6.0 and AG_RULES["c2h2"]["warn"] == 0.1,
    "阈值取★开放式★那一栏(6 / 0.1)，不是隔膜式(12 / 0.2) —— 铭牌里没有储油柜"
    "形式这一项，★缺字段绝不能成为放宽阈值的理由★（同 voltage_kv 不参与选乙炔阈）")

# ── ⑦ 基线留存 + 日化（打真库，验时间差用的是真实 ts 不是名义零时）───────────
hdr("⑦ 基线留存 + 日化 + 整条链路：时间差取自**实际** ts")

from edge_diagnose.pipeline.storage import Reading, SqliteStore      # noqa: E402
from edge_diagnose.pipeline import rate_baseline                     # noqa: E402

DB = os.path.join(tempfile.gettempdir(), "_rate_baseline_test.db")
if os.path.exists(DB):
    os.remove(DB)
store = SqliteStore(DB)
rate_baseline.ensure_schema(store)

# 同 rate_baseline._utcnow：不用 utcnow() 是为了不往日志里塞可以忽略的警告
UTC = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
today0 = datetime.datetime.combine(UTC.date(), datetime.time.min)


def ts(dt):
    return dt.isoformat(timespec="milliseconds") + "Z"


def put(dt, fx):
    store.insert_reading(Reading("DEMO-A", "ST-01", "T9", ts(dt),
                                 h2=fx["h2"], ch4=fx["ch4"], c2h6=fx["c2h6"],
                                 c2h4=fx["c2h4"], c2h2=fx["c2h2"],
                                 co=fx["co"], co2=fx["co2"]))


# 昨天的基线不是正零时，而是 02:00 —— 采样节流/断链补采下这是常态。
# 若按"名义 1 天"算，速率会被算成 40ppm/天；按真实 22 小时算是 43.6ppm/天。
base_dt = today0 - datetime.timedelta(days=1) + datetime.timedelta(hours=2)
now_dt = today0
put(base_dt, base)
put(now_dt, day)

cfg = rate_baseline.load_rate_limits(STACK_JSON)
r = rate_baseline.retain_baselines(store, days_back=1)
chk(r["saved"] == 1, f"前日零时基线留存 1 条（实得 {r['saved']}）")

b = store.conn.execute("SELECT * FROM gas_baseline").fetchone()
chk(b["ts"] == ts(base_dt),
    f"★存的是实际读数时刻 {b['ts']}，不是名义零时★ —— 日化要用真实时间差")

ev = rate_baseline.evaluate_device(store, ("DEMO-A", "ST-01", "T9"), cfg)
h2r = ev["daily"]["h2"]
chk(abs(h2r["elapsed_days"] - 22 / 24) < 1e-6,
    f"时间差 = 22 小时 = {h2r['elapsed_days']:.4f} 天（不是 1.0）")
chk(abs(h2r["shown"] - 40.0 / (22 / 24)) < 1e-6,
    f"日化速率 {h2r['shown']:.2f} ppm/天 —— 按名义 1 天算会得到 40.00，"
    "★偏低 = 偏向漏报★")
chk(h2r["level"] == 1, "该速率命中日窗阈值")

chk("relative_monthly" in ev and "total_hc" in ev["relative_monthly"]
    and "absolute_gas" in ev and "c2h2" in ev["absolute_gas"],
    "★evaluate_device 四个窗口都算了★ 少接一个窗口不会报错，只会永远没有命中")
chk(ev["absolute_gas"]["total_hc"]["level"] == -1
    and "铭牌" in ev["absolute_gas"]["total_hc"]["reason"],
    "★T9 不在 stack.json 的 devices 里 → 拿不到铭牌 → 绝对产气速率不表态★"
    "（这一格给绿色，就等于宣称一台没配台账的变压器判过且合格）")

# ── 第二台：只有相对速率会命中，走完整条链路（判据 → 复检单 → 原因文字）──
# ★这一步是真正的闸门★：evaluate_relative 算对了但 run_once 的 hit 列表、
# _reason_text 的窗口清单漏接任何一个，判据都会**算得对、却什么也不发生**。
DEV2 = ("DEMO-A", "ST-01", "T8")
put2 = lambda dt, fx: store.insert_reading(Reading(  # noqa: E731
    *DEV2, ts(dt), h2=fx["h2"], ch4=fx["ch4"], c2h6=fx["c2h6"], c2h4=fx["c2h4"],
    c2h2=fx["c2h2"], co=fx["co"], co2=fx["co2"]))
mon_dt = today0 - datetime.timedelta(days=int(RATE_LIMITS["monthly_window_days"]))
put2(now_dt, rel)
# 30 天前的基线直接写基线表：readings 只留 7 天，那么久以前的读数本来就不在了
rate_baseline._save_baseline(store, DEV2, mon_dt.date(), dict(base, ts=ts(mon_dt)),
                             "backfill")

ev2 = rate_baseline.evaluate_device(store, DEV2, cfg)
chk(not ev2["daily_hits"] and not ev2["monthly_hits"]
    and not ev2["absolute_gas_hits"] and ev2["relative_monthly_hits"],
    f"T8（先不给铭牌）：日窗{len(ev2['daily_hits'])}条、月窗{len(ev2['monthly_hits'])}条、"
    f"绝对产气{len(ev2['absolute_gas_hits'])}条命中，只有相对月窗命中 "
    f"{len(ev2['relative_monthly_hits'])} 条")
chk(ev2["oil_volume_l"] is None
    and ev2["absolute_gas"]["total_hc"]["level"] == -1,
    "★没铭牌那一路：绝对产气速率 -1 不表态★（这一格给 0 就是宣称它判过且合格）")

# ★再给 T8 一台大机器的铭牌，让绝对产气速率真的命中，走完 run_once 那条链★
# 不这样做的话，run_once 的 hit 列表或 _reason_text 写错一个键名，判据照样
# 算得对、日志照样正常，只是一张单都不开 —— 84 条断言全绿。
cfg["nameplates"][DEV2] = {"oil_mass_kg": 40000.0,      # 40t，真实大型电力变压器
                           "oil_density_kg_per_l": 0.89}
ev2 = rate_baseline.evaluate_device(store, DEV2, cfg)
chk(ev2["absolute_gas_hits"] and ev2["absolute_gas"]["total_hc"]["level"] == 1,
    f"★同一组数据，只是补上铭牌，绝对产气速率就从「不表态」变成命中★ "
    f"油体积 {ev2['oil_volume_l']:.0f}L → "
    f"γa={ev2['absolute_gas']['total_hc']['shown']:.2f} mL/天 > 6")
_rt = rate_baseline._reason_text(ev2)
chk("绝对产气速率 total_hc" in _rt and "mL/天" in _rt and "相对月增长" in _rt,
    f"★两个窗口的命中都进了原因文字★（open_review 按台去重，一张单要说全）：{_rt}")
chk(ev2["daily"]["h2"]["level"] == -1,
    f"★日窗不表态而不是正常★ 30 天前的基线离昨天太远（>{cfg['daily_max_gap_days']}天），"
    "拿它算「日增速」得到的是 30 天的平均值，会把最近三天的暴涨平均掉")
chk("相对月增长" in rate_baseline._reason_text(ev2)
    and "%/月" in rate_baseline._reason_text(ev2),
    f"★复检单原因文字带上了相对窗口★：{rate_baseline._reason_text(ev2)}")

s = rate_baseline.run_once(store, cfg, verbose=False)
chk(s["reviews"] == 2, f"两台各开出复检单（实得 {s['reviews']} 张）")
q = store.open_review_queue()
chk(len(q) == 2 and all("速率判据命中" in (x["note"] or "") for x in q),
    f"复检队列里能看到原因：{q[0]['note'][:60] if q else '（空）'}")
chk(any("相对月增长 total_hc" in (x["note"] or "") for x in q)
    and any("绝对产气速率 total_hc" in (x["note"] or "") for x in q),
    "★相对速率与绝对产气速率都确实开出了单★ —— run_once 的 hit 列表漏掉任何一个"
    "窗口的话，判据算得对、日志也正常，就是一张单都不开")
d = store.conn.execute("SELECT * FROM diagnosis WHERE job_type='rate'").fetchone()
chk(d is not None and d["decision"] == "REVIEW",
    "★结论走 diagnosis(job_type='rate')★ 而不是占用采集器的报警位 —— "
    "采集器无状态，算不出速率，给它留位就是留一个永远没有生产者的位")

# ★基线保留期必须严格长于月窗★，否则月度判据永不触发且不报错
try:
    raw = json.load(open(STACK_JSON, encoding="utf-8"))
    raw["rate_limits"]["baseline_retention_days"] = 10.0
    tmp = os.path.join(tempfile.gettempdir(), "_bad_rate_stack.json")
    json.dump(raw, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    rate_baseline.load_rate_limits(tmp)
    chk(False, "基线保留期(10) < 月窗(30) 时应当直接报错")
except rate_baseline.RateConfigError as e:
    chk("永远不触发" in str(e),
        "★基线保留期短于月窗 → 启动即报错★ 不静默降级（那会让月度判据无声失效）")

store.close()

print("\n" + "=" * 74)
print(f"通过 {g_pass} / 失败 {g_fail}")
print("=" * 74)
sys.exit(0 if g_fail == 0 else 1)
