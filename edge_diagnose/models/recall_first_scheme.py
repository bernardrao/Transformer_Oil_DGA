"""
召回优先完整方案（两级）—— 收尾整合：阈值闸门 + 历史趋势判别 + D-S证据分型。

链路（关键的召回安全性约束，务必保持）：
    第一级  闸门（终局决定 放行/复检）：
        · 有历史数据 -> history_discriminator.discriminate（趋势判别，产气速率+Z-score
          +持续性）；判 NORMAL_STABLE 才放行。
        · 只有单次采样 -> recall_first_triage.triage_snapshot（浓度+放电指纹+油温闸门，
          比值参数不动）。
    第二级  D-S 证据分型（**只在"复检"集上跑，用于分型/排序，绝不把样本判回正常**）：
        · 被闸门放行的样本根本不进入 D-S；
        · 复检样本即使 D-S 融合信任度倾向"正常"，决定仍保持"复检"（人工兜底）；
        · D-S 高冲突（>= CONFLICT_THRESHOLD）时转人工复核 —— 这也是召回安全的。

召回安全性的本质：漏报（把真故障判成正常）只可能发生在"放行"这一步，而放行完全由
第一级闸门决定，D-S 不参与放行 -> item1/item2 保证的"放电漏报0"不会被融合步破坏。

诚实分级（勿混为一谈）：
    · 第一级快照闸门：已在 2321 真实数据上实测（放电漏报0 / 复检68 / 过热残余38）。
    · 历史趋势判别：仅在合成序列上验证逻辑（自测4/4），未用真实时序数据标定。
    · 第二级 D-S 的 BPA 数值为占位（demo），且已知存在高冲突问题（见验证文档），
      其分型输出未标定，不能当作已验证的置信度。
"""

from dataclasses import dataclass
from typing import Dict, Optional, Sequence

from shared.iec60599_table import get_fault_code
from shared.ds_evidence import gas_ratio_bpa, dempster_combine, CONFLICT_THRESHOLD
from edge_diagnose.models.recall_first_triage import triage_snapshot, _ratios
from shared.history_discriminator import discriminate

# 分支证据 BPA（占位 demo：真实值应来自实际局放/油温测量的置信度）------------
BRANCH_BPA = {
    "PD_CONFIRM":      {"局部放电": 0.35, "电弧放电": 0.20, "Θ": 0.45},  # 放电分支倾向
    "OILTEMP_CONFIRM": {"过热": 0.55, "Θ": 0.45},                       # 过热分支倾向
}


@dataclass
class Diagnosis:
    decision: str               # "NORMAL"(放行) | "REVIEW"(复检) —— 由第一级闸门终局决定
    route: str                  # AUTO_NORMAL | PD_CONFIRM | OILTEMP_CONFIRM | HUMAN_CONFLICT
    gate_stage: str             # "history" | "snapshot"
    suspected_type: Optional[str]   # D-S 融合分型（仅复检集；顾问建议：绝不据此判回正常）
    fused_belief: Optional[Dict[str, float]]
    conflict: Optional[float]
    reason: str


def _classify_review(h2, ch4, c2h6, c2h4, c2h2, route) -> Diagnosis:
    """第二级：只对复检样本做 D-S 分型/排序，决定恒为 REVIEW，绝不判回正常。"""
    r1, r2, r3 = _ratios(h2, ch4, c2h6, c2h4, c2h2)
    gas_bpa = gas_ratio_bpa(r1, r2, r3)          # 复用算法1的比值BPA（参数不动）
    branch_bpa = BRANCH_BPA.get(route)
    if branch_bpa is None:
        return Diagnosis(decision="REVIEW", route=route, gate_stage="", suspected_type=None,
                         fused_belief=None, conflict=None, reason="复检（无分支证据）")
    try:
        fused, conflict = dempster_combine(gas_bpa, branch_bpa)
    except ValueError:
        # 高冲突：转人工复核（召回安全——仍是复检，不判正常）
        return Diagnosis(decision="REVIEW", route="HUMAN_CONFLICT", gate_stage="",
                         suspected_type=None, fused_belief=None, conflict=CONFLICT_THRESHOLD,
                         reason="D-S证据高冲突 -> 转人工复核")
    # 取最高信任度作为"嫌疑类型"（仅供分型/排序）。排除 Θ 与"正常"——已进复检的样本
    # 不应再显示"分型倾向:正常"（避免误读；且不影响放行决定，决定恒为复检）。
    suspected = max((k for k in fused if k not in ("Θ", "正常")),
                    key=lambda k: fused[k], default=None)
    return Diagnosis(decision="REVIEW", route=route, gate_stage="", suspected_type=suspected,
                     fused_belief=fused, conflict=conflict,
                     reason=f"复检；D-S分型倾向:{suspected}（仅排序用，不改放行决定）")


