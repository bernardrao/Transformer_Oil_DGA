"""
api/transformer.py — 单台详情与趋势  ↔  总览页的下钻/弹窗

这两个端点的 URL 里已经带了 company/station/transformer，作用域来自路径本身，
所以**不经过 scope_company()** —— 这是 common/scope.py 那条规则的合法例外
（另一个例外是 api/meta.py 的公司列表）。
"""
from typing import Any, Dict, List

from flask import request

from ..common.db import CH_DB, clamp, run, where_company
from ..common.route import api, page_blueprint

bp = page_blueprint("transformer")


@bp.route("/api/transformer/<company>/<station>/<transformer>")
@api
def transformer_detail(company, station, transformer):
    """
    单台当前状态 + 诊断结论。

    ★★ 合并规则与边缘 `/api/diagnosis` 必须一致（召回优先的核心）★★
      未关闭(OPEN)的复检单 **优先于** 最新一条 diagnosis。
      原因：每日趋势复算判 NORMAL 时按设计**不会**去动 review_event —— 只有人工
      acknowledge() 能关单。若这里直接取最新 diagnosis，就会在复检单还挂着的时候
      把界面刷成"正常"，等于在显示层把数据层刻意保住的复检状态冲掉，
      制造出一个"看起来正常"的漏报。
      ★任何情况下都不得在无结论时伪造 NORMAL★
    """
    p = {"c": company, "s": station, "t": transformer}
    key = ("company_id = {c:String} AND station_id = {s:String} "
           "AND transformer_id = {t:String}")

    cur = run(f"""
        SELECT * FROM {CH_DB}.current_state FINAL WHERE {key}
    """, p)
    diag = run(f"""
        SELECT * FROM {CH_DB}.current_diagnosis FINAL WHERE {key}
    """, p)
    # 该台未关闭的复检单（argMax by edge_id —— ★不按 event_ts 排，它是本地时间字符串★）
    reviews = run(f"""
        SELECT * FROM {CH_DB}.open_reviews WHERE {key}
        ORDER BY last_edge_id DESC LIMIT 10
    """, p)

    out: Dict[str, Any] = {
        "company_id": company, "station_id": station, "transformer_id": transformer,
        "current": cur[0] if cur else None,
        "open_reviews": reviews,
        "decision": None,
        "note": "",
    }
    d = diag[0] if diag else None
    if reviews:
        # ★有 OPEN 单 → 一律 REVIEW★，并带上触发它的那条诊断的原因
        out["decision"] = "REVIEW"
        out["review_note"] = reviews[0].get("item_id")
    elif d:
        out["decision"] = d.get("decision")
    else:
        out["note"] = "尚无诊断结论"      # ★不伪造 NORMAL★
    if d:
        out["diagnosis"] = d
    return out


@bp.route("/api/history/<company>/<station>/<transformer>")
@api
def history(company, station, transformer):
    hours = request.args.get("hours", 24)
    limit = request.args.get("limit", 500)
    """
    单台趋势。★必须同时限时间和限条数★——不限时间就是扫历史表。
    只在"下钻到单台"时才查 readings，且带上完整主键前缀，走 ORDER BY 索引。
    """
    limit = clamp(limit, 500)
    hours = clamp(hours, 24, 24 * 90)
    return run(f"""
        SELECT ts, h2, ch4, c2h6, c2h4, c2h2, oil_temp, oil_level, micro_water,
               gas_content, core_current, clamp_current,
               oil_temp_top, oil_temp_bottom,
               winding_temp, ambient_temp, ambient_humidity,
               load_current_a, load_current_b, load_current_c,
               load_active_power, load_rate,
               event_warn, event_alarm
        FROM {CH_DB}.readings FINAL
        WHERE company_id = {{c:String}} AND station_id = {{s:String}}
          AND transformer_id = {{t:String}}
          AND ts > now() - INTERVAL {hours} HOUR
        ORDER BY ts DESC
        LIMIT {limit}
    """, {"c": company, "s": station, "t": transformer})
