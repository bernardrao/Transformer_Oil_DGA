"""
api/overview.py — 总览页后端  ↔  frontend/src/pages/index.vue

三个端点都服务同一个页面：汇总卡片 / 站点表 / 变压器表。

★读取行数 = 台数，与历史长度无关★
全部走 `center.current_state`（ReplacingMergeTree，ORDER BY 不含 ts，每台恰好一行）。
实测对比（3 台 / 27 万行历史）：
    走 current_state      3 行 /  146 B /   3 ms
    同样查询走 readings   273,005 行 / 9.6 MiB / 164 ms   ← 随历史线性变慢
"""
from flask import request

from ..common.db import CH_DB, clamp, run, where_company
from ..common.route import api, page_blueprint
from ..common.scope import scope_company

bp = page_blueprint("overview")


@bp.route("/api/overview")
@api
def overview():
    """顶部汇总卡片。

    注意 alarm 与 warn 的关系：★alarm 位是 warn 的子集★（见根 ALERT_CODES.md），
    所以"仅注意" = warn 非零且 alarm 为零，**不能把两者相加**。
    前端字段名是 warn_only 而不是 warn，就是为了让这件事在接口上显式。
    """
    where, p = where_company(scope_company())
    rows = run(f"""
        SELECT count()                                        AS total,
               countIf(event_alarm != 0)                      AS alarm,
               countIf(event_warn != 0 AND event_alarm = 0)   AS warn_only,
               countIf(event_warn = 0 AND event_alarm = 0)    AS normal,
               max(ts)                                        AS latest_ts
        FROM {CH_DB}.current_state FINAL
        WHERE {where}
    """, p)
    out = rows[0] if rows else {"total": 0, "alarm": 0, "warn_only": 0,
                                "normal": 0, "latest_ts": None}

    # 未关闭复检工单数。open_reviews 是对 review_event 的 GROUP BY 视图 ——
    # 工单本身低基数（一台一次故障才两行），暂不为它单建当前状态表；
    # ★若日后工单量级上来，这里会变成扫描点，先量再优化★
    w2, p2 = where_company(scope_company())
    r2 = run(f"SELECT count() AS open_reviews FROM {CH_DB}.open_reviews WHERE {w2}", p2)
    out["open_reviews"] = r2[0]["open_reviews"] if r2 else 0
    return out


@bp.route("/api/stations")
@api
def stations():
    """站点级汇总（三级下钻第二层）。3000 台也只返回站点数量级的行。"""
    where, p = where_company(scope_company())
    return run(f"""
        SELECT company_id, station_id,
               count()                                      AS total,
               countIf(event_alarm != 0)                    AS alarm,
               countIf(event_warn != 0 AND event_alarm = 0) AS warn_only,
               max(ts)                                      AS latest_ts
        FROM {CH_DB}.current_state FINAL
        WHERE {where}
        GROUP BY company_id, station_id
        ORDER BY alarm DESC, warn_only DESC, station_id
    """, p)


@bp.route("/api/transformers")
@api
def transformers():
    """变压器列表（第三层）。★永远分页★——3000 台不可能一次渲染。

    status: alarm / warn / normal / 空(全部)；q: 变压器编号模糊匹配。
    ★筛选全部在服务端★，没有"取回全部再前端筛"的做法。
    """
    where, p = where_company(scope_company())
    station = request.args.get("station")
    status = request.args.get("status")
    q = request.args.get("q")

    if station:
        where += " AND station_id = {station:String}"
        p["station"] = station
    if status == "alarm":
        where += " AND event_alarm != 0"
    elif status == "warn":
        where += " AND event_warn != 0 AND event_alarm = 0"
    elif status == "normal":
        where += " AND event_warn = 0 AND event_alarm = 0"
    if q:
        where += " AND positionCaseInsensitive(transformer_id, {q:String}) > 0"
        p["q"] = q

    limit = clamp(request.args.get("limit"), 100)
    offset = max(0, int(request.args.get("offset") or 0))
    total = run(f"SELECT count() AS n FROM {CH_DB}.current_state FINAL WHERE {where}", p)
    rows = run(f"""
        SELECT company_id, station_id, transformer_id, ts,
               h2, ch4, c2h6, c2h4, c2h2, oil_temp, oil_level,
               micro_water, gas_content, core_current, clamp_current,
               oil_temp_top, oil_temp_bottom,
               winding_temp, ambient_temp, ambient_humidity,
               load_current_a, load_current_b, load_current_c,
               load_active_power, load_rate,
               event_warn, event_alarm
        FROM {CH_DB}.current_state FINAL
        WHERE {where}
        ORDER BY event_alarm DESC, event_warn DESC, station_id, transformer_id
        LIMIT {limit} OFFSET {offset}
    """, p)
    return {"total": total[0]["n"] if total else 0,
            "limit": limit, "offset": offset, "rows": rows}
