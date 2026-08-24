"""api/meta.py — 全局端点：健康检查、公司列表。

★这两个不带 company 作用域★（公司列表本身就是用来选作用域的），
是 common/scope.py 那条规则的**唯一**例外，别再加第三个。
"""
from flask import request

from ..common.db import CH_DB, run
from ..common.route import api, page_blueprint

bp = page_blueprint("meta")


@bp.route("/api/health")
@api
def health():
    rows = run(f"""
        SELECT count() AS transformers, max(ts) AS latest_ts
        FROM {CH_DB}.current_state FINAL
    """)
    return rows[0] if rows else {"transformers": 0, "latest_ts": None}


@bp.route("/api/companies")
@api
def companies():
    """有哪些公司（三级下钻第一层 / 日后做租户隔离的入口）。"""
    return run(f"""
        SELECT company_id, count() AS total, countIf(event_alarm != 0) AS alarm
        FROM {CH_DB}.current_state FINAL
        GROUP BY company_id ORDER BY company_id
    """)
