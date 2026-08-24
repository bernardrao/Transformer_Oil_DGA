"""
api/reviews.py — 复检工单后端  ↔  frontend/src/pages/reviews/index.vue
未关闭复检工单。★中心侧只读★——关单入口只有边缘的 acknowledge()（见 TODO）。

    ★排序键必须是 ingest_ts，不能是 edge_id★
    `edge_id` 是**每个边缘各自的自增序列**。只有一个边缘时它碰巧是recency的代理，
    多边缘时跨边缘不可比：边缘A的 #100 与边缘B的 #100 毫无时间关系，
    "最近的未关工单"第一页就是错的 —— 而复检工单正是漏报的最后一道兜底。
    `event_ts` 同样不能用（Python 本地时间字符串，见本文件顶部铁律）。
    `review_event.ingest_ts` 是 DateTime64(3,'UTC')，中心侧收到的时刻，跨边缘可比。
"""
from flask import request

from ..common.db import CH_DB, clamp, run, where_company
from ..common.route import api, page_blueprint
from ..common.scope import scope_company

bp = page_blueprint("reviews")


@bp.route("/api/reviews")
@api
def open_reviews():
    limit = request.args.get("limit", 100)
    offset = request.args.get("offset", 0)

    where, p = where_company(scope_company())
    limit = clamp(limit, 100)
    offset = max(0, int(offset or 0))
    total = run(f"SELECT count() AS n FROM {CH_DB}.open_reviews WHERE {where}", p)
    # open_reviews 视图不带 ingest_ts，这里就地重算同样的聚合并带上它
    rows = run(f"""
        SELECT company_id, station_id, transformer_id, item_id,
               argMax(status, edge_id)        AS status,
               argMax(event_ts, edge_id)      AS last_event_ts,
               argMax(diagnosis_id, edge_id)  AS diagnosis_id,
               max(edge_id)                   AS last_edge_id,
               max(ingest_ts)                 AS last_ingest_ts
        FROM {CH_DB}.review_event
        WHERE {where}
        GROUP BY company_id, station_id, transformer_id, item_id
        HAVING status = 'OPEN'
        ORDER BY last_ingest_ts DESC LIMIT {limit} OFFSET {offset}
    """, p)
    return {"total": total[0]["n"] if total else 0,
            "limit": limit, "offset": offset, "rows": rows}
