"""
任务2.2 多源信息融合诊断模型 —— 端到端联调测试脚本。

数据来源说明（如实说明，不夸大）：
  1. 时序特征（Transformer分支输入）：使用清华大学等机构开源的 ETDataset
     （电力变压器数据集，ETTh1.csv，真实公开数据，已从
     https://github.com/zhouhaoyi/ETDataset 下载）。该数据集包含真实的
     变压器负荷（HUFL/HULL/MUFL/MULL/LUFL/LULL）和油温（OT）时序数据，
     但**不包含DGA气体数据，也没有故障标签**，因此本测试只把它当作
     "运行工况+油温"这部分真实时序特征的输入来源，用于验证Transformer分支
     能否正确处理真实时序数据、跑通网络结构；不能也没有据此断言诊断准确率。
  2. 三比值气体数据、接地电流突变、油温趋势、图节点特征：
     经检索，IEC 60599标准本身并不附带可下载的机器可读历史故障案例数据集
     （标准正文只有示例性数值表格），因此这部分采用**人工构造的demo数据**，
     数值经过反推，使其精确落在 config/iec60599_table.py 里
     demo填写的三维查找表对应格子内，用于验证"证据生成→合成→推理→融合"
     整条链路的逻辑正确性，而不是用于验证模型的诊断准确率。

本脚本的"判断"逻辑（对应用户要求的"判断流程的代码"）：
  - 结构性检查：每个测试用例跑完后，输出的信任度分布必须是合法概率分布
    （去除_conflict键后求和≈1，且每一项在[0,1]区间内），否则判定 FAIL。
  - 知识驱动分支（D-S证据理论，只用气体数据这一路，逻辑上是确定性的查表）
    的argmax故障类型，应与构造该用例时预期的故障编码一致，否则判定 FAIL。
  - 二级融合（知识驱动+数据驱动）的结果，由于Transformer/GNN当前是随机初始化
    权重（未训练），不对其分类准确性做判断，只检查流程能正常跑通、
    冲突系数在合理范围内，测试记录里会如实注明这一点。
  - 若某个用例在合成阶段触发"高冲突预警"（ds_evidence.py设计的
    CONFLICT_THRESHOLD机制），按设计捕获该异常，记为 FLAGGED（预期行为，
    不是代码缺陷），并在测试记录里说明触发原因。
"""

import sys
import traceback
from dataclasses import replace

import numpy as np
import pandas as pd
import torch

import os as _os, sys as _sys
# 仓库根 = 本文件上两级(<repo>/<模块>/tests/x.py)。★用绝对路径★
# 原先是 sys.path.insert(0, "..")，依赖当前工作目录 —— 换个目录跑就 ImportError。
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.dirname(_os.path.abspath(__file__)))))

from shared.iec60599_table import ratios_to_bpa
from shared.ds_evidence import (
    gas_ratio_bpa, current_jump_bpa, temp_trend_bpa,
    dempster_combine, fuse_all_evidence, CONFLICT_THRESHOLD,
)
from center_diagnose.models.bayesian_network import build_network, infer_fault_distribution
from center_diagnose.models.transformer_model import TimeSeriesTransformer, MODEL_CONFIG, make_windows
from center_diagnose.models.gnn_model import TransformerFaultGNN, GNN_CONFIG, NODE_NAMES, build_graph
from center_diagnose.models.fusion import FusionPipeline
from torch_geometric.data import Batch


ETT_CSV_PATH = "data/ETTh1.csv"
FEATURE_COLUMNS = ["HUFL", "HULL", "MUFL", "MULL", "LUFL", "LULL", "OT"]


