"""rate_rules.py — 气体增长**速率**判据（日化处理）。纯函数，无 I/O、无数据库。

═══════════════════════════════════════════════════════════════════════════
为什么必须有这一套（绝对值判据只是标准的一半）
═══════════════════════════════════════════════════════════════════════════
IEEE Std C57.104-91 的关键气体表给的是**绝对浓度**限值，我们已经照搬进
`alert_limits`。但同一份标准还有另一半是**增长率**：

    · TDCG 与各别可燃气增加率 **> 30 ppm/天** → 立即停机检查
    · 乙炔（美国口径）警告值 **3 ppm/月**

这一半此前做不了，因为 `evaluateAlerts` 是**刻意无状态**的（每轮只看当前值，
见 alert_codes.h 文件头的存储模型）。一台从 100 ppm 三天涨到 600 ppm 的
变压器，绝对值还在"须注意"带里，绝对值判据一声不吭 —— 这正是漏报。

★乙炔那条尤其要紧★：绝对阈从 1 放宽到 35 是 35 倍，来源页自己给 35 打了
星号说"美国认为此值太高，其警告值订为 3 ppm/月"。所以 3 ppm/月这条月度速率
判据，正是那 35 倍放宽的对冲。少了它，放宽就是净损失。

═══════════════════════════════════════════════════════════════════════════
"日化处理" —— 用**实际时间差**除，不是用名义天数
═══════════════════════════════════════════════════════════════════════════
    速率(ppm/天) = (当前值 − 基线值) / 实际经过的天数

基线是"前日零时留存的那条读数"，但**留存的是实际取到的那条读数的时刻**，
不是名义上的 00:00:00。采样是 15 分钟一次又带节流，真正落库的那条可能是
00:07，也可能是前一天 23:52。拿名义零时去除，本身就带 ±1% 的系统误差；
真正危险的是**补采/断链之后**——若昨天的基线其实是三天前那条，名义"1 天"
会把速率放大三倍（虚警，还行），而反过来会把它缩小（★漏报★）。
所以两端都用真实时间戳，`elapsed_days` 由调用方按真实 ts 算好传进来。

月度用同一套：同一张日基线表里往回找约 30 天前的那条，算出来仍是 ppm/天，
再乘窗口天数换算成 ppm/月 与 3 ppm/月 比 —— "月度數據采用類似方案"。

═══════════════════════════════════════════════════════════════════════════
四个窗口，三种速率
═══════════════════════════════════════════════════════════════════════════
    daily             浓度增长率  ppm/天  IEEE C57.104     各气与 TDCG >30
    monthly           浓度增长率  ppm/月  同上（美国口径） 乙炔 >3
    relative_monthly  ★相对★产气速率 %/月   DL/T 722-2014  总烃 >10
    absolute_gas      ★绝对★产气速率 mL/天  DL/T 722-2014  总烃 >6、乙炔 >0.1

★这是三种不同的量，不是一个量的三种写法★
  · 浓度增长率只除时间；
  · 相对产气速率再除一次基线浓度（对本底低的机器灵敏）；
  · 绝对产气速率再乘一次**该台的油体积**（把浓度换算成真实产气量，
    所以它是唯一按台算、需要铭牌的判据）。
各自一个函数：分母/因子不同，闸门也不同，混在一起会让多出来的那几条闸门
看不见。为什么必须都有，见各自函数上方的注释。

═══════════════════════════════════════════════════════════════════════════
★四条"不判"的闸门（每一条都是防漏报，不是防噪声）★
    —— 相对速率在此之上还有两条，见 evaluate_point_relative
═══════════════════════════════════════════════════════════════════════════
1. 没有基线 → 不表态(-1)，★绝不返回"正常"★。没比过 ≠ 比过且没涨。
2. 时间差过小 → 不表态。除以一个接近 0 的数会得到天文数字，那是假告警；
   假告警多了，真告警就没人看 —— 最后仍然是漏报。
3. 负增长（气体在降）→ 电平 0。★不许取绝对值★：降下去是好事，
   取了绝对值就会把一台正在恢复的变压器报成"急速劣化"。
4. 组分不全 → 不判（TDCG 六个组分缺一就少算一截 = 系统性低估）。
   与 alert_codes.h 里 bit7/bit3 的"组分不全则不判"同一条规矩。

★阈值不写在本文件里★ 全部来自 stack.json 的 `rate_limits`，与
`alert_limits` 同一份配置文件，专家现场改完重启即可。本模块拿不到规则时
一律返回"不表态 + 说明"，**绝不内置一份数字兜底** —— 内置就等于多一份口径，
迟早和配置里的那份分叉，而分叉的方向没人知道。
"""
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Tuple

