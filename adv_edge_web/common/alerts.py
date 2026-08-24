"""按点位算报警电平 —— 柱状图上色用。

═══════════════════════════════════════════════════════════════════════════
★为什么不得不在这里重写一遍评估器（本模块唯一的风险，先说清楚）★
═══════════════════════════════════════════════════════════════════════════
采集器上报的 `event_warn`/`event_alarm` 是**按类别**编码的，不是按点位：
`ALERT_GAS_LIMIT`(bit 1) 的含义是"h2/ch4/c2h6/c2h4/c2h2 **任一**越阈"，
alert_codes.h 里明写着"哪一种看该行列值"。所以掩码**没有能力**告诉界面
是哪一种气体越限 —— 要给每根柱子上色，只能拿同一套阈值再判一次。

一份逻辑两处实现，就有静默漂移的可能：采集器判了告警、界面画成绿色，
那是屏幕上的漏报。所以本模块**不只是重算，还要和权威掩码对账**：
`cross_check()` 把逐点电平折回类别掩码，与该行真实的 event_warn/event_alarm
比对，不一致就如实报出去让界面喊出来。★不许把不一致吞掉★。

阈值来源是 `stack.json` 的 `alert_limits`（与采集器**同一份配置**），
语义逐条对照 `edge_collector/include/alert_codes.h::alertLevel` 移植：
  · 缺失或质量非 GOOD → 不表态（电平 0），★绝不当成"正常"★
  · 先判 alarm 再判 warn（LE 方向下 alarm 阈更低，这个顺序天然正确）
  · total_hc 用**派生和**判，且组分不全则不判
"""
from typing import Any, Dict, List, Optional

from .db import QueryError, ring_columns

#: 界面上"这一项没有阈值可判"与"判过且正常"必须分开。
#: alert_limits 里压根没有 co / co2 —— 它们不是正常，是**没判过**。
# ★电平就是"到了阈值梯子的第几级"★（数字为准，叫法随标准而异）
#   IEEE C57.104-91 ：正常 / 须注意 / 异常 / 危险            （第 4 级空着）
#   手册 v2 四级    ：正常 / 注意值1 / 注意值2 / 告警值 / 停运值
# 2026-08-07 加第 4 级（LEVEL_TRIP）。现网所有点位的 `trip` 都是 None（未标定），
# 所以这一级现在到不了 —— 它是结构先行，等 standards/ 那条解析链路统一供值。
LEVEL_NORMAL, LEVEL_WARN, LEVEL_ALARM, LEVEL_DANGER, LEVEL_TRIP = 0, 1, 2, 3, 4
LEVEL_UNKNOWN = -1      # 缺失 / 质量坏 / 无阈值：不表态
#: ★最高电平，给前端/测试当上界用★ 写死 3 的地方会在第 4 级出现时静默截断
LEVEL_MAX = LEVEL_TRIP


def _hit(value: float, thr: float, op: str) -> bool:
    if op == ">=":
        return value >= thr
    if op == ">":
        return value > thr
    if op == "<=":
        return value <= thr
    # ★不许默认成 ">="★ oil_level 是 "<=" 方向（越低越坏），
    # 默默按 ">=" 判的后果是油位掉到底也永不报警 —— 一条无声的漏报通道。
    raise QueryError(f"alert_limits 里有不认识的方向：{op!r}")


#: 阈值梯子的四级，由高到低。★顺序即判定顺序★
_LADDER_KEYS = ("trip", "danger", "alarm", "warn")


def has_any_level(rule: Optional[Dict[str, Any]]) -> bool:
    """这条规则里有没有**任何**一级是标定过的。

    ★`rule is not None` 不等于"有阈值可判"★ —— 四级都写 null 的规则是个空壳，
    界面把它当"有阈值"就会画成绿色（＝查过且合格），而其实一次都没判过。
    """
    return bool(rule) and any(rule.get(k) is not None for k in _LADDER_KEYS)


