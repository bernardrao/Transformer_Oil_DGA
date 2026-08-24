"""
D-S证据理论（Dempster-Shafer）多源证据合成。

对应任务2.2 算法1。三路证据来源：
    1. 油中气体三比值（调用 config.iec60599_table，编码表由用户自行补全）
    2. 接地电流突变特征（规则/阈值，THRESHOLDS 里的数值同样需要按现场数据标定）
    3. 油温趋势特征（同上）

用法示例见文件末尾 __main__ 部分。
"""

from itertools import product
from typing import Dict, Tuple

from shared.iec60599_table import ratios_to_bpa

# ---------------------------------------------------------------------------
# 可调参数：接地电流 / 油温这两路规则的阈值。
# 建议后续替换成基于历史数据统计出来的数值，而不是直接用占位值上线。
# ---------------------------------------------------------------------------
CURRENT_JUMP_THRESHOLD = {
    "low": 1.5,   # demo演示值：电流突变幅度的"轻微异常"阈值（单位按现场定义，如标幺值/倍数）
    "high": 3.0,  # demo演示值："严重异常"阈值，请结合现场历史数据重新标定
}

TEMP_TREND_THRESHOLD = {
    "low": 0.2,   # demo演示值：油温趋势斜率"轻微异常"阈值（单位：°C/小时，示例）
    "high": 0.5,  # demo演示值："严重异常"阈值，请结合现场历史数据重新标定
}

# 合成时的证据冲突阈值：冲突系数超过此值，不强行合成，转人工复核
CONFLICT_THRESHOLD = 0.85


def gas_ratio_bpa(c2h2_c2h4: float, ch4_h2: float, c2h4_c2h6: float) -> Dict[str, float]:
    """油中气体三比值 -> BPA。直接复用 IEC 60599 参数化查找表。"""
    return ratios_to_bpa(c2h2_c2h4, ch4_h2, c2h4_c2h6)


def current_jump_bpa(jump_magnitude: float) -> Dict[str, float]:
    """
    接地电流突变幅度 -> BPA。

    这是一个占位的简单三档规则，实际现场建议改成任务2.1里已经做好的
    突变检测算法（CUSUM/Z-score等）输出的置信度，而不是重新写一套阈值。
    """
    th = CURRENT_JUMP_THRESHOLD
    if th["low"] is None or th["high"] is None:
        raise ValueError("CURRENT_JUMP_THRESHOLD 尚未填写，请先标定阈值。")

    if jump_magnitude < th["low"]:
        return {"正常": 0.8, "Θ": 0.2}
    elif jump_magnitude <= th["high"]:
        return {"过热": 0.3, "电弧放电": 0.4, "Θ": 0.3}
    else:
        return {"电弧放电": 0.7, "过热": 0.1, "Θ": 0.2}


def temp_trend_bpa(trend_slope: float) -> Dict[str, float]:
    """油温趋势斜率 -> BPA，同样是占位规则，建议接入任务2.1的趋势特征输出。"""
    th = TEMP_TREND_THRESHOLD
    if th["low"] is None or th["high"] is None:
        raise ValueError("TEMP_TREND_THRESHOLD 尚未填写，请先标定阈值。")

    if trend_slope < th["low"]:
        return {"正常": 0.85, "Θ": 0.15}
    elif trend_slope <= th["high"]:
        return {"过热": 0.5, "Θ": 0.5}
    else:
        return {"过热": 0.8, "Θ": 0.2}


def dempster_combine(
    bpa1: Dict[str, float], bpa2: Dict[str, float]
) -> Tuple[Dict[str, float], float]:
    """
    Dempster合成规则，合成两个BPA。

    "Θ"代表全集（不确定），可以与任意假设相交；
    非"Θ"的两个不同假设视为互斥（交集为空），计入冲突量 K。

    返回
    ----
    (合成后的BPA, 冲突系数K)
    """
    result: Dict[str, float] = {}
    conflict = 0.0

    for b, c in product(bpa1, bpa2):
        if b == c or b == "Θ" or c == "Θ":
            inter = b if b != "Θ" else c
            result[inter] = result.get(inter, 0.0) + bpa1[b] * bpa2[c]
        else:
            conflict += bpa1[b] * bpa2[c]

    if conflict >= CONFLICT_THRESHOLD:
        raise ValueError(
            f"证据高度冲突（冲突系数={conflict:.3f} >= {CONFLICT_THRESHOLD}），"
            "建议不直接合成，转入人工复核，或降级为单一最高置信度证据源。"
        )

    norm = 1.0 - conflict
    fused = {k: v / norm for k, v in result.items()}
    return fused, conflict


def fuse_all_evidence(
    gas_ratios: Tuple[float, float, float],
    current_jump: float,
    temp_slope: float,
) -> Tuple[Dict[str, float], float]:
    """把三路证据依次合成，返回最终BPA和累计冲突系数（取最大值作为整体冲突水平）。"""
    bpa_gas = gas_ratio_bpa(*gas_ratios)
    bpa_current = current_jump_bpa(current_jump)
    bpa_temp = temp_trend_bpa(temp_slope)

    fused, k1 = dempster_combine(bpa_gas, bpa_current)
    fused, k2 = dempster_combine(fused, bpa_temp)

    return fused, max(k1, k2)


if __name__ == "__main__":
    # 用法示例（阈值/查找表填好之后才能跑通）
    fused_bpa, conflict = fuse_all_evidence(
        gas_ratios=(0.05, 2.5, 0.8),
        current_jump=2.0,
        temp_slope=0.6,
    )
    print("合成后信任度分布:", fused_bpa)
    print("冲突系数:", conflict)
