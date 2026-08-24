"""
common/route.py — 页面后端共用的路由外壳。

每个 api/<页面>.py 只做两件事：定义 SQL、把结果挂到蓝图上。
异常出口统一在这里，★不要在页面里各写各的 try/except★。
"""
from functools import wraps

from flask import Blueprint, jsonify

from .db import QueryError


def page_blueprint(name: str) -> Blueprint:
    """每个页面一个蓝图。名字用于 Flask 内部去重，与 URL 无关。"""
    return Blueprint(f"api_{name}", __name__)


def api(fn):
    """统一异常出口。

    ★ClickHouse 出问题要如实报 503，不许返回空数据装作正常★ ——
    空数据和"查不到"在界面上长得一样，但含义天差地别，必须区分开。
    ★缺作用域报 400★ —— 见 common/scope.py。
    """
    @wraps(fn)
    def wrapper(*a, **kw):
        try:
            return jsonify(fn(*a, **kw))
        except QueryError as e:
            return jsonify({"error": "数据库查询失败", "detail": str(e)}), 503
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
    return wrapper
