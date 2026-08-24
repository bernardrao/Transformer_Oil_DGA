"""
大规模真实DGA数据验证 —— IEC三比值判据表 / D-S证据理论气体分支。

数据来源：GitHub仓库 alan-456/transformer-fault-dataset（公开可下载），
汇总自多篇中国高校硕士论文（大连理工、上海交大、东南大学、湖南大学等
DGA故障诊断研究）及 Enwen Li 的 IEEE DataPort 数据集
(doi:10.21227/h8g0-8z59)。本脚本使用其中 data.xlsx（2321条，含"正常"类，
本项目内保存为 data/dga_2321.xlsx）。

字段：H2, CH4, C2H6, C2H4, C2H2（ppm），故障类型（中文标签，7类）。

标签映射（数据集中文标签 -> IEC故障编码）：
    正常     -> N
    局部放电  -> PD
    低能放电  -> D1
    高能放电  -> D2
    低温过热  -> T1   (<300°C)
    中温过热  -> T2   (300~700°C)
    高温过热  -> T3   (>700°C)

评估内容：
    1. 整体准确率 / 未分类率（三比值未命中任何判据规则的比例）
    2. 分故障类型的准确率（按真实标签分组）
    3. 混淆矩阵（真实标签 x 预测标签，含"未分类"列）
    4. 多规则同时命中（判据歧义）出现的频率统计——量化上一轮测试
       发现的D1/D2规则重叠问题在大样本上的实际影响
    5. 比值分母为0的处理情况统计（真实数据里存在气体浓度为0的样本）

判断逻辑：
    预测编码 == 真实标签映射编码 记 PASS；
    未命中任何规则 记 UNCLASSIFIED；
    其余 记 FAIL。
    另外单独统计"放电/过热大类命中"（比如真实D1预测D2，细分类错了
    但大类对了）作为宽松口径参考。
"""

import sys
from collections import Counter, defaultdict

import pandas as pd

import os as _os, sys as _sys
# 仓库根 = 本文件上两级(<repo>/<模块>/tests/x.py)。★用绝对路径★
# 原先是 sys.path.insert(0, "..")，依赖当前工作目录 —— 换个目录跑就 ImportError。
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.dirname(_os.path.abspath(__file__)))))

from shared.iec60599_table import FAULT_RULES, _in_range, get_fault_code

DATA_PATH = "data/dga_2321.xlsx"

LABEL_TO_CODE = {
    "正常": "N",
    "局部放电": "PD",
    "低能放电": "D1",
    "高能放电": "D2",
    "低温过热": "T1",
    "中温过热": "T2",
    "高温过热": "T3",
}

# 大类映射：细分类错误但大类正确的宽松口径
CODE_TO_GROUP = {
    "PD": "放电", "D1": "放电", "D2": "放电",
    "T1": "过热", "T2": "过热", "T3": "过热",
    "N": "正常",
}

EPS = 1e-9  # 分母为0时的保护


def compute_ratios(h2, ch4, c2h6, c2h4, c2h2):
    """计算三比值。分母为0时用极小值保护，比值会变得极大（进入'高档'区间），
    这是一种处理策略选择，统计中会单独记录受影响的样本数。"""
    denom_zero = (c2h4 <= 0) or (h2 <= 0) or (c2h6 <= 0)
    r1 = c2h2 / max(c2h4, EPS)
    r2 = ch4 / max(h2, EPS)
    r3 = c2h4 / max(c2h6, EPS)
    return (r1, r2, r3), denom_zero


def all_matching_rules(r1, r2, r3):
    """返回所有命中的判据规则编码列表（用于统计多规则歧义频率）。"""
    hits = []
    for fault_code, ra, rb, rc in FAULT_RULES:
        if _in_range(r1, *ra) and _in_range(r2, *rb) and _in_range(r3, *rc):
            hits.append(fault_code)
    return hits


