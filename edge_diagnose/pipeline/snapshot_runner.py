"""snapshot_runner.py — 实时快照判别常驻任务

**为什么需要它**：采集器(C++ DgaWriter)直写 readings 之后，没有任何组件再对
新到的读数跑那道快照闸门了——原先这一步是由 MQTT 桥接的 ingest_reading 顺手
做掉的。缺了它，diagnosis 表永远为空，页面上的「诊断结论」永远是"暂无"。

**它做什么**：轮询 readings，把每台变压器**尚未判别过**的读数取出来，调
service.record_snapshot 补判别（写 diagnosis；REVIEW 则开复检单）。

**判别逻辑不在这里**。本文件只负责"找出哪些读数还没判"，闸门规则一律走
models.recall_first_triage —— 规则只此一份，不复制。

进度用 diagnosis 表里已有的 reading_ts 表达，不额外存游标：重启后自然从上次
判到的地方继续，也不会重复判。

用法:
    python3 -m pipeline.snapshot_runner --db /path/to/dga.db --interval 10
    python3 -m pipeline.snapshot_runner --db ... --once     # 跑一轮就退出
"""
import argparse
import time
from typing import Optional

from edge_diagnose.pipeline.service import record_snapshot
from edge_diagnose.pipeline.storage import Reading, SqliteStore


def _pending(store: SqliteStore, company_id: str, station_id: str,
             transformer_id: str, limit: int = 500):
    """该台**还没判别过**的读数（按时间正序）。

    判据：readings.ts 晚于 diagnosis 里该台最新的 snapshot reading_ts。
    没判过任何一条时取全部。
    """
    row = store.conn.execute(
        "SELECT MAX(reading_ts) AS last_ts FROM diagnosis "
        "WHERE company_id=? AND station_id=? AND transformer_id=? "
        "AND job_type='snapshot'",
        (company_id, station_id, transformer_id)).fetchone()
    last_ts = row["last_ts"] if row else None

    if last_ts is None:
        sql = ("SELECT * FROM readings WHERE company_id=? AND station_id=? "
               "AND transformer_id=? ORDER BY ts LIMIT ?")
        args = (company_id, station_id, transformer_id, limit)
    else:
        sql = ("SELECT * FROM readings WHERE company_id=? AND station_id=? "
               "AND transformer_id=? AND ts>? ORDER BY ts LIMIT ?")
        args = (company_id, station_id, transformer_id, last_ts, limit)
    return store.conn.execute(sql, args).fetchall()


def run_once(store: SqliteStore, verbose: bool = True) -> dict:
    """对所有在册设备补跑一轮快照判别，返回本轮统计。"""
    stats = {"devices": 0, "judged": 0, "review": 0, "normal": 0}
    for company_id, station_id, transformer_id in store.list_devices():
        stats["devices"] += 1
        for row in _pending(store, company_id, station_id, transformer_id):
            r = Reading(company_id=row["company_id"], station_id=row["station_id"],
                        transformer_id=row["transformer_id"], ts=row["ts"],
                        h2=row["h2"], ch4=row["ch4"], c2h6=row["c2h6"],
                        c2h4=row["c2h4"], c2h2=row["c2h2"],
                        oil_temp=row["oil_temp"],
                        # 电流列在老库/新库都可能不存在或为 NULL，用 keys() 兜底
                        core_current=row["core_current"] if "core_current" in row.keys() else None,
                        clamp_current=row["clamp_current"] if "clamp_current" in row.keys() else None)
            # 油温分支：现场油温完整时可传 True/False；这里数据里有油温但没有
            # 标定过的异常阈值，故传 None —— 闸门只用气体，过热残余留给油温
            # 分支在生产环境兜底。★不要为了"看起来更准"随手编一个阈值★
            res = record_snapshot(store, r, oil_temp_abnormal=None)
            stats["judged"] += 1
            stats["review" if res["decision"] == "REVIEW" else "normal"] += 1
            if verbose:
                print(f"  [{company_id}/{station_id}/{transformer_id}] {row['ts']}"
                      f" -> {res['decision']:6s} {res['route']}")
    return stats


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="实时快照判别常驻任务")
    ap.add_argument("--db", required=True, help="共用 SQLite 路径(绝对路径)")
    ap.add_argument("--interval", type=float, default=10.0, help="轮询间隔(秒)")
    ap.add_argument("--once", action="store_true", help="只跑一轮")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--retention-days", type=float, default=7.0,
                    help="边缘端 readings/diagnosis 保留天数，<=0 关闭清理")
    ap.add_argument("--max-rows-per-device", type=int, default=200000,
                    help="每台行数兜底上限(0=不限)，防清理失灵时磁盘失控")
    a = ap.parse_args(argv)

    store = SqliteStore(a.db)
    print(f"[snapshot_runner] 库={a.db} 间隔={a.interval}s "
          f"留存={a.retention_days}天", flush=True)

    # 清理每小时跑一次即可 —— 判别是 10 秒一轮，跟着一起跑纯属浪费。
    # 置 0 表示"从未清理过"，于是首轮启动时先清一次。
    last_purge = 0.0
    PURGE_EVERY = 3600.0
    try:
        while True:
            s = run_once(store, verbose=not a.quiet)
            if s["judged"]:
                print(f"[snapshot_runner] 本轮判别 {s['judged']} 条 "
                      f"(正常 {s['normal']} / 复检 {s['review']})，"
                      f"设备 {s['devices']} 台", flush=True)

            # ★清理必须排在判别之后★ 否则可能删掉本轮还没来得及判的读数。
            now = time.monotonic()
            if a.retention_days > 0 and (now - last_purge) >= PURGE_EVERY:
                p = store.purge(a.retention_days, a.max_rows_per_device)
                last_purge = now
                if p["readings"] or p["diagnosis"]:
                    print(f"[snapshot_runner] 留存清理: readings -{p['readings']} 行, "
                          f"diagnosis -{p['diagnosis']} 行 (早于 {p['cutoff']}, "
                          f"保护 {p['protected']} 条未关闭复检)", flush=True)
            if a.once:
                return 0
            time.sleep(a.interval)
    except KeyboardInterrupt:
        print("\n[snapshot_runner] 已停止")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
