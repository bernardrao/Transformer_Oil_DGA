"""铁芯夹件 —— 接地电流。对应参考界面「铁芯夹件」页。

⚠️ 参考照片上这两个值显示为 `- -`，说明**那个现场也没接**这两路 CT。
我们的点位是有的，采到就有值，采不到就是 null（界面显示"—"）。
"""
from flask import request

from ..common.alerts import evaluate
from ..common.points import latest, trend
from ..common.route import api, page_blueprint
from ..common.scope import alert_limits, scope_device

bp = page_blueprint("core")

COLS = ["core_current", "clamp_current"]


@bp.get("/api/core")
@api
def core():
    dev = scope_device()
    cur = latest(dev, COLS) or {}
    # ★电平由后端算，前端只上色★ 前端自己比一次阈值就是第三份报警口径
    # （采集器 / 本模块 / 前端），见 common/alerts.py 顶部。
    # ★按台取阈值★ 同 home.py：全局那一份对高电压等级的机器是放宽的。
    return {"device": dev, "current": cur,
            "bars": evaluate(cur, COLS, alert_limits(dev)),
            "trend": trend(dev, COLS, request.args.get("hours", 24))}
