"""油中气体 —— 当前值 + 趋势。对应参考界面「油中气体」页。"""
from flask import request

from ..common.alerts import derived_total_hc, evaluate
from ..common.points import latest, trend
from ..common.route import api, page_blueprint
from ..common.scope import alert_limits, scope_device

bp = page_blueprint("gas")

# ★五种特征气体必须齐★ —— 它们是 IEC 60599 三比值的输入，缺一条诊断就不成立。
COLS = ["h2", "ch4", "c2h6", "c2h4", "c2h2",
        "co", "co2", "total_hc", "o2", "n2", "micro_water", "gas_content"]


@bp.get("/api/gas")
@api
def gas():
    dev = scope_device()
    cur = latest(dev, COLS) or {}
    # ★电平由后端算，前端只上色★ 前端自己比一次阈值就是第三份报警口径
    # （采集器 / 本模块 / 前端），见 common/alerts.py 顶部。
    # ★按台取阈值★ 同 home.py：全局那一份对高电压等级的机器是放宽的。
    lim = alert_limits(dev)
    bars = evaluate(cur, COLS, lim)
    # ★total_hc 必须与首页同一种算法★ 首页用的是**派生和**（四种烃相加），
    # 这里若直接判原始列，同一个量会在两页画出两种颜色 —— 而"颜色乱跳"的
    # 后果是值班员不再看颜色。
    bars["total_hc"] = derived_total_hc(cur, lim)
    return {"device": dev, "current": cur, "bars": bars,
            "trend": trend(dev, COLS, request.args.get("hours", 24))}
