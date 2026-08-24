"""
图神经网络（GNN）关联诊断模型，对应任务2.2 算法4。

依赖：pip install torch torch-geometric --break-system-packages

图结构（节点/边）是本模块最关键的参数——节点是各监测点，
边应来自任务2.1"多参量关联分析"的实际结论，而不是随便全连接。
下面的 NODE_NAMES / EDGE_LIST 是一个"能跑通"的示例结构，
请替换成你们分析出来的真实关联关系。
"""

from dataclasses import dataclass
from typing import List, Tuple

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch_geometric.data import Data, Batch
from torch_geometric.nn import GCNConv, global_mean_pool

# ---------------------------------------------------------------------------
# 1. 节点定义：每个监测点一个节点
#    顺序即节点索引，下面 EDGE_LIST 按此顺序引用。
# ---------------------------------------------------------------------------
NODE_NAMES: List[str] = [
    "油温",            # 0
    "绕组温度",         # 1
    "铁芯接地电流",      # 2
    "夹件接地电流",      # 3
    "甲烷",            # 4
    "乙炔",            # 5
    "氢气",            # 6
    "微水",            # 7
    "套管介损",         # 8
]  # TODO: 按实际接入的监测点增删

# ---------------------------------------------------------------------------
# 2. 边定义：物理关联关系（无向图用双向边表示）
#    请对照任务2.1"多参量关联分析"的结论调整，而不是保留这个示例。
# ---------------------------------------------------------------------------
EDGE_LIST: List[Tuple[int, int]] = [
    (0, 1), (1, 0),  # 油温 <-> 绕组温度
    (2, 3), (3, 2),  # 铁芯接地电流 <-> 夹件接地电流
    (0, 4), (4, 0),  # 油温 <-> 甲烷（反映化学反应速率关系）
    (5, 6), (6, 5),  # 乙炔 <-> 氢气（局部放电特征气体常伴随出现）
    (7, 8), (8, 7),  # 微水 <-> 套管介损（受潮相关性）
]  # TODO: 补充/修正边关系


@dataclass
class GNNConfig:
    node_feature_dim: int = 3     # 每个节点的特征维度，如 [当前值, 趋势斜率, 突变分数]
                                   # TODO: 与任务2.1实际输出的特征维度对齐
    hidden_dim: int = 32
    n_classes: int = 6            # TODO: 与Transformer模块的n_classes / class_names保持一致


GNN_CONFIG = GNNConfig()


def build_edge_index() -> torch.Tensor:
    """把 EDGE_LIST 转成 torch_geometric 需要的 edge_index 张量，形状 (2, n_edges)。"""
    return torch.tensor(EDGE_LIST, dtype=torch.long).t().contiguous()


def build_graph(node_features: torch.Tensor) -> Data:
    """
    根据节点特征构建单张图。

    参数
    ----
    node_features : torch.Tensor, 形状 (len(NODE_NAMES), node_feature_dim)
        每个监测点当前的特征向量，来自任务2.1的特征提取结果。
    """
    assert node_features.shape[0] == len(NODE_NAMES), \
        "node_features的行数必须等于NODE_NAMES的节点数量。"
    return Data(x=node_features, edge_index=build_edge_index())


class TransformerFaultGNN(nn.Module):
    """两层图卷积 + 全局池化的故障诊断GNN。"""

    def __init__(self, config: GNNConfig = GNN_CONFIG):
        super().__init__()
        self.config = config
        self.conv1 = GCNConv(config.node_feature_dim, config.hidden_dim)
        self.conv2 = GCNConv(config.hidden_dim, config.hidden_dim)
        self.classifier = nn.Linear(config.hidden_dim, config.n_classes)

    def encode(self, x: torch.Tensor, edge_index: torch.Tensor, batch: torch.Tensor) -> torch.Tensor:
        """返回图级别池化表示（供 fusion.py 拼接使用），不经过最终分类层。"""
        x = F.relu(self.conv1(x, edge_index))
        x = F.relu(self.conv2(x, edge_index))
        return global_mean_pool(x, batch)  # (batch, hidden_dim)

    def forward(self, x: torch.Tensor, edge_index: torch.Tensor, batch: torch.Tensor) -> torch.Tensor:
        pooled = self.encode(x, edge_index, batch)
        return self.classifier(pooled)


if __name__ == "__main__":
    cfg = GNN_CONFIG
    model = TransformerFaultGNN(cfg)

    # 用随机特征构建一张示例图，验证网络结构能跑通
    dummy_node_features = torch.randn(len(NODE_NAMES), cfg.node_feature_dim)
    graph = build_graph(dummy_node_features)
    batch = Batch.from_data_list([graph])  # 单图打包成batch=1

    logits = model(batch.x, batch.edge_index, batch.batch)
    probs = torch.softmax(logits, dim=-1)
    print("输出logits形状:", logits.shape)
    print("示例概率分布:", probs[0].tolist())