LEVEL_UNKNOWN = -1
LEVEL_NORMAL = 0
LEVEL_WARN = 1
LEVEL_ALARM = 2

#: TDCG 的六个组分（★含 CO，不是总烃★，同 alert_codes.h::bit7）
TDCG_PARTS = ("h2", "ch4", "c2h6", "c2h4", "c2h2", "co")

#: 总烃的四个组分（★不含 H2、不含 CO★）—— DL/T 722-2014 的"总烃"就是这四个。
#: ★必须与 adv_edge_web/common/alerts.py::_THC_PARTS、alert_codes.h::ALERT_TOTAL_HC
#: 三处完全一致★。不 import 是因为本模块刻意零依赖（rate_baseline 跑在定时任务里，
#: 不该为了一个四元组把 Web 侧那一坨拖进来）；代价是三份定义，所以
#: test_gas_levels_and_rate.py ⑥ 有一条断言拿同一行夹具比对两份和值。
TOTAL_HC_PARTS = ("ch4", "c2h6", "c2h4", "c2h2")

#: 可参与速率判据的量。★co2 有意不在此列★——
#: "各别气体 30 ppm/天" 说的是**可燃气**（TDCG 的组分），CO2 既不可燃也不在
#: TDCG 里，它的正常带本来就是 2500 ppm 量级，套 30 ppm/天会天天报。
#: 没有出处的阈值就是编的；宁可这一项显示"未标定"，也不放一个假判据进去。
RATE_POINTS = ("h2", "ch4", "c2h6", "c2h4", "c2h2", "co", "tdcg")

#: ★相对产气速率只判总烃★ DL/T 722-2014 只给了总烃一个数（>10%/月 应引起注意）。
#: 给别的气体也套 10%/月 就是编阈值；乙炔的月度增长已经由**绝对**月速率
#: (3 ppm/月) 管着，不需要再来一份口径不同的相对判据。
RELATIVE_POINTS = ("total_hc",)

#: ★绝对产气速率（mL/天）判哪些量★ DL/T 722-2014 表 9 只给了总烃与乙炔两行
#: （⚠️ 数值来自二手资料，同 IEEE 2019 那批百分位，见 ALERT_CODES.md 的告示）。
ABSOLUTE_GAS_POINTS = ("total_hc", "c2h2")


def _hit(value: float, thr: float, op: str) -> bool:
    if op == ">=":
        return value >= thr
    if op == ">":
        return value > thr
    if op == "<=":
        return value <= thr
    # ★不许默认成 ">"★ 同 adv_edge_web/common/alerts.py::_hit 的理由：
    # 默默按一个方向判，方向错了就是一条无声的漏报通道。
    raise ValueError(f"rate_limits 里有不认识的方向：{op!r}")


def _thr(rule: Dict[str, Any], key: str) -> Optional[float]:
    """取阈值；缺失或 null = **该级未标定**（不是 0）。

    0 在 ">" 方向下恒成立，会让这一级永远报警；反过来若当成"无穷大"又永远
    不报。两种都错，所以未标定就明说未标定。
    """
    v = rule.get(key)
    return None if v is None else float(v)


