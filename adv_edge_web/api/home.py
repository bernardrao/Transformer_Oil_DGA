"""首页 —— 参考界面的综合状态页。

对应参考界面：告警条 + 三张主气体卡 + 六张次卡 + 智能决策 + 各子系统状态摘要。

★综合评分刻意不做★（用户 2026-07-31："晚点再聊"）。
真要做的时候先看 TODO 里记的那个矛盾：参考界面在告警活跃时仍显示"99 分 优秀"。
本页现在把**报警状态**放在评分本该在的位置 —— 这不是占位，是更安全的默认。
"""
from ..common.alerts import (co_over_co2, cross_check, derived_tdcg,
                             derived_total_hc, evaluate)
from ..common.points import latest
from ..common.route import api, page_blueprint
from ..common.scope import (alert_limits, devmap, nameplate_gap, scope_device,
                            strip_prefix, topic_prefix, transformer_of)
from ..common.db import run

bp = page_blueprint("home")

GASES = ["h2", "ch4", "c2h6", "c2h4", "c2h2", "co", "co2", "total_hc"]
OTHER = ["oil_temp", "oil_level", "micro_water", "gas_content",
         "core_current", "clamp_current"]


@bp.get("/api/home")
@api
def home():
    dev = scope_device()
    # ★必须换算成 transformer_id★ diagnosis / review_event 按三级身份存，
    # 而作用域参数是 device_id。不换算就只能不过滤 —— 见 scope.transformer_of()
    # 里记的那个实测：T1 本来 0 张工单，未过滤时显示 2 张、结论还是 T3 的。
    tx = transformer_of(dev)
    cur = latest(dev, GASES + OTHER) or {}

    # ★工单优先于诊断结论★ —— 未关闭的复检工单意味着"这台还没查清楚"，
    # 它必须盖过一条看起来正常的最新结论。顺序反了就是漏报。
    open_reviews = run(
        "SELECT COUNT(*) AS n FROM review_event "
        "WHERE transformer_id = :tx AND status != 'CLOSED'", {"tx": tx})
    diag = run(
        "SELECT run_ts, decision, route, suspected_type, reason "
        "FROM diagnosis WHERE transformer_id = :tx ORDER BY id DESC LIMIT 1",
        {"tx": tx})

    # ★柱状图的颜色必须由后端定，不是前端拿阈值现比★
    # 前端再实现一次，就是**第三份**报警口径（采集器 / 本模块 / 前端）。
    # 这里算完还与采集器的权威掩码对账，见 common/alerts.py。
    # ★按台取阈值，不是全局那一份★（2026-08-14）
    # 传 dev 之前，一台按 220kV 收紧过的机器会用全网值上色 ——
    # 采集器判了告警而柱子是绿的，且 cross_check 只会说"口径不一致"。
    lim = alert_limits(dev)
    bars = evaluate(cur, GASES + OTHER, lim)
    bars["total_hc"] = derived_total_hc(cur, lim)   # 总烃按派生和判，见该函数
    # 纤维素（纸绝缘）判据：CO/CO2 比值。★方向是 CO 除以 CO2★，见 alerts.py
    ratio = co_over_co2(cur, lim)
    # ★TDCG ≠ 总烃★ 六种可燃气之和（含 CO 与 H2），IEEE 表的最后一列
    tdcg = derived_tdcg(cur, lim)
    mask_check = cross_check(cur, bars, bars["total_hc"], ratio, tdcg)

    return {
        "device": dev,
        "transformer_id": tx,
        "ts": cur.get("ts"),
        # 逐点电平 + 阈值：level -1 = 不表态（缺失/质量坏/无阈值），★不是正常★
        "bars": bars,
        # CO/CO2 比值 = 纸绝缘是否参与。★三比值法判不了纸，这条是补它的盲区★
        "co_over_co2": ratio,
        # TDCG（六种可燃气之和）。★与 total_hc(四种烃) 是两个量，界面要分开标★
        "tdcg": tdcg,
        # 与采集器掩码对账的结果；agrees=false 时界面必须喊出来
        "mask_check": mask_check,
        # ★缺失是 null 不是 0★ latest() 直接透传 SQLite 的 NULL
        "current": {k: cur.get(k) for k in GASES + OTHER},
        "event_warn": cur.get("event_warn") or 0,
        "event_alarm": cur.get("event_alarm") or 0,
        "open_reviews": open_reviews[0]["n"] if open_reviews else 0,
        # ★没有结论时是 null，界面必须显示"暂无结论"而不是"正常"★
        "diagnosis": diag[0] if diag else None,
        # ★铭牌缺项要在首页当场喊出来★（2026-08-14 用户提）
        # 缺 voltage_kv / 油量 会**改变判级结果**（前者按最严档判、后者整条不判），
        # 而这两件事在别的地方都只表现为"看起来正常"：多报会被当噪声，
        # 「不可判」灰格子混在一屏绿色里没人会注意。所以放在首页最上面。
        # 只影响台账显示的那几项**不进红条**，见 scope.NAMEPLATE_IMPACT。
        "nameplate_gap": nameplate_gap(
            devmap().get(strip_prefix(dev, topic_prefix()), {}).get("nameplate", {})),
    }