def _lv(rule: Optional[Dict[str, Any]], key: str) -> Optional[float]:
    """梯子上某一级的阈值；None = 该量未标定这一级（★不是 0★）。

    ★四级都可能是 None，warn/alarm 也不例外★ —— 梯子从上往下填、null 留给低档
    （见 `_level`）。所以取值一律走这里，不许写 `float(rule["warn"])`：
    那会在只标了 alarm/danger 的点位上抛 TypeError，而这个模块跑在渲染路径上，
    抛出去的表现是**整块柱状图不显示**。
    """
    if not rule or rule.get(key) is None:
        return None
    return float(rule[key])


def _dv(rule: Optional[Dict[str, Any]]) -> Optional[float]:
    """第三级阈值；None = 该量未标定这一级。"""
    return _lv(rule, "danger")


def _tv(rule: Optional[Dict[str, Any]]) -> Optional[float]:
    """第四级（停运）阈值；None = 该量未标定这一级。"""
    return _lv(rule, "trip")


def _level(value: Optional[float], rule: Dict[str, Any]) -> int:
    """单点电平。移植自 alert_codes.h::alertLevel。"""
    if value is None:
        return LEVEL_UNKNOWN
    op = rule.get("op", ">=")
    # 从最严重的一级往下判（"<=" 方向下高级别的阈值更低，这个顺序天然正确）
    # ★四级都可以是 None = 该量未标定这一级★，不是 0 —— 0 在 ">" 方向下恒成立。
    # 梯子**从上往下填、null 留给低档**（2026-08-07 用户定）：一个点位只标到
    # 两个数时写 {warn:null, alarm:85, danger:95}，不写 {warn:85, alarm:95, danger:null}。
    # 后者让这个量永远到不了第 3 级，严重度天花板被静默封死；前者只是判重一档。
    ladder = ((rule.get("trip"), LEVEL_TRIP),
              (rule.get("danger"), LEVEL_DANGER),
              (rule.get("alarm"), LEVEL_ALARM),
              (rule.get("warn"), LEVEL_WARN))
    # ★四级全空 = 这个点位压根没有可判的阈值 → 不表态，绝不返回"正常"★
    #   这条路在 warn/alarm 还是必填的年代不可达；把它们改成可空的那一刻就打开了。
    #   落到 LEVEL_NORMAL 的话，界面会拿一个空规则画绿色 —— 而绿色的含义是
    #   "查过且合格"。把没查过的画成绿色，就是屏幕上的漏报（同 co/co2 那条先例）。
    if all(t is None for t, _ in ladder):
        return LEVEL_UNKNOWN
    for thr, lvl in ladder:
        if thr is not None and _hit(value, float(thr), op):
            return lvl
    return LEVEL_NORMAL


def quality_good(quality_mask: Optional[int], point: str) -> bool:
    """该点本轮是否"存在且质量 GOOD"。

    ★位号必须从 meta.cache_columns 现查★ —— `CORE_POINTS` 的下标不等于
    任何一台盒子上的位号（那份清单是冻结时定的，各机可能不同）。
    写死一张 气体→位号 表，在冻结清单不同的盒子上就会读到**别的点**的质量位，
    表现是一根绿柱子压在一个坏掉的传感器上。
    """
    if quality_mask is None:
        return False
    cols = ring_columns()
    try:
        bit = cols.index(point)
    except ValueError:
        return False
    if bit >= 63:          # quality_mask 是 63 位有符号整数（cache_schema.h:65）
        raise QueryError(f"{point} 的位号 {bit} 超出 quality_mask 宽度")
    return bool(int(quality_mask) >> bit & 1)