def rule_level(rate: Optional[float], rule: Optional[Dict[str, Any]]) -> int:
    """速率 → 电平。规则缺失或速率算不出来一律 -1（不表态）。"""
    if rate is None or not rule:
        return LEVEL_UNKNOWN
    op = rule.get("op", ">")
    alarm = _thr(rule, "alarm")
    warn = _thr(rule, "warn")
    if alarm is not None and _hit(rate, alarm, op):
        return LEVEL_ALARM
    if warn is not None and _hit(rate, warn, op):
        return LEVEL_WARN
    return LEVEL_NORMAL


def tdcg_of(row: Dict[str, Any]) -> Optional[float]:
    """TDCG = H2+CH4+C2H6+C2H4+C2H2+CO。★组分不全返回 None，不返回部分和★"""
    total = 0.0
    for p in TDCG_PARTS:
        v = row.get(p)
        if v is None:
            return None
        total += float(v)
    return total


def total_hc_of(row: Dict[str, Any]) -> Optional[float]:
    """总烃 = CH4+C2H6+C2H4+C2H2。★组分不全返回 None，不返回部分和★

    ★一定要用派生和，不许读 row['total_hc'] 那一列★（同 alerts.derived_total_hc）：
    环数据里确实有一列采来的 total_hc(SIML1.TotalHC)，但 gas_baseline 里没有它，
    只有四个组分。若这里走 row.get 的通道，"当前值"会读到采来的那列、"基线值"
    读到 None，于是相对速率**永远返回不判**，而且一声不吭 —— 又一条无声漏报。
    """
    total = 0.0
    for p in TOTAL_HC_PARTS:
        v = row.get(p)
        if v is None:
            return None
        total += float(v)
    return total


def point_value(row: Dict[str, Any], point: str) -> Optional[float]:
    """取一个量的值；`tdcg`/`total_hc` 是派生量，其余直接读列。"""
    if point == "tdcg":
        return tdcg_of(row)
    if point == "total_hc":
        return total_hc_of(row)      # ★必须在 row.get 之前★，见 total_hc_of
    v = row.get(point)
    return None if v is None else float(v)


@dataclass
class RateResult:
    point: str
    window: str                       # 'daily' | 'monthly'
    unit: str                         # 'ppm/天' | 'ppm/月'
    value_now: Optional[float]
    value_base: Optional[float]
    elapsed_days: Optional[float]
    rate_per_day: Optional[float]     # ★日化后的速率★，判据一律以它为基准
    shown: Optional[float]            # 换算到本窗口单位后的数（月窗 = ×窗口天数）
    level: int
    reason: str                       # 不表态时**必须**说明为什么
    warn: Optional[float] = None
    alarm: Optional[float] = None
    op: Optional[str] = None
    delta: Optional[float] = None     # 绝对增量（相对速率的噪声底闸门要看它）

    def as_dict(self) -> Dict[str, Any]:
        d = self.__dict__.copy()
        return d


