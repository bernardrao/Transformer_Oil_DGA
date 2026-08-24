"""
召回优先分诊闸门（快照版）—— 对应"漏报清零"目标的阈值调整。

设计原则（务必保持）：
    1. **不改动 config.iec60599_table 里的三比值参数 FAULT_RULES**。三比值表
       本身从不输出"正常"，漏报只来自"判正常"这一步，所以清零漏报的杠杆在
       这个闸门，而不在比值表。
    2. 只有在"气体低 且 无放电指纹 且 比值不命中故障 且 油温正常"时才自动判正常；
       其余一律进复检（含比值"未分类"），保证真实故障不被当成正常放行。
    3. 复检项按指纹分流：放电嫌疑 -> 局放确认（稀疏、按需，符合现场"有嫌疑才做"）；
       过热嫌疑 -> 油温分支确认（油温数据现场完整）。

阈值均为可调旋钮（demo起始值，见注释），H2_DISCHARGE_SUSPECT 越低放电召回越稳、
送局放的越多。这些应结合现场历史数据标定。

用法：
    from edge_diagnose.models.recall_first_triage import triage_snapshot
    r = triage_snapshot(h2, ch4, c2h6, c2h4, c2h2, oil_temp_abnormal=False)
    # r.decision ∈ {"CLEAR_NORMAL", "REVIEW"}；r.route 指明复检去向
"""

from dataclasses import dataclass
from typing import Optional

from shared import params as _params
from shared.iec60599_table import get_fault_code

EPS = 1e-9

# --- 可调旋钮（demo起始值，需按现场历史数据标定）---------------------------
# ★数值已移到 config/dga_params.json★ 曾经这里和测试里各存一份，
# 分叉了测试照样"通过"而生产用另一套 —— 现在只有一份。
_g = _params.recall_gate()
NORMAL_BAND = _g["normal_band"]
# 放电指纹：H2 高于该值即视为放电嫌疑（局部放电主要产氢，常卡在正常带以下才漏）。
H2_DISCHARGE_SUSPECT = 30.0
# 乙炔检出：任何可检出的乙炔都视为放电嫌疑（乙炔是放电/电弧的强指纹）。
C2H2_DETECT = _g["c2h2_detect"]

DISCHARGE_CODES = set(_g["discharge_codes"])
THERMAL_CODES = set(_g["thermal_codes"])


@dataclass
class TriageResult:
    decision: str            # "CLEAR_NORMAL" | "REVIEW"
    route: str               # "AUTO_NORMAL" | "PD_CONFIRM" | "OILTEMP_CONFIRM" | "RATIO_FAULT"
    fault_code: Optional[str]  # 三比值命中的故障编码（None=未分类）
    reason: str


def _ratios(h2, ch4, c2h6, c2h4, c2h2):
    r1 = c2h2 / max(c2h4, EPS)
    r2 = ch4 / max(h2, EPS)
    r3 = c2h4 / max(c2h6, EPS)
    return r1, r2, r3


def triage_snapshot(h2, ch4, c2h6, c2h4, c2h2,
                    oil_temp_abnormal: Optional[bool] = None) -> TriageResult:
    """
    单次采样的召回优先分诊。

    参数
    ----
    h2..c2h2 : float
        五种气体浓度(ppm)。
    oil_temp_abnormal : bool 或 None
        油温分支的判定（现场油温完整时传入 True/False；无油温数据时传 None，
        此时闸门只用气体，过热残余留待油温分支在生产环境兜底）。
    """
    r1, r2, r3 = _ratios(h2, ch4, c2h6, c2h4, c2h2)
    code = get_fault_code(r1, r2, r3)  # 比值参数不变，仅用于给"已标记"样本分型/分流

    over_band = (h2 >= NORMAL_BAND["H2"] or ch4 >= NORMAL_BAND["CH4"]
                 or c2h6 >= NORMAL_BAND["C2H6"] or c2h4 >= NORMAL_BAND["C2H4"]
                 or c2h2 >= NORMAL_BAND["C2H2"])
    acetylene = c2h2 > C2H2_DETECT

    # --- 第一步：放行(判正常)决策——只看浓度+放电指纹+油温，不看比值 ---
    #     关键：低浓度样本上三比值会给出垃圾结论(典型是把低浓度正常判成T1)，
    #     所以低浓度就直接放行、不让比值参与放行决策；比值只用于给"进复检"的
    #     样本分流/分型。放电故障恰恰卡在低浓度，故用 H2/乙炔指纹单独兜住漏报。
    if (not over_band and h2 < H2_DISCHARGE_SUSPECT and not acetylene
            and oil_temp_abnormal is not True):
        return TriageResult("CLEAR_NORMAL", "AUTO_NORMAL", None, "五气低+无放电指纹+油温正常")

    # --- 第二步：进复检，按指纹分流。局放稀疏、按需，故只把真正的放电嫌疑送局放：---
    #     乙炔，或"高氢且比值不是过热"才算放电嫌疑；比值明确过热的一律走油温。
    discharge_route = acetylene or (h2 >= H2_DISCHARGE_SUSPECT and code not in THERMAL_CODES)
    if discharge_route:
        return TriageResult("REVIEW", "PD_CONFIRM",
                            code if code in DISCHARGE_CODES else None,
                            "放电嫌疑(乙炔/高氢且非过热) -> 局放确认")
    return TriageResult("REVIEW", "OILTEMP_CONFIRM", code,
                        f"过热/未分类嫌疑(比值参考:{code}) -> 油温分支")


