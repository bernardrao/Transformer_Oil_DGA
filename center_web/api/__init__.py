"""
api/ — ★每个页面一个 Python 文件★

    api/overview.py     ↔  frontend/src/pages/index.vue        总览
    api/alerts.py       ↔  frontend/src/pages/alerts/index.vue 报警事件
    api/reviews.py      ↔  frontend/src/pages/reviews/index.vue 复检工单
    api/transformer.py  ↔  单台详情/趋势（弹窗与下钻，暂无独立页面）
    api/meta.py         ↔  全局：健康检查、公司列表

加一个页面 = 加一个 <名字>.py（导出 bp），app.py 自动发现并注册，不用改别处。
文件里放这一页的 SQL 与路由；公用的执行/作用域/异常出口在 common/。
"""
import importlib
import pkgutil
from typing import List

from flask import Blueprint


def all_blueprints() -> List[Blueprint]:
    """自动发现本包下所有导出 `bp` 的模块。★不要手工维护注册表★——
       手工表漏一行的表现是"某个页面 404"，而不是启动报错，很容易漏。"""
    out = []
    for m in pkgutil.iter_modules(__path__):
        if m.name.startswith("_"):
            continue
        mod = importlib.import_module(f"{__name__}.{m.name}")
        bp = getattr(mod, "bp", None)
        if bp is None:
            raise RuntimeError(f"api/{m.name}.py 没有导出 bp（Blueprint）")
        out.append(bp)
    return out