def evaluate_point(point: str, row_now: Dict[str, Any], row_base: Optional[Dict[str, Any]],
                   elapsed_days: Optional[float], rule: Optional[Dict[str, Any]],
                   *, window: str, min_days: float, scale_days: float) -> RateResult:
    """单个量的速率判据。四条闸门见模块文档。

    scale_days: 换算到本窗口单位的天数（日窗=1，月窗=窗口天数）。
                ★判定始终用 rate_per_day × scale_days 与阈值比★ ——
                阈值的单位就是本窗口的单位（30 ppm/天 / 3 ppm/月）。
    """
    unit = "ppm/天" if window == "daily" else "ppm/月"
    mk = lambda lvl, reason, **kw: RateResult(  # noqa: E731
        point=point, window=window, unit=unit, level=lvl, reason=reason,
        warn=_thr(rule, "warn") if rule else None,
        alarm=_thr(rule, "alarm") if rule else None,
        op=(rule.get("op", ">") if rule else None),
        **{"value_now": None, "value_base": None, "elapsed_days": elapsed_days,
           "rate_per_day": None, "shown": None, **kw})

    if rule is None:
        # ★没有阈值 ≠ 正常★ 界面必须把这一格画成"未标定"，不能画绿的
        return mk(LEVEL_UNKNOWN, f"rate_limits.{window} 里没有 {point} 的阈值，未标定")
    if row_base is None:
        return mk(LEVEL_UNKNOWN, "没有可比对的基线（该窗口内没留存过零时数据）")

    v_now = point_value(row_now, point)
    v_base = point_value(row_base, point)
    if v_now is None or v_base is None:
        why = ("TDCG 组分不全（六种可燃气缺一即不判，缺的那一截会让和偏低）"
               if point == "tdcg" else f"{point} 在当前值或基线里缺失")
        return mk(LEVEL_UNKNOWN, why, value_now=v_now, value_base=v_base)
    if elapsed_days is None or elapsed_days < min_days:
        return mk(LEVEL_UNKNOWN,
                  f"两端时间差 {elapsed_days if elapsed_days is not None else '未知'} 天，"
                  f"小于最小可判间隔 {min_days} 天（除以过小的时间差会得到假告警）",
                  value_now=v_now, value_base=v_base)

    rate_per_day = (v_now - v_base) / elapsed_days
    shown = rate_per_day * scale_days
    # ★负增长不取绝对值★ 气体在降是好事，取绝对值会把恢复中的设备报成劣化
    lvl = LEVEL_NORMAL if shown <= 0 else rule_level(shown, rule)
    reason = "该量未增长（负增长按正常处理，不取绝对值）" if shown <= 0 else ""
    return mk(lvl, reason, value_now=v_now, value_base=v_base,
              rate_per_day=rate_per_day, shown=shown)


def evaluate(row_now: Dict[str, Any], row_base: Optional[Dict[str, Any]],
             elapsed_days: Optional[float], rules: Dict[str, Any],
             *, window: str, min_days: float, scale_days: float,
             points: Iterable[str] = RATE_POINTS) -> Dict[str, RateResult]:
    """一台变压器、一个窗口的全部速率判据。"""
    return {p: evaluate_point(p, row_now, row_base, elapsed_days, rules.get(p),
                              window=window, min_days=min_days,
                              scale_days=scale_days)
            for p in points}