def evaluate(row: Dict[str, Any], points: List[str], limits: Dict[str, Any]
             ) -> Dict[str, Dict[str, Any]]:
    """逐点算电平 + 带上阈值，供界面画柱子。

    返回 {point: {value, level, warn, alarm, op, has_limit, quality}}。
    ★三种"不是告警"的状态必须能分开★：
      · level 0        判过，正常          → 界面绿
      · level -1 + 有值 质量坏，不表态      → 界面中性 + 说明
      · has_limit=False 压根没有阈值(co/co2) → 界面中性，★绝不能绿★
    绿色的含义是"查过且合格"，把没查过的画成绿色就是骗人。
    """
    qm = row.get("quality_mask")
    out: Dict[str, Dict[str, Any]] = {}
    for p in points:
        rule = limits.get(p)
        v = row.get(p)
        good = quality_good(qm, p)
        if rule is None:
            lvl = LEVEL_UNKNOWN
        elif v is None or not good:
            lvl = LEVEL_UNKNOWN
        else:
            lvl = _level(float(v), rule)
        out[p] = {
            "value": v,
            "level": lvl,
            "quality": good,
            "has_limit": has_any_level(rule),
            "warn": _lv(rule, "warn"),
            "alarm": _lv(rule, "alarm"),
            "danger": _dv(rule),
            "trip": _tv(rule),
            "op": rule.get("op", ">=") if rule else None,
        }
    return out


#: 派生总烃的四个组分（alert_codes.h：组分不全则不判）
_THC_PARTS = ("ch4", "c2h6", "c2h4", "c2h2")
#: 五种特征气体，折回 ALERT_GAS_LIMIT(bit 1)
_GAS_LIMIT_POINTS = ("h2", "ch4", "c2h6", "c2h4", "c2h2")
_BIT_GAS_LIMIT, _BIT_TOTAL_HC, _BIT_GAS_CONTENT = 1, 3, 4
#: 2026-07-31 追加：CO/CO2 越限（两者共用一位）与纤维素降解（比值）
_BIT_CO_LIMIT, _BIT_CELLULOSE = 5, 6
#: bit7 = TDCG（六种可燃气之和，★含 CO，不是总烃★）
#: bit24/bit25 = 跨类别的"到了第 3 / 第 4 级"旗子
#: （双掩码只有两级，更高的档用独立位承载；见 alert_codes.h 的位注册表）
_BIT_TDCG, _BIT_KEYGAS_DANGER, _BIT_KEYGAS_TRIP = 7, 24, 25
#: TDCG 的六个组分（alert_codes.h：组分不全则不判）
_TDCG_PARTS = ("h2", "ch4", "c2h6", "c2h4", "c2h2", "co")


def derived_tdcg(row: Dict[str, Any], limits: Dict[str, Any]) -> Dict[str, Any]:
    """TDCG = H2+CH4+C2H6+C2H4+C2H2+CO（六种可燃气）。

    ★TDCG 不是总烃★ `total_hc` 是 CH4+C2H6+C2H4+C2H2（四种烃）。
    拿四气之和去比 IEEE 的 720/1920/4630 会**系统性低估** = 漏报。
    两者并存，各判各的，界面上要分别标清楚。
    ★组分不全则不判★：缺一种就少算一截，同样是低估。
    """
    rule = limits.get("tdcg")
    qm = row.get("quality_mask")
    vals = []
    for p in _TDCG_PARTS:
        v = row.get(p)
        if v is None or not quality_good(qm, p):
            vals = None
            break
        vals.append(float(v))
    s = sum(vals) if vals is not None else None
    lvl = _level(s, rule) if (rule and s is not None) else LEVEL_UNKNOWN
    return {"value": s, "level": lvl, "quality": s is not None,
            "has_limit": has_any_level(rule), "parts": list(_TDCG_PARTS),
            "warn": _lv(rule, "warn"),
            "alarm": _lv(rule, "alarm"),
            "danger": _dv(rule),
            "trip": _tv(rule),
            "op": rule.get("op", ">") if rule else None}