def main():
    print("=" * 78)
    print("大规模真实DGA数据验证 —— IEC三比值判据 (2321条真实标注样本)")
    print("数据来源: alan-456/transformer-fault-dataset (GitHub, 公开)")
    print("=" * 78)

    df = pd.read_excel(DATA_PATH)
    print(f"[数据加载] 共 {len(df)} 条，标签分布:")
    print(df["故障类型"].value_counts().to_string())

    n_pass = n_fail = n_unclassified = 0
    n_group_pass = 0          # 大类命中（宽松口径）
    n_denom_zero = 0          # 分母为0受保护的样本数
    n_multi_match = 0         # 多规则同时命中的样本数
    multi_match_combos = Counter()
    confusion = defaultdict(Counter)   # confusion[真实编码][预测编码或'UNCLS']
    per_class = defaultdict(lambda: {"total": 0, "pass": 0, "fail": 0, "uncls": 0})

    for _, row in df.iterrows():
        true_code = LABEL_TO_CODE[row["故障类型"]]
        (r1, r2, r3), denom_zero = compute_ratios(
            row["H2"], row["CH4"], row["C2H6"], row["C2H4"], row["C2H2"]
        )
        if denom_zero:
            n_denom_zero += 1

        hits = all_matching_rules(r1, r2, r3)
        if len(hits) > 1:
            n_multi_match += 1
            multi_match_combos["+".join(hits)] += 1

        pred_code = get_fault_code(r1, r2, r3)  # 按规则声明顺序取第一个

        per_class[true_code]["total"] += 1
        if pred_code is None:
            n_unclassified += 1
            per_class[true_code]["uncls"] += 1
            confusion[true_code]["UNCLS"] += 1
        elif pred_code == true_code:
            n_pass += 1
            per_class[true_code]["pass"] += 1
            confusion[true_code][pred_code] += 1
        else:
            n_fail += 1
            per_class[true_code]["fail"] += 1
            confusion[true_code][pred_code] += 1

        # 宽松口径：大类命中（'正常'类没有对应判据规则，未分类不计入大类命中）
        if pred_code is not None and CODE_TO_GROUP.get(pred_code) == CODE_TO_GROUP.get(true_code):
            n_group_pass += 1

    n_total = len(df)
    n_classified = n_pass + n_fail

    print("\n" + "=" * 78)
    print("一、总体结果")
    print("=" * 78)
    print(f"样本总数: {n_total}")
    print(f"细分类命中 (PASS): {n_pass}  |  细分类错误 (FAIL): {n_fail}"
          f"  |  未分类 (UNCLASSIFIED): {n_unclassified}")
    print(f"未分类率: {n_unclassified/n_total*100:.1f}%")
    print(f"细分类准确率（仅统计已分类样本）: {n_pass}/{n_classified}"
          f" = {n_pass/n_classified*100:.1f}%")
    print(f"细分类准确率（全样本口径）: {n_pass}/{n_total} = {n_pass/n_total*100:.1f}%")
    print(f"大类命中率（放电/过热/正常，宽松口径，全样本）: "
          f"{n_group_pass}/{n_total} = {n_group_pass/n_total*100:.1f}%")
    print(f"三比值分母为0（用极小值保护）的样本数: {n_denom_zero}"
          f" ({n_denom_zero/n_total*100:.1f}%)")

    print("\n" + "=" * 78)
    print("二、多规则同时命中（判据歧义）统计")
    print("=" * 78)
    print(f"同时命中≥2条判据规则的样本数: {n_multi_match}"
          f" ({n_multi_match/n_total*100:.1f}%)")
    for combo, cnt in multi_match_combos.most_common():
        print(f"    {combo}: {cnt} 条")

    print("\n" + "=" * 78)
    print("三、分故障类型准确率（按真实标签）")
    print("=" * 78)
    print(f"{'真实类型':<8}{'样本数':>8}{'命中':>8}{'错误':>8}{'未分类':>8}{'类内准确率':>12}")
    for code in ["N", "PD", "D1", "D2", "T1", "T2", "T3"]:
        s = per_class[code]
        acc = s["pass"] / s["total"] * 100 if s["total"] else 0
        print(f"{code:<10}{s['total']:>8}{s['pass']:>8}{s['fail']:>8}"
              f"{s['uncls']:>8}{acc:>11.1f}%")

    print("\n" + "=" * 78)
    print("四、混淆矩阵（行=真实，列=预测，UNCLS=未分类）")
    print("=" * 78)
    cols = ["PD", "D1", "D2", "T1", "T2", "T3", "UNCLS"]
    header = f"{'真实\\预测':<10}" + "".join(f"{c:>8}" for c in cols)
    print(header)
    for code in ["N", "PD", "D1", "D2", "T1", "T2", "T3"]:
        line = f"{code:<12}" + "".join(f"{confusion[code][c]:>8}" for c in cols)
        print(line)

    print("\n说明：'正常(N)'类没有对应的三比值判据规则（比值法本身不判'正常'，")
    print("正常与否需要先看气体绝对浓度是否超标——即IEEE C57.104的90/95分位")
    print("浓度限值这一步），因此N类样本被判据命中任何故障类型都会计为FAIL、")
    print("未命中计为UNCLASSIFIED，这是纯比值法用于全状态诊断时的结构性局限。")


if __name__ == "__main__":
    main()