# ── 相对产气速率（DL/T 722-2014）─────────────────────────────────────────────
#
#     γr = [(Ci₂ − Ci₁) / Ci₁] × (1/Δt) × 100 %          Δt 的单位是**月**
#
# 导则给的注意值只有一个：**总烃相对产气速率 > 10%/月 应引起注意**。
# 它和上面那套绝对速率是互补的，不是重复：
#   · 绝对速率(30 ppm/天) 抓的是"涨得快"，对一台本底就高的机器不敏感；
#   · 相对速率抓的是"相对自己涨得多"，对一台本底低的机器灵敏得多 ——
#     总烃 30 → 40 ppm，绝对值 40 远在注意值 150 以下、日增速 0.3 ppm/天 远在
#     30 以下，两条绝对判据全程沉默，而相对速率是 33%/月，早就该看一眼了。
#   这一段正是「低温过热」那类慢性缺陷的漏报区（118 条里绝对值判据漏了 22 条）。
#
# ★导则自己的免责条款怎么落地★
# DL/T 722 附了一句"对总烃起始含量很低的设备，不宜采用相对产气速率进行判断"，
# 原因是分母小的时候百分比会被噪声支配（总烃 1.0 → 1.3 就是 30%/月）。
# 落地时我们**没有**按它字面做"基线低于 X 就不判"，而是改判**绝对增量**：
#   · 基线门槛会制造真实漏报 —— 总烃 5 → 20 ppm/月 是一台确实在劣化的机器，
#     而它在绝对值、绝对速率、相对速率三条判据下会同时失明；
#   · 噪声在**增量**里，不在基线里。要求增量超过一个底 (relative_min_delta_ppm)，
#     既挡住 1.0→1.3 这种，又放行 5→20 这种。★与"宁可误报不可漏报"同向★。
# 这个底的实际约束很好算：它只在 10% × 基线 < 底 时才起作用，
# 即默认 2.0 ppm 时，**总烃基线 ≥ 20 μL/L 的机器永远不受它影响**；
# 基线低于 20 的，要求就从"涨 10%"收紧成"涨够 2 ppm"。
def evaluate_point_relative(point: str, row_now: Dict[str, Any],
                            row_base: Optional[Dict[str, Any]],
                            elapsed_days: Optional[float],
                            rule: Optional[Dict[str, Any]],
                            *, min_days: float, month_days: float,
                            min_delta: float) -> RateResult:
    """单个量的**相对**产气速率（%/月）。闸门比绝对速率多两条，见上面的注释。"""
    window, unit = "relative_monthly", "%/月"
    mk = lambda lvl, reason, **kw: RateResult(  # noqa: E731
        point=point, window=window, unit=unit, level=lvl, reason=reason,
        warn=_thr(rule, "warn") if rule else None,
        alarm=_thr(rule, "alarm") if rule else None,
        op=(rule.get("op", ">") if rule else None),
        **{"value_now": None, "value_base": None, "elapsed_days": elapsed_days,
           "rate_per_day": None, "shown": None, "delta": None, **kw})

    if rule is None:
        return mk(LEVEL_UNKNOWN,
                  f"rate_limits.relative_monthly 里没有 {point} 的阈值，未标定")
    if row_base is None:
        return mk(LEVEL_UNKNOWN, "没有可比对的基线（该窗口内没留存过零时数据）")

    v_now = point_value(row_now, point)
    v_base = point_value(row_base, point)
    if v_now is None or v_base is None:
        why = ("总烃组分不全（CH4/C2H6/C2H4/C2H2 缺一即不判，缺的那一截会让和偏低）"
               if point == "total_hc" else f"{point} 在当前值或基线里缺失")
        return mk(LEVEL_UNKNOWN, why, value_now=v_now, value_base=v_base)
    if elapsed_days is None or elapsed_days < min_days:
        return mk(LEVEL_UNKNOWN,
                  f"两端时间差 {elapsed_days if elapsed_days is not None else '未知'} 天，"
                  f"小于最小可判间隔 {min_days} 天（除以过小的时间差会得到假告警）",
                  value_now=v_now, value_base=v_base)

    delta = v_now - v_base
    if v_base <= 0:
        # ★分母为 0 → 不表态，绝不"正常"★ 同 alerts.co_over_co2 对 co2=0 的处置：
        # 算术上算不出来的格子给绿色，就是屏幕上的漏报。而这一格真要紧时
        # （基线 0 → 现在 30 ppm）绝对值与绝对速率两条判据都在看着。
        return mk(LEVEL_UNKNOWN,
                  f"基线{point}={v_base}，相对速率的分母为 0，无定义（★不是正常★）",
                  value_now=v_now, value_base=v_base, delta=delta)
    if 0 < delta < min_delta:
        # 只有"涨了但涨得比噪声还小"才走这条；涨得多的、以及在降的，都不走这里。
        # ★这个闸门的作用域是可以算出来的★：设注意值为 w%，它只在
        # 基线 < min_delta/(w/100) 时才可能挡下一次本会命中的判定。
        w = _thr(rule, "warn")
        scope = (f"，此闸门只在基线 < {min_delta / (w / 100.0):.1f} ppm 时才可能"
                 f"挡下一次本会命中的判定" if w else "")
        return mk(LEVEL_NORMAL,
                  f"增量 {delta:.3f} ppm 未超过噪声底 {min_delta} ppm —— "
                  f"基线只有 {v_base:.2f} ppm 时百分比会被噪声支配{scope}",
                  value_now=v_now, value_base=v_base, delta=delta)

    # γr = (Δ/基线) ÷ Δt(月) × 100%，Δt(月) = elapsed_days / month_days
    per_day_pct = (delta / v_base) / elapsed_days * 100.0
    shown = per_day_pct * month_days
    # ★负增长不取绝对值★ 同绝对速率
    lvl = LEVEL_NORMAL if shown <= 0 else rule_level(shown, rule)
    reason = "总烃未增长（负增长按正常处理，不取绝对值）" if shown <= 0 else ""
    return mk(lvl, reason, value_now=v_now, value_base=v_base, delta=delta,
              rate_per_day=per_day_pct, shown=shown)


