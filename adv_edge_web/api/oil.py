"""油温油位 —— 含 v4 预留位里的温湿度组。对应参考界面「油温油位」页。

参考界面底栏那一行：顶层油温 / 底层油温 / 绕组温度 / 环境温度 / 环境湿度 / 噪声。
★噪声不在这里★ —— 用户把噪声归到局放子系统（见 api/pd.py）。
"""
from flask import request

from ..common.alerts import evaluate
from ..common.points import latest, trend
from ..common.route import api, page_blueprint
from ..common.scope import alert_limits, scope_device

bp = page_blueprint("oil")

COLS = ["oil_temp", "oil_level",
        "oil_temp_top", "oil_temp_bottom", "winding_temp",
        "ambient_temp", "ambient_humidity"]


@bp.get("/api/oil")
@api
def oil():
    dev = scope_device()
    cur = latest(dev, COLS) or {}
    # ★电平由后端算，前端只上色★ 前端自己比一次阈值就是第三份报警口径
    # （采集器 / 本模块 / 前端），见 common/alerts.py 顶部。
    # ★按台取阈值★ 同 home.py：全局那一份对高电压等级的机器是放宽的。
    return {"device": dev, "current": cur,
            "bars": evaluate(cur, COLS, alert_limits(dev)),
            "trend": trend(dev, COLS, request.args.get("hours", 24))}
