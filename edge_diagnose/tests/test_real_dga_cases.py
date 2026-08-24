"""
用真实DGA案例（Lin 2014论文，Table 4/10/11，台湾电力公司真实变电站数据+维修
确认结论）验证D-S证据理论气体分支的判断准确率。

这次测试和上一轮（tests/test_pipeline.py）的核心区别：
    - 上一轮：气体三比值demo数据是反推构造的，用于验证"链路逻辑通不通"
    - 这一轮：气体数据和故障标签都是真实的，用于验证"判据表本身准不准"

判断逻辑：
    对每个真实案例，计算三比值 -> 调用IEC三比值判据表(get_fault_code)
    得到预测故障编码 -> 用ds_evidence.py的gas_ratio_bpa()转成BPA ->
    取argmax作为最终预测故障类型 -> 与confirmed_fault_set比对。
    比对命中记PASS，比值法未给出倾向性结论(fault_code=None)记UNCLASSIFIED，
    命中了但和confirmed标签对不上记FAIL。
"""

import sys
import os as _os, sys as _sys
# 仓库根 = 本文件上两级(<repo>/<模块>/tests/x.py)。★用绝对路径★
# 原先是 sys.path.insert(0, "..")，依赖当前工作目录 —— 换个目录跑就 ImportError。
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.dirname(_os.path.abspath(__file__)))))

from shared.iec60599_table import get_fault_code
from shared.ds_evidence import gas_ratio_bpa
from data.real_dga_cases import REAL_DGA_CASES, compute_ratios


def main():
    print("=" * 78)
    print("真实DGA案例 —— IEC三比值法 / D-S证据理论 判断准确率测试")
    print("数据来源：Lin, M.-J. (2014), Engineering, 6, 841-848 (CC BY)")
    print("=" * 78)

    n_total = len(REAL_DGA_CASES)
    n_pass = 0
    n_fail = 0
    n_unclassified = 0

    for case in REAL_DGA_CASES:
        ratios = compute_ratios(case)
        c2h2_c2h4, ch4_h2, c2h4_c2h6 = ratios

        fault_code = get_fault_code(*ratios)
        bpa = gas_ratio_bpa(*ratios)
        top_fault = max({k: v for k, v in bpa.items() if k != "Θ"}.items(),
                         key=lambda kv: kv[1], default=(None, 0))[0]

        confirmed = case["confirmed_fault_set"]
        if fault_code is None:
            verdict = "UNCLASSIFIED"
            n_unclassified += 1
        elif top_fault in confirmed:
            verdict = "PASS"
            n_pass += 1
        else:
            verdict = "FAIL"
            n_fail += 1

        print(f"\n用例: {case['name']}  ({case['source']})")
        print(f"  实测气体(ppm): H2={case['h2']}, CH4={case['ch4']}, "
              f"C2H6={case['c2h6']}, C2H4={case['c2h4']}, C2H2={case['c2h2']}")
        print(f"  三比值: C2H2/C2H4={c2h2_c2h4:.3f}, CH4/H2={ch4_h2:.3f}, "
              f"C2H4/C2H6={c2h4_c2h6:.3f}")
        print(f"  IEC判据命中: {fault_code}    BPA argmax: {top_fault}")
        print(f"  维修确认诊断: {case['confirmed_label_raw']} "
              f"(对应本项目标签: {confirmed})")
        print(f"  判定: {verdict}")

    print("\n" + "=" * 78)
    print("测试结果汇总")
    print("=" * 78)
    print(f"用例总数: {n_total}")
    print(f"PASS（判据命中且与真实诊断一致）: {n_pass}")
    print(f"FAIL（判据命中但与真实诊断不一致）: {n_fail}")
    print(f"UNCLASSIFIED（三比值未命中任何判据规则）: {n_unclassified}")
    print(f"准确率（仅统计判据有给出结论的用例）: "
          f"{n_pass}/{n_pass + n_fail} = "
          f"{(n_pass / (n_pass + n_fail) * 100) if (n_pass + n_fail) else float('nan'):.1f}%")
    print(f"整体命中率（含未分类计入分母）: {n_pass}/{n_total} = {n_pass/n_total*100:.1f}%")


if __name__ == "__main__":
    main()
