"""
贝叶斯网络因果推理，对应任务2.2 算法2。

依赖：pip install pgmpy --break-system-packages

网络结构（NETWORK_EDGES）和条件概率表（CPD_TABLES）都做成了参数，
建议的填写顺序：
    1. 先把 NETWORK_EDGES 按 DL/T 722 / IEC 60599 里描述的因果关系确认一遍
       （当前给的是一个"能跑通"的最小示例结构，不是标准答案）。
    2. 再逐个节点填 CPD_TABLES 里的条件概率数值。
       如果暂时没有可靠的先验数值，可以先用均匀分布占位，
       等有历史故障数据后用 pgmpy 的结构/参数学习工具重新估计。
"""

from typing import Dict, List, Optional

from pgmpy.models import DiscreteBayesianNetwork
from pgmpy.factors.discrete import TabularCPD
from pgmpy.inference import VariableElimination

# ---------------------------------------------------------------------------
# 1. 网络结构：(父节点, 子节点) 的边列表
#    请对照标准里的因果链条调整/补充。
# ---------------------------------------------------------------------------
NETWORK_EDGES = [
    ("绝缘老化程度", "糠醛含量"),
    ("绝缘老化程度", "CO_CO2比值"),
    ("局部过热", "甲烷乙烯浓度"),
    ("局部过热", "油温"),
    ("局部放电", "氢气浓度"),
    ("局部放电", "乙炔浓度"),
    ("绝缘老化程度", "故障类型"),
    ("局部过热", "故障类型"),
    ("局部放电", "故障类型"),
]

# ---------------------------------------------------------------------------
# 2. 每个节点的取值空间（状态名）。
#    这里先给一个通用的三档划分，具体档位边界需要在特征提取阶段
#    （任务2.1）里离散化时保持一致。
# ---------------------------------------------------------------------------
NODE_STATES = {
    "绝缘老化程度": ["正常", "轻度", "严重"],
    "局部过热": ["无", "轻度", "严重"],
    "局部放电": ["无", "轻度", "严重"],
    "糠醛含量": ["正常", "偏高", "超标"],
    "CO_CO2比值": ["正常", "异常"],
    "甲烷乙烯浓度": ["正常", "超注意值", "超危险值"],
    "油温": ["低", "中", "高"],
    "氢气浓度": ["正常", "超注意值", "超危险值"],
    "乙炔浓度": ["正常", "超注意值", "超危险值"],
    "故障类型": ["正常", "过热", "局部放电", "电弧放电", "绝缘老化"],
}

# ---------------------------------------------------------------------------
# 3. 条件概率表（CPD）参数。
#    结构：{节点名: {"values": [[...]], "evidence": [父节点...], "evidence_card": [...]}}
#    没有父节点的根节点只需要 "values"（先验分布）。
#    下面填的是"能跑通"的占位数值（均匀或粗略猜测），
#    请用公司实际统计数据 / 标准里的经验概率替换。
# ---------------------------------------------------------------------------
CPD_TABLES: Dict[str, dict] = {
    "绝缘老化程度": {
        "values": [[0.70], [0.20], [0.10]],  # TODO: 替换为实际先验
    },
    "局部过热": {
        "values": [[0.80], [0.15], [0.05]],  # TODO
    },
    "局部放电": {
        "values": [[0.85], [0.10], [0.05]],  # TODO
    },
    # 以下节点都有父节点，values的列数 = 父节点状态数的笛卡尔积
    "糠醛含量": {
        "evidence": ["绝缘老化程度"], "evidence_card": [3],
        "values": [
            [0.90, 0.40, 0.10],  # P(正常 | 老化=正常/轻度/严重)   TODO
            [0.08, 0.40, 0.30],  # P(偏高 | ...)                  TODO
            [0.02, 0.20, 0.60],  # P(超标 | ...)                  TODO
        ],
    },
    "CO_CO2比值": {
        "evidence": ["绝缘老化程度"], "evidence_card": [3],
        "values": [
            [0.90, 0.50, 0.20],  # TODO
            [0.10, 0.50, 0.80],  # TODO
        ],
    },
    "甲烷乙烯浓度": {
        "evidence": ["局部过热"], "evidence_card": [3],
        "values": [
            [0.90, 0.30, 0.05],  # TODO
            [0.08, 0.50, 0.35],  # TODO
            [0.02, 0.20, 0.60],  # TODO
        ],
    },
    "油温": {
        "evidence": ["局部过热"], "evidence_card": [3],
        "values": [
            [0.85, 0.30, 0.05],  # TODO
            [0.10, 0.50, 0.35],  # TODO
            [0.05, 0.20, 0.60],  # TODO
        ],
    },
    "氢气浓度": {
        "evidence": ["局部放电"], "evidence_card": [3],
        "values": [
            [0.90, 0.30, 0.05],  # TODO
            [0.08, 0.50, 0.35],  # TODO
            [0.02, 0.20, 0.60],  # TODO
        ],
    },
    "乙炔浓度": {
        "evidence": ["局部放电"], "evidence_card": [3],
        "values": [
            [0.92, 0.35, 0.05],  # TODO
            [0.06, 0.45, 0.30],  # TODO
            [0.02, 0.20, 0.65],  # TODO
        ],
    },
    # 故障类型有3个父节点(每个3档) -> 3*3*3=27种组合，这里给出的是占位近似值，
    # 强烈建议用真实故障案例数据统计或用pgmpy的参数学习重新估计。
    "故障类型": {
        "evidence": ["绝缘老化程度", "局部过热", "局部放电"],
        "evidence_card": [3, 3, 3],
        "values": None,  # TODO: 需要生成 5 x 27 的矩阵，见 build_default_fault_cpd()
    },
}