class RecallFirstScheme:
    def diagnose(self,
                 h2, ch4, c2h6, c2h4, c2h2,
                 history_gas: Optional[Dict[str, Sequence[float]]] = None,
                 history_oil_temp: Optional[Sequence[float]] = None,
                 oil_temp_abnormal: Optional[bool] = None) -> Diagnosis:
        # -------- 第一级：闸门（终局决定 放行/复检）--------
        if history_gas is not None:
            # 历史路径：趋势判别（相对自身基线）+ 快照绝对浓度闸门，两个必须同时放行才放行。
            # 关键：discriminate 用该台自身基线，会把"长期高但平"（如稳定型局放，H2常年≈85）
            # 的绝对高值洗白成正常；必须叠加 triage_snapshot 的绝对浓度/放电指纹底线，
            # 否则漏报。以传入的 (h2..c2h2) 作为最新一次读数跑绝对闸门。
            trend = discriminate(history_gas, history_oil_temp)
            snap = triage_snapshot(h2, ch4, c2h6, c2h4, c2h2, oil_temp_abnormal)
            cleared = (trend.status == "NORMAL_STABLE") and (snap.decision == "CLEAR_NORMAL")
            # 路由：趋势报异常用趋势路由；趋势平稳但绝对闸门拦下则用快照路由
            route = trend.route if trend.status != "NORMAL_STABLE" else snap.route
            tr = trend
            stage = "history"
        else:
            tr = triage_snapshot(h2, ch4, c2h6, c2h4, c2h2, oil_temp_abnormal)
            cleared = tr.decision == "CLEAR_NORMAL"
            route = tr.route
            stage = "snapshot"

        if cleared:
            # 放行的样本根本不进入 D-S —— 这是召回安全的关键
            return Diagnosis("NORMAL", "AUTO_NORMAL", stage, None, None, None, tr.reason)

        # -------- 第二级：D-S 只在复检集上分型 --------
        d = _classify_review(h2, ch4, c2h6, c2h4, c2h2, route)
        d.gate_stage = stage
        return d


