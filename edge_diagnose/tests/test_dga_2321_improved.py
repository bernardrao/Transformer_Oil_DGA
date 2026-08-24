"""
改进实验：针对 test_dga_2321.py 暴露的两个问题，验证两项改进的效果。

问题1（结构性）：'正常'类740条里626条被误判为T1。
    原因：纯三比值法没有"正常"的概念——正常运行的变压器气体浓度很低，
    但比值仍然会落在某个判据区间里（低浓度下 CH4/H2>1 且 C2H4/C2H6<1
    很常见，恰好是T1的判据）。标准流程（IEC 60599 / IEEE C57.104）本来
    就要求先做浓度筛查（气体绝对浓度是否超过典型值/注意值），只有超标
    才继续做比值法故障分型。
改进1：加一步浓度预筛查——五种气体全部低于"正常带"阈值时直接判N，
    不再进入比值法。阈值来源：Lin(2014)论文Table 3（引用自
    Mollman & Pahlavanpour 1999, CIGRE Electra 186 的新判据指南）：
    H2<100, CH4<120, C2H6<65, C2H4<50 ppm 为 Normal 带；C2H2 取 <1。

问题2（规则歧义）：140条样本同时命中D1和D2判据（D1的开区间与D2的
    有界区间天然重叠），当前实现按声明顺序取D1，混淆矩阵显示真实D2
    的309条里有132条被判成D1。
改进2：同时命中D1和D2时优先取D2（理由：D2的三个判据区间都更窄/更
    具体，按"更具体的规则优先"原则；也与该重叠区间物理上对应更高能量
    放电的解释一致）。

本脚本在同一份2321条数据上，分别输出 基线 / 仅改进1 / 仅改进2 / 
改进1+2 四种配置的结果，用同一套判定口径对比。
"""

import sys
from collections import Counter, defaultdict

import pandas as pd

import os as _os, sys as _sys
# 仓库根 = 本文件上两级(<repo>/<模块>/tests/x.py)。★用绝对路径★
# 原先是 sys.path.insert(0, "..")，依赖当前工作目录 —— 换个目录跑就 ImportError。
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.dirname(_os.path.abspath(__file__)))))

from shared.iec60599_table import FAULT_RULES, _in_range

DATA_PATH = "data/dga_2321.xlsx"

LABEL_TO_CODE = {
    "正常": "N", "局部放电": "PD", "低能放电": "D1", "高能放电": "D2",
    "低温过热": "T1", "中温过热": "T2", "高温过热": "T3",
}
CODE_TO_GROUP = {
    "PD": "放电", "D1": "放电", "D2": "放电",
    "T1": "过热", "T2": "过热", "T3": "过热", "N": "正常",
}

# 改进1的浓度"正常带"阈值 (ppm)，来源见文件头注释
NORMAL_BAND = {"H2": 100, "CH4": 120, "C2H6": 65, "C2H4": 50, "C2H2": 1}

EPS = 1e-9


def compute_ratios(h2, ch4, c2h6, c2h4, c2h2):
    r1 = c2h2 / max(c2h4, EPS)
    r2 = ch4 / max(h2, EPS)
    r3 = c2h4 / max(c2h6, EPS)
    return r1, r2, r3


def matching_rules(r1, r2, r3):
    return [fc for fc, ra, rb, rc in FAULT_RULES
            if _in_range(r1, *ra) and _in_range(r2, *rb) and _in_range(r3, *rc)]


def predict(row, use_screening: bool, prefer_d2: bool):
    h2, ch4, c2h6, c2h4, c2h2 = row["H2"], row["CH4"], row["C2H6"], row["C2H4"], row["C2H2"]

    if use_screening:
        if (h2 < NORMAL_BAND["H2"] and ch4 < NORMAL_BAND["CH4"]
                and c2h6 < NORMAL_BAND["C2H6"] and c2h4 < NORMAL_BAND["C2H4"]
                and c2h2 < NORMAL_BAND["C2H2"]):
            return "N"

    hits = matching_rules(*compute_ratios(h2, ch4, c2h6, c2h4, c2h2))
    if not hits:
        return None
    if prefer_d2 and "D1" in hits and "D2" in hits:
        return "D2"
    return hits[0]


def evaluate(df, use_screening, prefer_d2, label):
    n_pass = n_fail = n_uncls = n_group = 0
    per_class = defaultdict(lambda: Counter())
    for _, row in df.iterrows():
        true_code = LABEL_TO_CODE[row["故障类型"]]
        pred = predict(row, use_screening, prefer_d2)
        per_class[true_code][pred if pred else "UNCLS"] += 1
        if pred is None:
            n_uncls += 1
        elif pred == true_code:
            n_pass += 1
        else:
            n_fail += 1
        if pred is not None and CODE_TO_GROUP.get(pred) == CODE_TO_GROUP.get(true_code):
            n_group += 1

    n_total = len(df)
    n_cls = n_pass + n_fail
    print(f"\n[{label}]")
    print(f"  细分类命中: {n_pass}  错误: {n_fail}  未分类: {n_uncls}")
    print(f"  细分类准确率(全样本): {n_pass/n_total*100:.1f}%"
          f"   (仅已分类): {n_pass/max(n_cls,1)*100:.1f}%"
          f"   大类命中率: {n_group/n_total*100:.1f}%"
          f"   未分类率: {n_uncls/n_total*100:.1f}%")
    # 关键类别单独看
    for code in ["N", "D2", "T3"]:
        c = per_class[code]
        total = sum(c.values())
        print(f"  {code}类({total}条): 命中{c[code]} "
              f"主要误判 {dict(c.most_common(3))}")
    return n_pass / n_total * 100


def main():
    print("=" * 78)
    print("改进实验：浓度预筛查(改进1) + D1/D2歧义消解(改进2)")
    print("同一份2321条真实数据，四种配置对比")
    print("=" * 78)

    df = pd.read_excel(DATA_PATH)

    acc_base = evaluate(df, False, False, "基线（与test_dga_2321一致）")
    acc_s = evaluate(df, True, False, "仅改进1：浓度预筛查")
    acc_d = evaluate(df, False, True, "仅改进2：D1/D2歧义时优先D2")
    acc_sd = evaluate(df, True, True, "改进1+2")

    print("\n" + "=" * 78)
    print("结论对比（细分类准确率，全样本口径）")
    print("=" * 78)
    print(f"  基线:        {acc_base:.1f}%")
    print(f"  +浓度预筛查:  {acc_s:.1f}%  ({acc_s-acc_base:+.1f}pp)")
    print(f"  +D2优先:     {acc_d:.1f}%  ({acc_d-acc_base:+.1f}pp)")
    print(f"  两项都加:     {acc_sd:.1f}%  ({acc_sd-acc_base:+.1f}pp)")


if __name__ == "__main__":
    main()