# ---------------------------------------------------------------------------
# 测试用例定义：每个用例对应 config/iec60599_table.py 里demo填好的一个查找表格子。
# gas_ratios 是反推出来的、能精确落入对应编码格子的数值。
# ---------------------------------------------------------------------------
TEST_CASES = [
    {
        "name": "案例1_正常",
        "expected_fault": "N",
        "gas_ratios": (0.05, 0.5, 0.5),     # 编码 (0,1,0) -> N
        "current_jump": 0.5,                 # 低于CURRENT_JUMP_THRESHOLD.low
        "temp_slope": 0.1,                   # 低于TEMP_TREND_THRESHOLD.low
        "bn_evidence": {"油温": "低", "甲烷乙烯浓度": "正常"},
        "ett_start": 0,
    },
    {
        "name": "案例2_局部放电PD",
        "expected_fault": "PD",
        "gas_ratios": (0.05, 0.05, 0.5),     # 编码 (0,0,0) -> PD
        "current_jump": 1.0,
        "temp_slope": 0.15,
        "bn_evidence": {"氢气浓度": "超注意值"},
        "ett_start": 2000,
    },
    {
        "name": "案例3_低能量放电D1",
        "expected_fault": "D1",
        "gas_ratios": (1.5, 0.5, 4.0),       # 编码 (1,1,2) -> D1
        "current_jump": 2.0,
        "temp_slope": 0.3,
        "bn_evidence": {"局部放电": "轻度"},
        "ett_start": 4000,
    },
    {
        "name": "案例4_高能量放电D2",
        "expected_fault": "D2",
        "gas_ratios": (1.5, 0.5, 0.5),       # 编码 (1,1,0) -> D2
        "current_jump": 3.5,
        "temp_slope": 0.3,
        "bn_evidence": {"局部放电": "严重"},
        "ett_start": 6000,
    },
    {
        "name": "案例5_热故障T1",
        "expected_fault": "T1",
        "gas_ratios": (0.05, 2.0, 0.5),      # 编码 (0,2,0) -> T1
        "current_jump": 0.5,
        "temp_slope": 0.35,
        "bn_evidence": {"油温": "中", "局部过热": "轻度"},
        "ett_start": 8000,
    },
    {
        "name": "案例6_热故障T2",
        "expected_fault": "T2",
        "gas_ratios": (0.05, 2.0, 2.0),      # 编码 (0,2,1) -> T2
        "current_jump": 0.5,
        "temp_slope": 0.45,
        "bn_evidence": {"油温": "高", "局部过热": "轻度"},
        "ett_start": 10000,
    },
    {
        "name": "案例7_热故障T3",
        "expected_fault": "T3",
        "gas_ratios": (0.05, 2.0, 4.0),      # 编码 (0,2,2) -> T3
        "current_jump": 0.5,
        "temp_slope": 0.6,
        "bn_evidence": {"油温": "高", "局部过热": "严重"},
        "ett_start": 12000,
    },
]


def load_ett_window(df: pd.DataFrame, start: int, window_size: int, n_features: int) -> torch.Tensor:
    """从真实ETT数据里截取一个时间窗口，返回 (1, window_size, n_features) 张量。"""
    window = df[FEATURE_COLUMNS].iloc[start: start + window_size].values.astype(np.float32)
    assert window.shape == (window_size, n_features), \
        f"窗口数据形状异常: {window.shape}, 期望 ({window_size}, {n_features})"
    return torch.tensor(window).unsqueeze(0)


def synth_node_features(case: dict) -> torch.Tensor:
    """
    根据用例的严重程度，合成GNN分支的节点特征（9个监测点 x 3维特征）。
    这是demo数据，不是真实传感器读数。
    """
    base = np.random.default_rng(abs(hash(case["name"])) % (2**32)).normal(0, 0.3, size=(len(NODE_NAMES), 3))
    severity = case["current_jump"] + case["temp_slope"]
    base += severity * 0.1  # 用严重程度整体抬高特征幅值，制造与用例相关的信号
    return torch.tensor(base, dtype=torch.float32)


def is_valid_distribution(bpa: dict, tol: float = 1e-3) -> bool:
    """结构性检查：去掉_conflict键后应近似构成一个合法的概率分布。"""
    values = [float(v) for k, v in bpa.items() if k != "_conflict"]
    if any(v < -tol or v > 1 + tol for v in values):
        return False
    return bool(abs(sum(values) - 1.0) < 1e-2)


def run_knowledge_branch_only(case: dict, bn_model) -> dict:
    """只跑知识驱动分支（D-S证据理论合成气体+电流+油温证据，再与贝叶斯网络合成）。"""
    bpa_gas = gas_ratio_bpa(*case["gas_ratios"])
    bpa_current = current_jump_bpa(case["current_jump"])
    bpa_temp = temp_trend_bpa(case["temp_slope"])

    fused, k1 = dempster_combine(bpa_gas, bpa_current)
    fused, k2 = dempster_combine(fused, bpa_temp)

    bn_posterior = infer_fault_distribution(bn_model, evidence=case["bn_evidence"])
    fused, k3 = dempster_combine(fused, bn_posterior)

    return fused, max(k1, k2, k3)


FAULT_LABEL_ALIASES = {
    # gas_ratio_bpa 用标准故障编码里的英文简写(N/PD/D1/D2/T1/T2/T3)，
    # 内部BPA的假设集合用的是中文故障名，这里做一个宽松的判等映射，
    # 用于比较argmax结果是否落在"合理"的一类里。
    "N": {"正常"},
    "PD": {"局部放电"},
    "D1": {"电弧放电"},
    "D2": {"电弧放电"},
    "T1": {"过热"},
    "T2": {"过热"},
    "T3": {"过热"},
}