# ---------------------------------------------------------------------------
# 端到端验证：在 2321 快照数据上跑整条链，确认闸门保证未被 D-S 破坏
# （放电漏报仍应=0，过热残余仍应=38，复检仍应=68）
# ---------------------------------------------------------------------------
def _evaluate():
    import pandas as pd
    df = pd.read_excel("data/dga_2321.xlsx")
    放电 = {"局部放电", "低能放电", "高能放电"}
    过热 = {"低温过热", "中温过热", "高温过热"}
    scheme = RecallFirstScheme()

    n_norm = n_fault = 0
    norm_cleared = norm_review = 0
    miss = {"放电": 0, "过热": 0}
    ds_ran = ds_conflict = 0

    for _, row in df.iterrows():
        d = scheme.diagnose(row["H2"], row["CH4"], row["C2H6"], row["C2H4"], row["C2H2"])
        is_normal = row["故障类型"] == "正常"
        grp = "放电" if row["故障类型"] in 放电 else ("过热" if row["故障类型"] in 过热 else "正常")
        if is_normal:
            n_norm += 1
            norm_cleared += (d.decision == "NORMAL")
            norm_review += (d.decision == "REVIEW")
        else:
            n_fault += 1
            if d.decision == "NORMAL":
                miss[grp] += 1
        if d.decision == "REVIEW" and d.gate_stage == "snapshot":
            ds_ran += 1
            ds_conflict += (d.route == "HUMAN_CONFLICT")

    print("=" * 74)
    print("召回优先完整方案 端到端验证（2321快照数据，仅第一级+D-S分型）")
    print("=" * 74)
    print(f"正常 {n_norm} | 故障 {n_fault}")
    print(f"[放行/复检] 正常自动放行 {norm_cleared} | 复检(误报) {norm_review}"
          f" ({norm_review/n_norm*100:.1f}%)")
    print(f"[漏报] 放电 {miss['放电']} | 过热 {miss['过热']}(残余,交油温)")
    print(f"[D-S] 只在复检集上运行了 {ds_ran} 次做分型；其中高冲突转人工 {ds_conflict} 次")
    print()
    ok = (miss["放电"] == 0 and miss["过热"] == 38 and norm_review == 68)
    print(f"闸门保证校验: 放电漏报={miss['放电']}(应0) 过热残余={miss['过热']}(应38) "
          f"复检={norm_review}(应68)  ->  {'通过：D-S未破坏召回保证' if ok else '失败：数字被改动!'}")


def _evaluate_history_path():
    """历史路径端到端自测：趋势判别 + 绝对浓度闸门 取与（含'长期高但平'漏报洞的回归测试）。"""
    import numpy as np
    from shared.history_discriminator import SAMPLES_PER_DAY
    scheme = RecallFirstScheme()

    def series(days, h2_fn, temp_fn, seed):
        rng = np.random.default_rng(seed)
        n = days * SAMPLES_PER_DAY
        tt = np.arange(n) / SAMPLES_PER_DAY
        h2 = np.clip(h2_fn(tt) + rng.normal(0, 1.5, n), 0, None)
        temp = temp_fn(tt) + rng.normal(0, 0.8, n)
        return h2, temp

    print("\n" + "=" * 74)
    print("历史路径端到端自测（RecallFirstScheme.diagnose(history_gas=...)）")
    print("=" * 74)
    cases = []
    # ① 稳定正常：H2常年≈20、温平 -> 放行
    h2, tp = series(120, lambda t: 20 + 0*t, lambda t: 55 + 0*t, 1)
    cases.append(("① 稳定正常(H2≈20平)", h2, tp, "NORMAL"))
    # ② 发展型局放：H2 20->85升、温平 -> 复检(局放)
    h2, tp = series(120, lambda t: 20 + (85-20)*t/120, lambda t: 55 + 0*t, 2)
    cases.append(("② 发展型局放(H2升,温平)", h2, tp, "REVIEW"))
    # ③ 长期高但平：H2常年≈85、温平 -> 必须复检（自身基线会洗白，绝对闸门须兜住）
    h2, tp = series(120, lambda t: 85 + 0*t, lambda t: 55 + 0*t, 3)
    cases.append(("③ 长期高但平(H2≈85平, 稳定型局放形状)", h2, tp, "REVIEW"))

    ok = 0
    for name, h2, tp, expect in cases:
        latest = {"H2": float(h2[-1])}
        # 以最新一次读数作为快照绝对闸门输入（其余气体取低值，突出H2）
        d = scheme.diagnose(latest["H2"], 5.0, 3.0, 3.0, 0.0,
                            history_gas={"H2": h2}, history_oil_temp=tp)
        flag = "OK " if d.decision == expect else "!! "
        ok += (d.decision == expect)
        print(f"{flag}{name}: 决定={d.decision} 路由={d.route}  (期望{expect})  {d.reason}")
    print(f"历史路径自测通过 {ok}/{len(cases)}"
          f"  （③ 是'长期高但平'漏报洞的回归测试，必须为 REVIEW）")


if __name__ == "__main__":
    _evaluate()
    _evaluate_history_path()