def evaluate_relative(row_now: Dict[str, Any], row_base: Optional[Dict[str, Any]],
                      elapsed_days: Optional[float], rules: Dict[str, Any],
                      *, min_days: float, month_days: float, min_delta: float,
                      points: Iterable[str] = RELATIVE_POINTS
                      ) -> Dict[str, RateResult]:
    """一台变压器的相对产气速率判据。"""
    return {p: evaluate_point_relative(p, row_now, row_base, elapsed_days,
                                       rules.get(p), min_days=min_days,
                                       month_days=month_days, min_delta=min_delta)
            for p in points}


# ── 绝对产气速率（DL/T 722-2014）─────────────────────────────────────────────
#
#     γa = (Ci₂ − Ci₁)/Δt × m/ρ                       单位 mL/天
#
# 导则里 m 是设备总油量(t)、ρ 是油密度(t/m³)，凑巧约掉之后就是 mL/d。
# ★我们不换算成 t★：铭牌上标的是 kg 和 kg/L，而 0.89 kg/L = 0.89 t/m³ 是恒等式、
# 180 kg = 0.18 t 却不是。两个数一个要换一个不要换，迟早有人"顺手把两个都换了"。
# 所以改写成一眼能看懂量纲的形式，除法只做一次：
#
#     油体积 V[L]  = oil_mass_kg / oil_density_kg_per_l      180/0.89 = 202.2 L
#     γa[mL/天]    = ΔC[μL/L] / Δt[天] × V[L] / 1000         μL → mL
#
# ★这条判据为什么必须按台算，而不像别的判据那样全局一份阈值★
# m 是**线性**因子。同样涨 1 ppm/天：202 L 的机器产气 0.2 mL/d，30 t 的机器
# 产 33.7 mL/d —— 差 167 倍。所以同一个 6 mL/d 的注意值，对小机器几乎不可能触发，
# 对大机器则比我们已有的 30 ppm/天 严厉两个数量级。★铭牌填错一个千倍的数不会
# 报错，只会让这条判据永不触发★，这就是字段名里带单位的原因。
#
# ★开放式 / 隔膜式★ 导则的注意值分两栏（总烃 6/12、乙炔 0.1/0.2 mL/d），
# 取决于储油柜形式，而铭牌里没有这一项。一律取**开放式那一栏**（数值更小 = 更严），
# 同 voltage_kv 不参与选乙炔阈的先例：★缺一个字段绝不能成为放宽阈值的理由★。
def oil_volume_l(mass_kg: Optional[float],
                 density_kg_per_l: Optional[float]) -> Optional[float]:
    """铭牌的 kg 与 kg/L → 油体积(L)。任一缺失/非正 → None（= 不可判，不是 0）。"""
    if mass_kg is None or density_kg_per_l is None:
        return None
    if mass_kg <= 0 or density_kg_per_l <= 0:
        return None
    return mass_kg / density_kg_per_l