def co_over_co2(row: Dict[str, Any], limits: Dict[str, Any]) -> Dict[str, Any]:
    """CO/CO2 比值 —— 纤维素（纸绝缘）降解判据。

    ★方向是 CO 除以 CO2，越大越坏★ 检索到的标准表述普遍用倒数 CO2/CO
    （<3 涉及固体绝缘、>7 正常老化）；本项目按用户指定用 CO/CO2：
        ≤0.10 正常 · >0.10 较高温度下降解 · >0.33 可能严重过热，立即检修
    换算：0.33 ↔ CO2/CO≈3（与标准对得上）；0.10 ↔ CO2/CO=10（比标准的 7 更早报，
    方向对，漏报优先）。★写反判据就完全颠倒★，与 `alert_codes.h` 保持一致。

    ★退化情形一律不表态★ co2 缺失/质量坏/**等于 0** 时返回 -1。
    `co2==0 且 co>0` 算术上最坏却算不出来，给它"正常"就是屏幕上的漏报。
    """
    rule = limits.get("co_over_co2")
    qm = row.get("quality_mask")
    co, co2 = row.get("co"), row.get("co2")
    okc = co is not None and quality_good(qm, "co")
    okd = co2 is not None and quality_good(qm, "co2") and float(co2) > 0
    ratio = (float(co) / float(co2)) if (okc and okd) else None
    lvl = _level(ratio, rule) if (rule and ratio is not None) else LEVEL_UNKNOWN
    return {"value": round(ratio, 4) if ratio is not None else None,
            "co": co, "co2": co2,          # ★绝对值摆在旁边★ 低浓度时比值噪声大，
                                            # 但我们不抑制判定，只给人折价的依据
            "level": lvl, "quality": ratio is not None,
            "has_limit": has_any_level(rule),
            "warn": _lv(rule, "warn"),
            "alarm": _lv(rule, "alarm"),
            "danger": _dv(rule),
            "trip": _tv(rule),
            "op": rule.get("op", ">") if rule else None}


def derived_total_hc(row: Dict[str, Any], limits: Dict[str, Any]
                     ) -> Dict[str, Any]:
    """总烃：★用派生和判，不是用采到的 total_hc 列判★

    环里有一列采集来的 `total_hc`（SIML1.TotalHC），而采集器的
    `ALERT_TOTAL_HC` 判的是 ch4+c2h6+c2h4+c2h2 的**派生和**，且四个组分
    齐全才判。两者在演示数据上碰巧相等，现场没有任何理由一定相等。
    这里跟着采集器走（用派生和上色），显示的仍是采到的那个值 ——
    两者差得多时由 `sum_gap` 报出来，不要让它变成一个没人知道的差异。
    """
    rule = limits.get("total_hc")
    parts = []
    for p in _THC_PARTS:
        v = row.get(p)
        if v is None or not quality_good(row.get("quality_mask"), p):
            parts = None
            break
        parts.append(float(v))
    s = sum(parts) if parts is not None else None
    lvl = _level(s, rule) if (rule and s is not None) else LEVEL_UNKNOWN
    shown = row.get("total_hc")
    gap = None
    if s is not None and shown is not None:
        gap = round(float(shown) - s, 4)
    return {"value": shown, "derived_sum": s, "sum_gap": gap,
            "level": lvl, "quality": s is not None,
            "has_limit": has_any_level(rule),
            "warn": _lv(rule, "warn"),
            "alarm": _lv(rule, "alarm"),
            "danger": _dv(rule),
            "trip": _tv(rule),
            "op": rule.get("op", ">=") if rule else None}