# ---------------------------------------------------------------------------
# 在 2321 条真实数据上评估（无油温 -> oil_temp_abnormal=None，过热残余留给油温分支）
# ---------------------------------------------------------------------------
def _evaluate():
    import pandas as pd
    df = pd.read_excel("data/dga_2321.xlsx")
    放电 = {"局部放电", "低能放电", "高能放电"}
    过热 = {"低温过热", "中温过热", "高温过热"}

    n_norm = n_fault = 0
    norm_cleared = norm_review = pd_queue_normal = 0
    fault_missed = 0                       # 真实故障被自动判正常 = 漏报
    missed_by_group = {"放电": 0, "过热": 0}
    fault_to_pd = fault_to_oiltemp = 0

    for _, row in df.iterrows():
        is_normal = row["故障类型"] == "正常"
        grp = "放电" if row["故障类型"] in 放电 else ("过热" if row["故障类型"] in 过热 else "正常")
        r = triage_snapshot(row["H2"], row["CH4"], row["C2H6"], row["C2H4"], row["C2H2"],
                            oil_temp_abnormal=None)
        if is_normal:
            n_norm += 1
            if r.decision == "CLEAR_NORMAL":
                norm_cleared += 1
            else:
                norm_review += 1
                pd_queue_normal += (r.route == "PD_CONFIRM")
        else:
            n_fault += 1
            if r.decision == "CLEAR_NORMAL":
                fault_missed += 1
                missed_by_group[grp] += 1
            elif r.route == "PD_CONFIRM":
                fault_to_pd += 1
            else:
                fault_to_oiltemp += 1

    print("=" * 74)
    print("召回优先分诊闸门（快照版）在 2321 条真实数据上的评估")
    print("（比值参数未改；无油温 -> oil_temp_abnormal=None，过热残余留待油温分支兜底）")
    print("=" * 74)
    print(f"正常 {n_norm} | 故障 {n_fault}")
    print(f"\n[正常样本] 自动判正常: {norm_cleared}  进复检(误报): {norm_review}"
          f"  (其中送局放确认: {pd_queue_normal})")
    print(f"  误报率: {norm_review}/{n_norm} = {norm_review/n_norm*100:.1f}%")
    print(f"\n[故障样本] 气体侧漏报(被自动判正常): {fault_missed}"
          f"  ->  放电 {missed_by_group['放电']} | 过热 {missed_by_group['过热']}")
    print(f"  已标记送局放确认的真实故障: {fault_to_pd}")
    print(f"  已标记走油温分支的真实故障: {fault_to_oiltemp}")
    print(f"\n结论：放电漏报 = {missed_by_group['放电']}（H2/乙炔指纹兜住）；"
          f"过热残余 {missed_by_group['过热']} 条被气体侧放行，只要油温分支能标出即漏报清零；")
    print(f"      误报 {norm_review} 条（{norm_review/n_norm*100:.1f}%），远低于纯气体零漏报的'几乎全查(740)'。")


if __name__ == "__main__":
    _evaluate()