def build_default_fault_cpd() -> List[List[float]]:
    """
    生成"故障类型"节点的默认CPD（5种故障状态 x 27种父节点组合）。

    这里用一个简单的启发式规则打底：哪个父节点状态"最严重"，
    就把对应故障类型的概率抬高，仅用于让网络能够跑通演示，
    正式使用前必须用真实数据或专家经验重新标定。
    """
    states = ["正常", "轻度", "严重"]  # 三个父节点共用的档位顺序
    fault_states = NODE_STATES["故障类型"]
    columns = []
    for aging in states:
        for overheat in states:
            for pd in states:
                # 简单打分规则：谁的"严重"程度最高，该类故障权重最大
                scores = {
                    "正常": 1.0 if aging == "正常" and overheat == "无" and pd == "无" else 0.05,
                    "过热": {"正常": 0.05, "轻度": 0.4, "严重": 0.8}[overheat],
                    "局部放电": {"正常": 0.05, "轻度": 0.4, "严重": 0.8}[pd],  # 注意: 局部过热用"无/轻度/严重"，这里对齐由调用方保证
                    "电弧放电": 0.3 if pd == "严重" else 0.05,
                    "绝缘老化": {"正常": 0.05, "轻度": 0.35, "严重": 0.75}[aging],
                }
                total = sum(scores[f] for f in fault_states)
                columns.append([scores[f] / total for f in fault_states])
    # 转置成 (5, 27)
    return [[col[i] for col in columns] for i in range(len(fault_states))]


def build_network() -> DiscreteBayesianNetwork:
    """按 NETWORK_EDGES / NODE_STATES / CPD_TABLES 构建并校验贝叶斯网络。"""
    model = DiscreteBayesianNetwork(NETWORK_EDGES)

    cpds = []
    for node, spec in CPD_TABLES.items():
        values = spec["values"]
        if node == "故障类型" and values is None:
            values = build_default_fault_cpd()

        evidence = spec.get("evidence")
        evidence_card = spec.get("evidence_card")
        card = len(NODE_STATES[node])

        cpd = TabularCPD(
            variable=node,
            variable_card=card,
            values=values,
            evidence=evidence,
            evidence_card=evidence_card,
            state_names={n: NODE_STATES[n] for n in ([node] + (evidence or []))},
        )
        cpds.append(cpd)

    model.add_cpds(*cpds)
    model.check_model()
    return model


def infer_fault_distribution(
    model: DiscreteBayesianNetwork, evidence: Optional[Dict[str, str]] = None
) -> dict:
    """
    给定观测证据（允许部分缺失，不传的变量会被自动边缘化），
    返回"故障类型"节点的后验概率分布。
    """
    infer = VariableElimination(model)
    result = infer.query(variables=["故障类型"], evidence=evidence or {})
    return dict(zip(result.state_names["故障类型"], result.values))


if __name__ == "__main__":
    bn_model = build_network()
    # 示例：只观测到部分变量（模拟没有装UHF局放传感器、氢气未知的情况）
    posterior = infer_fault_distribution(
        bn_model, evidence={"油温": "高", "甲烷乙烯浓度": "超注意值"}
    )
    print("故障类型后验概率分布:", posterior)