def evaluate_point_absolute_gas(point: str, row_now: Dict[str, Any],
                                row_base: Optional[Dict[str, Any]],
                                elapsed_days: Optional[float],
                                rule: Optional[Dict[str, Any]],
                                *, min_days: float,
                                volume_l: Optional[float]) -> RateResult:
    """单个量的**绝对产气速率**（mL/天）。比浓度速率多一条"铭牌没油量"的闸门。"""
    window, unit = "absolute_gas", "mL/天"
    mk = lambda lvl, reason, **kw: RateResult(  # noqa: E731
        point=point, window=window, unit=unit, level=lvl, reason=reason,
        warn=_thr(rule, "warn") if rule else None,
        alarm=_thr(rule, "alarm") if rule else None,
        op=(rule.get("op", ">") if rule else None),
        **{"value_now": None, "value_base": None, "elapsed_days": elapsed_days,
           "rate_per_day": None, "shown": None, "delta": None, **kw})

    if rule is None:
        return mk(LEVEL_UNKNOWN,
                  f"rate_limits.absolute_gas 里没有 {point} 的阈值，未标定")
    if volume_l is None:
        # ★这一格是"缺台账"，不是"正常"★ 界面必须画成未标定并说出缺的是什么，
        # 否则一台没填油量的变压器会永远显示绿色，而它其实一次都没判过。
        return mk(LEVEL_UNKNOWN,
                  "铭牌缺总油量或油密度（oil_mass_kg / oil_density_kg_per_l），"
                  "绝对产气速率算不出来 —— ★这是「没判」不是「合格」★")
    if row_base is None:
        return mk(LEVEL_UNKNOWN, "没有可比对的基线（该窗口内没留存过零时数据）")

    v_now = point_value(row_now, point)
    v_base = point_value(row_base, point)
    if v_now is None or v_base is None:
        why = ("总烃组分不全（CH4/C2H6/C2H4/C2H2 缺一即不判）"
               if point == "total_hc" else f"{point} 在当前值或基线里缺失")
        return mk(LEVEL_UNKNOWN, why, value_now=v_now, value_base=v_base)
    if elapsed_days is None or elapsed_days < min_days:
        return mk(LEVEL_UNKNOWN,
                  f"两端时间差 {elapsed_days if elapsed_days is not None else '未知'} 天，"
                  f"小于最小可判间隔 {min_days} 天（除以过小的时间差会得到假告警）",
                  value_now=v_now, value_base=v_base)

    delta = v_now - v_base
    shown = delta / elapsed_days * volume_l / 1000.0        # μL/L → mL
    # ★负增长不取绝对值★ 同另外两套速率
    lvl = LEVEL_NORMAL if shown <= 0 else rule_level(shown, rule)
    reason = "该量未增长（负增长按正常处理，不取绝对值）" if shown <= 0 else ""
    return mk(lvl, reason, value_now=v_now, value_base=v_base, delta=delta,
              rate_per_day=shown, shown=shown)


def evaluate_absolute_gas(row_now: Dict[str, Any], row_base: Optional[Dict[str, Any]],
                          elapsed_days: Optional[float], rules: Dict[str, Any],
                          *, min_days: float, volume_l: Optional[float],
                          points: Iterable[str] = ABSOLUTE_GAS_POINTS
                          ) -> Dict[str, RateResult]:
    """一台变压器的绝对产气速率判据。`volume_l` 由该台**自己的铭牌**算出。"""
    return {p: evaluate_point_absolute_gas(p, row_now, row_base, elapsed_days,
                                           rules.get(p), min_days=min_days,
                                           volume_l=volume_l)
            for p in points}


def worst(results: Dict[str, RateResult]) -> Tuple[int, list]:
    """最高电平 + 命中的量。★-1 不参与取最大★——不表态不是"比正常好"。"""
    hits = [r for r in results.values() if r.level >= LEVEL_WARN]
    lvl = max([r.level for r in results.values() if r.level >= LEVEL_NORMAL],
              default=LEVEL_UNKNOWN)
    return lvl, sorted(hits, key=lambda r: (-r.level, r.point))
