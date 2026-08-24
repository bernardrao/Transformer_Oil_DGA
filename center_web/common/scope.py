"""
common/scope.py — 公司作用域（多租户的入口）

★从第一天就把 company 穿进每一条查询★，哪怕现在只有一家公司。
日后加鉴权时，只要把 `scope_company()` 改成"从会话里取"，所有 SQL 一行都不用动；
反过来，等有了鉴权再回头补，就得逐条查询去加 WHERE —— 必漏。

★"不带作用域"必须是显式选项，不能是默认行为★
早期版本缺省返回 None，而 None 等于**不过滤**；前端又从不带 company，
结果是：为了鉴权而精心穿进每条 SQL 的作用域参数，在生产路径上一次都没被走到过 ——
等真加了鉴权才发现它从来没生效过。现在没有作用域就直接 400。
"""
import os

from flask import request

ALLOW_ALL = os.environ.get("CENTER_ALLOW_ALL_COMPANIES", "0") == "1"


def scope_company():
    c = request.args.get("company") or os.environ.get("CENTER_DEFAULT_COMPANY")
    if c:
        return c
    if ALLOW_ALL:                     # 联调/单公司部署时显式打开
        return None
    raise ValueError("缺少 company 作用域（带 ?company= 或设 CENTER_DEFAULT_COMPANY；"
                     "确需跨公司查询请设 CENTER_ALLOW_ALL_COMPANIES=1）")
