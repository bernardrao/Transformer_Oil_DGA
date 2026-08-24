"""
真实DGA故障案例数据集。

来源：Lin, M.-J. (2014) "A New Approach with Three Dimension Figure and
ANSI/IEEE C57.104 Standard Rule Diagnoses Transformer's Insulating Oil."
Engineering, 6, 841-848.（CC BY，SciRP期刊公开全文）
    - Table 4：台湾电力公司 Ba Dou D/S #4号变压器，2012年维修前后实测数据
      （维修确认为"松动螺丝"导致的故障，Qi et al. 2012, Ba Dou D/S #4DTr
      Overhaul Report, Taiwan Power Company Institute）
    - Table 10 + Table 11：台湾电力公司7个真实变电站案例，气体浓度为实测值，
      故障诊断结论（N=正常/Ac=电弧放电/Pd=局部放电）为维修后确认结果

单位统一为 ppm。confirmed_label 用本项目内部的中文故障标签体系表示，
alias_set 记录该案例在原文里对应的英文简写(N/Ac/Pd)，便于比对。
"""

REAL_DGA_CASES = [
    {
        "name": "BaDou_D4_维修前",
        "source": "Table 4 (Lin 2014)，2012.03.22实测，维修确认为松动螺丝导致的故障",
        "h2": 100, "ch4": 149, "c2h6": 41, "c2h4": 401, "c2h2": 5.3,
        "confirmed_label_raw": "松动螺丝(过热+放电复合故障)",
        "confirmed_fault_set": {"过热", "电弧放电", "局部放电"},  # 复合故障，判为命中任一均可接受
    },
    {
        "name": "BaDou_D4_维修后",
        "source": "Table 4 (Lin 2014)，2012.05.21维修后复测",
        "h2": 7, "ch4": 6, "c2h6": 44, "c2h4": 18, "c2h2": 0,
        "confirmed_label_raw": "N (正常，维修后)",
        "confirmed_fault_set": {"正常"},
    },
    {
        "name": "C1_2007.05.10",
        "source": "Table 10/11 (Lin 2014)",
        "h2": 44, "ch4": 41, "c2h6": 88, "c2h4": 7, "c2h2": 10.1, "co": 57,
        "confirmed_label_raw": "N",
        "confirmed_fault_set": {"正常"},
    },
    {
        "name": "C2_2010.09.05",
        "source": "Table 10/11 (Lin 2014)",
        "h2": 140, "ch4": 54, "c2h6": 79, "c2h4": 21, "c2h2": 53.8, "co": 35,
        "confirmed_label_raw": "Ac",
        "confirmed_fault_set": {"电弧放电"},
    },
    {
        "name": "C3_2011.08.03",
        "source": "Table 10/11 (Lin 2014)",
        "h2": 181, "ch4": 74, "c2h6": 84, "c2h4": 58, "c2h2": 51.4, "co": 171,
        "confirmed_label_raw": "Ac",
        "confirmed_fault_set": {"电弧放电"},
    },
    {
        "name": "C4_2011.12.26",
        "source": "Table 10/11 (Lin 2014)",
        "h2": 935, "ch4": 271, "c2h6": 116, "c2h4": 330, "c2h2": 420, "co": 128,
        "confirmed_label_raw": "Pd",
        "confirmed_fault_set": {"局部放电"},
    },
    {
        "name": "C5_2012.05.10",
        "source": "Table 10/11 (Lin 2014)",
        "h2": 239, "ch4": 346, "c2h6": 78, "c2h4": 787, "c2h2": 24, "co": 312,
        "confirmed_label_raw": "Ac",
        "confirmed_fault_set": {"电弧放电"},
    },
    {
        "name": "C6_2012.07.08",
        "source": "Table 10/11 (Lin 2014)",
        "h2": 48, "ch4": 694, "c2h6": 356, "c2h4": 1077, "c2h2": 0.4, "co": 36,
        "confirmed_label_raw": "Pd",
        "confirmed_fault_set": {"局部放电"},
    },
    {
        "name": "C7_2013.09.23",
        "source": "Table 10/11 (Lin 2014)",
        "h2": 133, "ch4": 211, "c2h6": 66, "c2h4": 384, "c2h2": 1.9, "co": 411,
        "confirmed_label_raw": "Pd",
        "confirmed_fault_set": {"局部放电"},
    },
]


def compute_ratios(case: dict) -> tuple:
    """从案例的气体浓度，计算IEC三比值法所需的三个比值。"""
    c2h2_c2h4 = case["c2h2"] / case["c2h4"] if case["c2h4"] else float("inf")
    ch4_h2 = case["ch4"] / case["h2"] if case["h2"] else float("inf")
    c2h4_c2h6 = case["c2h4"] / case["c2h6"] if case["c2h6"] else float("inf")
    return c2h2_c2h4, ch4_h2, c2h4_c2h6
