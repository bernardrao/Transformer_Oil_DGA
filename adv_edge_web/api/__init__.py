"""
api/ — ★每个页面一个 Python 文件★（与参考界面的 8 项导航一一对应）

    api/home.py    ↔ pages/index.vue        首页（综合状态）
    api/gas.py     ↔ pages/gas/index.vue    油中气体
    api/pd.py      ↔ pages/pd/index.vue     局放      ★未接入，声明式不可用★
    api/core.py    ↔ pages/core/index.vue   铁芯夹件
    api/load.py    ↔ pages/load/index.vue   负荷      ★未接入，声明式不可用★
    api/oil.py     ↔ pages/oil/index.vue    油温油位
    api/vib.py     ↔ pages/vib/index.vue    振动      ★未接入，声明式不可用★
    api/system.py  ↔ pages/system/index.vue 系统
    api/meta.py    ↔ 全局：健康检查、本机设备列表

加一个页面 = 加一个 <名字>.py（导出 bp），app.py 自动发现，不用改别处。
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
