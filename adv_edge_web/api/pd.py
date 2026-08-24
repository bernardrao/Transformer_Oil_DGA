"""局放（含噪声）—— ★未接入★

用户 2026-07-31："局放与振动，稍晚来处理，处理前页面暂时显示无数据。"

★但"显示无数据"不能用空数组实现★ —— 见 common/points.py::unavailable()。
空数组会把「未接入」「已接入但断链」「后端挂了」渲染成同一个样子；
今天无害，等局放真接上、某天链路断了，页面还是那句"暂无数据"，
没人会去查。那就是我们亲手造的静默失效通道。

接入时要做的：
  1. 采集侧 —— ★这一段不是"改参数"就行的★。edge_collector 的模型是
     "轮询一个点 → 得到一个 float"，而 PRPS/PRPD 是相位-幅值-周次三维谱。
     标量点位确实只是加配置（今天已验证），波形要另开通道。
  2. 原始图谱存文件留边缘、定期删除；特征值进 pd_features 表并上送中心。
     四条约束见 adv_edge_web/UI_REFERENCE.md §4（pin-on-alarm / 写入侧硬容量上限 /
     SLA 边界 / 文件没了≠记录不存在）。
  3. 把这里的 available 翻成 true —— 那是一次**显式的契约变更**，
     contract_check 会盯着，不会悄悄漂移。
"""
from ..common.points import unavailable
from ..common.route import api, page_blueprint

bp = page_blueprint("pd")

CHANNELS = [
    {"subsystem": "ultrasonic", "label": "超声波", "channels": list(range(1, 9))},
    {"subsystem": "uhf",        "label": "特高频", "channels": list(range(9, 13))},
    {"subsystem": "hf",         "label": "高频",   "channels": list(range(13, 17))},
    {"subsystem": "noise",      "label": "噪声",   "channels": [1]},
]


@bp.get("/api/pd")
@api
def pd():
    return {**unavailable("局放", "局放子系统未接入：本机没有局放采集点位，"
                                  "原始图谱通道与 pd_features 表尚未接线。"),
            # 通道编号沿用参考界面的全局编号（通道一..十六），
            # 让界面能把骨架画出来并逐路标"未接入"，而不是一片空白。
            "layout": CHANNELS}
