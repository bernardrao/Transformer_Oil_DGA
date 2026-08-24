"""
两级融合总流程，对应任务2.2 算法5。

知识驱动分支（D-S证据理论 + 贝叶斯网络）与数据驱动分支（Transformer + GNN）
各自输出一个故障类型的信任度分布，再做一次D-S合成，得到最终诊断结果。

本文件里的 MLP 融合层参数、类别名称对齐等，都需要你在联调阶段
根据实际训练情况调整；当前重点是把"接口"打通。
"""

from typing import Dict

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch_geometric.data import Batch

from shared.ds_evidence import fuse_all_evidence, dempster_combine
from center_diagnose.models.bayesian_network import build_network, infer_fault_distribution
from center_diagnose.models.transformer_model import TimeSeriesTransformer, MODEL_CONFIG
from center_diagnose.models.gnn_model import TransformerFaultGNN, GNN_CONFIG, NODE_NAMES, build_graph


# 数据驱动分支两个模型的隐层表示拼接后，过一层MLP，输出类别logits。
class DataDrivenFusionHead(nn.Module):
    def __init__(self, tf_dim: int, gnn_dim: int, n_classes: int):
        super().__init__()
        self.mlp = nn.Sequential(
            nn.Linear(tf_dim + gnn_dim, 64),
            nn.ReLU(),
            nn.Linear(64, n_classes),
        )

    def forward(self, h_tf: torch.Tensor, h_gnn: torch.Tensor) -> torch.Tensor:
        return self.mlp(torch.cat([h_tf, h_gnn], dim=-1))


def bn_bpa_to_ds_format(bn_posterior: Dict[str, float]) -> Dict[str, float]:
    """
    把贝叶斯网络输出的后验概率分布，转成D-S证据理论的BPA格式，
    以便和D-S证据合成结果做进一步融合。这里做的是最简单的直接映射，
    如果类别名称体系不一致，需要先对齐再合并。
    """
    return dict(bn_posterior)


class FusionPipeline:
    """
    知识驱动 + 数据驱动 两级融合的总入口。

    使用方式：
        pipeline = FusionPipeline()
        result = pipeline.run(
            gas_ratios=(...), current_jump=..., temp_slope=...,
            bn_evidence={...},
            ts_window=<torch.Tensor>,
            node_features=<torch.Tensor>,
        )
    """

    def __init__(self):
        self.bn_model = build_network()
        self.tf_model = TimeSeriesTransformer(MODEL_CONFIG)
        self.gnn_model = TransformerFaultGNN(GNN_CONFIG)
        self.data_head = DataDrivenFusionHead(
            tf_dim=MODEL_CONFIG.d_model,
            gnn_dim=GNN_CONFIG.hidden_dim,
            n_classes=MODEL_CONFIG.n_classes,
        )
        # TODO: 加载训练好的权重，例如：
        # self.tf_model.load_state_dict(torch.load("checkpoints/transformer.pt"))
        # self.gnn_model.load_state_dict(torch.load("checkpoints/gnn.pt"))
        # self.data_head.load_state_dict(torch.load("checkpoints/fusion_head.pt"))

    # ---------------- 知识驱动分支 ----------------
    def knowledge_branch(self, gas_ratios, current_jump, temp_slope, bn_evidence) -> Dict[str, float]:
        ds_bpa, conflict = fuse_all_evidence(gas_ratios, current_jump, temp_slope)
        bn_posterior = infer_fault_distribution(self.bn_model, evidence=bn_evidence)
        bn_bpa = bn_bpa_to_ds_format(bn_posterior)

        m_know, _ = dempster_combine(ds_bpa, bn_bpa)
        return m_know

    # ---------------- 数据驱动分支 ----------------
    def data_branch(self, ts_window: torch.Tensor, node_features: torch.Tensor) -> Dict[str, float]:
        self.tf_model.eval()
        self.gnn_model.eval()
        with torch.no_grad():
            h_tf = self.tf_model.encode(ts_window)  # (1, d_model)

            graph = build_graph(node_features)
            batch = Batch.from_data_list([graph])
            h_gnn = self.gnn_model.encode(batch.x, batch.edge_index, batch.batch)  # (1, hidden_dim)

            logits = self.data_head(h_tf, h_gnn)
            probs = F.softmax(logits, dim=-1).squeeze(0)

        return dict(zip(MODEL_CONFIG.class_names, probs.tolist()))

    # ---------------- 二级融合 ----------------
    def run(
        self,
        gas_ratios,
        current_jump: float,
        temp_slope: float,
        bn_evidence: dict,
        ts_window: torch.Tensor,
        node_features: torch.Tensor,
    ) -> Dict[str, float]:
        m_know = self.knowledge_branch(gas_ratios, current_jump, temp_slope, bn_evidence)
        m_data = self.data_branch(ts_window, node_features)

        m_final, conflict = dempster_combine(m_know, m_data)
        m_final["_conflict"] = conflict  # 附带记录冲突系数，便于人工复核判断置信程度
        return m_final


if __name__ == "__main__":
    # 端到端跑通示例（需要先把 iec60599_table.py / ds_evidence.py 里的
    # 阈值和查找表填好，否则 gas_ratio_bpa 会报错提醒你）
    pipeline = FusionPipeline()

    dummy_ts_window = torch.randn(1, MODEL_CONFIG.window_size, MODEL_CONFIG.n_features)
    dummy_node_features = torch.randn(len(NODE_NAMES), GNN_CONFIG.node_feature_dim)

    result = pipeline.run(
        gas_ratios=(0.05, 2.5, 0.8),
        current_jump=2.0,
        temp_slope=0.6,
        bn_evidence={"油温": "高", "甲烷乙烯浓度": "超注意值"},
        ts_window=dummy_ts_window,
        node_features=dummy_node_features,
    )
    print("最终融合诊断结果:", result)
