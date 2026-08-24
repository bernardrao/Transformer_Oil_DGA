"""
IEC 60599 三比值法（IEC Basic Gas Ratio Method）故障判据配置。

本文件里的判据表**替换成了有出处的真实数值**，来源：
    Lin, M.-J. (2014) "A New Approach with Three Dimension Figure and
    ANSI/IEEE C57.104 Standard Rule Diagnoses Transformer's Insulating Oil."
    Engineering, 6, 841-848. (CC BY，SciRP期刊公开全文)
    论文Table 2 "The diagnosis of IEC basic code"，该表明确引用IEC 60599
    (IEC 1999, Guide to the Interpretation of Dissolved and Free Gasses
    Analysis, IEC Standard 60599) 及 Mollman & Pahlavanpour (1999, CIGRE
    Electra 186) 作为出处。

已知的一处修正：原论文Table 2文字版里"T3 热故障>700°C"的C2H4/C2H6档位
显示为"<4"，这与"T2 热故障300~700°C"的"1~4"档位重叠、且与该表随故障严重
程度递增的整体结构不一致，怀疑是原文OCR/排版错误。本文件按照该判据表在
其他文献中更常见的写法，将T3的C2H4/C2H6档位修正为">4"（与T2的上界衔接），
如果你手头有IEC 60599标准正文，建议对照原文核实这一处。

判据表本身包含"NS"（Not Significant，不显著/不参与判断）这种通配符条件
（比如PD和T1对C2H2/C2H4不做限制），因此没有沿用简单的3x3x3网格查表，
而是直接按每个故障类型的判据范围做条件判断（更贴近标准原文的表达方式）。
"""

from typing import Optional

from shared import params as _params


def _in_range(value: float, low: Optional[float], high: Optional[float]) -> bool:
    """区间判断，low/high为None表示该侧不设限（对应标准里的NS/不显著）。"""
    if low is not None and value < low:
        return False
    if high is not None and value > high:
        return False
    return True


# ---------------------------------------------------------------------------
# IEC三比值判据表（严格对应论文Table 2，C2H4/C2H6的T3档位如上说明已修正）。
# 每条规则: (故障编码, C2H2/C2H4区间, CH4/H2区间, C2H4/C2H6区间)
# 区间用 (low, high) 表示，None 表示该侧不设限（NS，不参与判断）。
# ---------------------------------------------------------------------------
# ★数值已移到 config/dga_params.json★ 改参数不用动代码。
# 结构与原来完全一致：(故障编码, C2H2/C2H4, CH4/H2, C2H4/C2H6)，匹配逻辑一行未改。
FAULT_RULES = _params.fault_rules()

# ---------------------------------------------------------------------------
# 故障编码 -> D-S证据理论基本概率分配（BPA）。
# 数值仍是demo性质（标准本身只给判据范围，不直接给BPA信任度数值），
# 建议结合公司历史故障案例数据统计校准。
# None：三个比值都没有命中任何一条判据规则时的兜底情况——文献里这种"未分类"
# 情形在实践中并不罕见（纯比值法本身存在一定比例的无法分类案例，这也是本
# 项目要做多源融合而不是只用比值法的原因之一）。此时不是"确认正常"，
# 而是"比值法本身没有给出倾向性结论"，用较高但不满的正常倾向 + 较大不确定性表示。
# ---------------------------------------------------------------------------
FAULT_CODE_TO_BPA = _params.fault_code_to_bpa()


def get_fault_code(c2h2_c2h4: float, ch4_h2: float, c2h4_c2h6: float) -> Optional[str]:
    """
    三比值 -> 故障编码，按 FAULT_RULES 顺序逐条匹配，返回第一个匹配的故障编码。

    返回
    ----
    str 或 None
        命中的故障编码（如"T2"），若三个比值不满足任何一条判据规则，返回None
        （表示纯比值法本身未能给出倾向性结论，不代表"确认正常"）。
    """
    for fault_code, r_a, r_b, r_c in FAULT_RULES:
        if (_in_range(c2h2_c2h4, *r_a)
                and _in_range(ch4_h2, *r_b)
                and _in_range(c2h4_c2h6, *r_c)):
            return fault_code
    return None


def ratios_to_bpa(c2h2_c2h4: float, ch4_h2: float, c2h4_c2h6: float) -> dict:
    """三比值 -> 直接输出D-S证据理论可用的BPA字典（供 ds_evidence.py 调用）。"""
    fault_code = get_fault_code(c2h2_c2h4, ch4_h2, c2h4_c2h6)
    return dict(FAULT_CODE_TO_BPA[fault_code])  # 返回副本，避免调用方误改全局表