def main():
    print("=" * 70)
    print("任务2.2 多源信息融合诊断模型 —— 端到端联调测试")
    print("=" * 70)

    torch.manual_seed(42)
    np.random.seed(42)

    df = pd.read_csv(ETT_CSV_PATH)
    print(f"[数据加载] ETTh1.csv 真实数据行数: {len(df)}，使用特征列: {FEATURE_COLUMNS}")

    # 覆盖默认配置，使Transformer分支的特征通道数与ETT真实数据列数一致（7维）
    MODEL_CONFIG.n_features = len(FEATURE_COLUMNS)
    MODEL_CONFIG.window_size = 96   # 4天 @ 每小时采样，且能被patch_len=16整除的倍数处理见下
    MODEL_CONFIG.patch_len = 16

    bn_model = build_network()
    pipeline = FusionPipeline()

    results = []
    for case in TEST_CASES:
        print("\n" + "-" * 70)
        print(f"用例: {case['name']}  (预期故障编码: {case['expected_fault']})")
        record = {"name": case["name"], "expected": case["expected_fault"]}

        # ---- 1. 知识驱动分支单独跑，检验确定性查表+合成逻辑是否正确 ----
        try:
            m_know, conflict_know = run_knowledge_branch_only(case, bn_model)
            record["m_know"] = m_know
            record["conflict_know"] = conflict_know
            top_fault = max({k: v for k, v in m_know.items() if k != "Θ"}.items(), key=lambda kv: kv[1])[0]
            record["knowledge_argmax"] = top_fault
            expected_set = FAULT_LABEL_ALIASES.get(case["expected_fault"], set())
            record["knowledge_pass"] = top_fault in expected_set
            print(f"  知识驱动分支 m_know = { {k: round(v,3) for k,v in m_know.items()} }")
            print(f"  冲突系数 = {conflict_know:.3f}    argmax = {top_fault}"
                  f"    判定: {'PASS' if record['knowledge_pass'] else 'FAIL'}")
        except ValueError as e:
            record["knowledge_argmax"] = None
            record["knowledge_pass"] = "FLAGGED"
            record["conflict_know"] = None
            print(f"  知识驱动分支触发高冲突预警（设计内行为）: {e}")

        # ---- 2. 完整两级融合流程（含Transformer/GNN数据驱动分支） ----
        try:
            ts_window = load_ett_window(
                df, case["ett_start"], MODEL_CONFIG.window_size, MODEL_CONFIG.n_features
            )
            node_features = synth_node_features(case)

            m_final = pipeline.run(
                gas_ratios=case["gas_ratios"],
                current_jump=case["current_jump"],
                temp_slope=case["temp_slope"],
                bn_evidence=case["bn_evidence"],
                ts_window=ts_window,
                node_features=node_features,
            )
            valid = is_valid_distribution(m_final)
            record["m_final"] = m_final
            record["final_valid_distribution"] = valid
            print(f"  完整融合 m_final = { {k: round(v,3) for k,v in m_final.items()} }")
            print(f"  概率分布合法性检查: {'PASS' if valid else 'FAIL'}"
                  f"  （数据驱动分支为随机初始化权重，不断言其分类准确性）")
        except ValueError as e:
            record["m_final"] = None
            record["final_valid_distribution"] = "FLAGGED"
            print(f"  完整融合流程触发高冲突预警（设计内行为）: {e}")
        except Exception:
            record["m_final"] = None
            record["final_valid_distribution"] = False
            print("  完整融合流程出现非预期异常:")
            traceback.print_exc()

        results.append(record)

    # ---- 汇总 ----
    print("\n" + "=" * 70)
    print("测试结果汇总")
    print("=" * 70)
    n_total = len(results)
    n_know_pass = sum(1 for r in results if r["knowledge_pass"] is True)
    n_know_flag = sum(1 for r in results if r["knowledge_pass"] == "FLAGGED")
    n_final_pass = sum(1 for r in results if r["final_valid_distribution"] is True)
    n_final_flag = sum(1 for r in results if r["final_valid_distribution"] == "FLAGGED")

    print(f"用例总数: {n_total}")
    print(f"知识驱动分支 argmax 命中预期: {n_know_pass}/{n_total}"
          f"（另有 {n_know_flag} 例触发高冲突预警）")
    print(f"完整融合流程概率分布合法: {n_final_pass}/{n_total}"
          f"（另有 {n_final_flag} 例触发高冲突预警）")

    return results


if __name__ == "__main__":
    main()
