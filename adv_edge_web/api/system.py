"""系统 —— 装置信息与通信状态。对应参考界面「系统」页。"""
from ..common.db import run
from ..common.points import latest
from ..common.route import api, page_blueprint
from ..common.scope import devices

bp = page_blueprint("system")


@bp.get("/api/system")
@api
def system():
    """各设备最近一次上报的时刻 + 环/上送水位。

    ★每台单独 LIMIT 1，不做 GROUP BY★ —— 见 common/points.py 的理由。
    """
    devs = []
    for d in devices():
        row = latest(d["device_id"], [])
        devs.append({"device_id": d["device_id"],
                     "ts": row["ts"] if row else None,
                     "seq": row["seq"] if row else None,
                     "event_warn": (row or {}).get("event_warn") or 0,
                     "event_alarm": (row or {}).get("event_alarm") or 0})

    head = run("SELECT seq FROM cache_ring ORDER BY seq DESC LIMIT 1")
    cursors = run("SELECT name, cursor FROM upload_cursor")
    schema = run("SELECT key, value FROM meta WHERE key IN "
                 "('cache_schema_version','cache_columns')")
    return {
        "devices": devs,
        "ring_head_seq": head[0]["seq"] if head else None,
        "upload_cursor": {c["name"]: c["cursor"] for c in cursors},
        "meta": {m["key"]: m["value"] for m in schema},
    }