def cross_check(row: Dict[str, Any], per_point: Dict[str, Dict[str, Any]],
                thc: Dict[str, Any], ratio: Dict[str, Any],
                tdcg: Dict[str, Any]) -> Dict[str, Any]:
    """★把逐点电平折回类别掩码，与采集器写的那两个数对账★

    对不上说明本模块与 alert_codes.h 漂移了（改了阈值语义、加了点位、
    或者配置被热改过而这行是旧阈值算的）。**如实报出去**，界面喊出来。
    悄悄以本模块为准 = 屏幕上的结论和系统的结论不一致，而没人知道。
    """
    want_w = want_a = 0
    lvl = max((per_point[p]["level"] for p in _GAS_LIMIT_POINTS
               if p in per_point), default=LEVEL_UNKNOWN)
    if lvl >= LEVEL_WARN:
        want_w |= 1 << _BIT_GAS_LIMIT
    if lvl >= LEVEL_ALARM:
        want_a |= 1 << _BIT_GAS_LIMIT
    if thc["level"] >= LEVEL_WARN:
        want_w |= 1 << _BIT_TOTAL_HC
    if thc["level"] >= LEVEL_ALARM:
        want_a |= 1 << _BIT_TOTAL_HC
    gc = per_point.get("gas_content")
    if gc:
        if gc["level"] >= LEVEL_WARN:
            want_w |= 1 << _BIT_GAS_CONTENT
        if gc["level"] >= LEVEL_ALARM:
            want_a |= 1 << _BIT_GAS_CONTENT
    # CO/CO2 越限：两者共用一位，取最高电平（同 alert_codes.h）
    cl = max((per_point[p]["level"] for p in ("co", "co2") if p in per_point),
             default=LEVEL_UNKNOWN)
    if cl >= LEVEL_WARN:
        want_w |= 1 << _BIT_CO_LIMIT
    if cl >= LEVEL_ALARM:
        want_a |= 1 << _BIT_CO_LIMIT
    # 纤维素降解（比值）
    if ratio["level"] >= LEVEL_WARN:
        want_w |= 1 << _BIT_CELLULOSE
    if ratio["level"] >= LEVEL_ALARM:
        want_a |= 1 << _BIT_CELLULOSE
    # TDCG（六种可燃气之和）
    if tdcg["level"] >= LEVEL_WARN:
        want_w |= 1 << _BIT_TDCG
    if tdcg["level"] >= LEVEL_ALARM:
        want_a |= 1 << _BIT_TDCG
    # ★高等级旗子：任一关键量到第 3/第 4 级就置，且必须同时进两条掩码★
    # （破坏 alarm ⊆ warn 会连累 center_web 的事件判型，见 alert_codes.h::alertSet）
    _keygas = ("h2", "ch4", "c2h6", "c2h4", "c2h2", "co", "co2")
    hi = max([per_point[p]["level"] for p in _keygas if p in per_point]
             + [tdcg["level"], thc["level"], ratio["level"]], default=LEVEL_UNKNOWN)
    if hi >= LEVEL_DANGER:
        want_w |= 1 << _BIT_KEYGAS_DANGER
        want_a |= 1 << _BIT_KEYGAS_DANGER
    # ★两个独立的 if，不许写成 elif★ 第 4 级同时也是"到了第 3 级"，两位都要置。
    # 写成 elif 的话最严重的那档反而丢掉 bit24，中心按 bit24 筛高危会恰好漏掉
    # 最该看的行 —— 与 alert_codes.h::alertSet 里那两个独立 if 是同一条约束，
    # 这里漂了就是"采集器置了两位、界面只认一位"的对账失败。
    if hi >= LEVEL_TRIP:
        want_w |= 1 << _BIT_KEYGAS_TRIP
        want_a |= 1 << _BIT_KEYGAS_TRIP

    # 只比对本模块能推出的那几位，其余位（乙炔检出/质量/油温…）不在管辖范围
    care = ((1 << _BIT_GAS_LIMIT) | (1 << _BIT_TOTAL_HC) | (1 << _BIT_GAS_CONTENT)
            | (1 << _BIT_CO_LIMIT) | (1 << _BIT_CELLULOSE) | (1 << _BIT_TDCG)
            | (1 << _BIT_KEYGAS_DANGER) | (1 << _BIT_KEYGAS_TRIP))
    got_w = (int(row.get("event_warn") or 0)) & care
    got_a = (int(row.get("event_alarm") or 0)) & care
    agrees = (want_w == got_w) and (want_a == got_a)
    return {
        "agrees": agrees,
        "reason": None if agrees else (
            f"界面按 alert_limits 算出 warn=0b{want_w:b}/alarm=0b{want_a:b}，"
            f"而这一行采集器写的是 warn=0b{got_w:b}/alarm=0b{got_a:b}。"
            "两者应当一致；不一致说明阈值被改过（旧行按旧阈值算）"
            "或本模块与 alert_codes.h 漂移了，柱子颜色可能不可信。"),
    }
