#!/usr/bin/env python3
# db_maintenance.py — SQLite 生产韧性维护（完整性检查 + VACUUM INTO 快照轮转）
#
# 为什么这样做（而不是换 Firebird）：本地盘 + WAL + synchronous=FULL 下 SQLite 已不损坏，
# 缺的只是「早发现 + 可还原」。本脚本提供：
#   1) 对**在跑的库**做 integrity_check —— 损坏早发现（read-only，WAL 下不阻塞采集）；
#   2) VACUUM INTO 生成**压缩快照**副本 —— 不锁源库、不阻塞 cache_ring 写（实测 116MB≈290ms）；
#   3) 校验快照本身可用，再按份数轮转 —— 不留一个还原不了的"假备份"。
#
# 由 systemd timer 每日低峰调用。退出码 !=0 → systemd 记录失败（journalctl 可查）。
# 纯标准库，无第三方依赖。
#
# 环境变量（均有默认）：
#   DGA_DB          源库路径
#   DGA_BACKUP_DIR  快照目录
#   DGA_BACKUP_KEEP 保留份数

import os, sys, glob, sqlite3, time
from datetime import datetime

DB     = os.environ.get("DGA_DB",         "/projects/91_transformer_algorithm/run/stack.db")
BAKDIR = os.environ.get("DGA_BACKUP_DIR", "/projects/91_transformer_algorithm/run/backups")
KEEP   = int(os.environ.get("DGA_BACKUP_KEEP", "7"))

def log(level, msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] [{level}] {msg}", flush=True)

def integrity(path):
    """返回 (ok: bool, detail: str)。integrity_check 通过读快照进行，WAL 下不阻塞写。"""
    con = sqlite3.connect(path, timeout=15)
    try:
        rows = con.execute("PRAGMA integrity_check;").fetchall()
    finally:
        con.close()
    res = [r[0] for r in rows]
    return (res == ["ok"], "; ".join(res)[:400])

def main():
    if not os.path.exists(DB):
        log("ERROR", f"源库不存在: {DB}")
        return 2
    os.makedirs(BAKDIR, exist_ok=True)

    # 1) 在跑库完整性检查 —— 损坏早发现
    ok, detail = integrity(DB)
    if not ok:
        log("CRITICAL", f"源库 integrity_check 失败: {detail}")
        log("CRITICAL", "★不覆盖既有快照★ 保住上一次的好备份；请人工介入（可用最近快照还原）。")
        return 3
    log("INFO", "源库 integrity_check = ok")

    # 2) VACUUM INTO 压缩快照（不锁源库、不阻塞采集写）
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    snap  = os.path.join(BAKDIR, f"stack-{stamp}.db")
    for f in (snap, snap + "-wal", snap + "-shm"):
        if os.path.exists(f):
            os.unlink(f)
    t0 = time.perf_counter()
    con = sqlite3.connect(DB, timeout=15)
    try:
        con.execute(f"VACUUM INTO '{snap}'")
    finally:
        con.close()
    dt = time.perf_counter() - t0
    size_mb = os.path.getsize(snap) / 1e6
    log("INFO", f"快照已生成 {os.path.basename(snap)} {size_mb:.1f}MB，用时 {dt*1000:.0f}ms")

    # 3) 校验快照可用 —— 不留还原不了的假备份
    ok, detail = integrity(snap)
    if not ok:
        log("CRITICAL", f"快照 integrity_check 失败，删除该快照: {detail}")
        os.unlink(snap)
        return 4
    log("INFO", "快照 integrity_check = ok（可还原）")

    # 4) 轮转：只留最新 KEEP 份
    snaps = sorted(glob.glob(os.path.join(BAKDIR, "stack-*.db")))
    old = snaps[:-KEEP] if KEEP > 0 else []
    for f in old:
        try:
            os.unlink(f)
            log("INFO", f"轮转删除旧快照 {os.path.basename(f)}")
        except OSError as e:
            log("WARN", f"删除旧快照失败 {f}: {e}")
    log("INFO", f"完成。当前保留 {min(len(snaps), KEEP)} 份（上限 {KEEP}）。")
    return 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log("ERROR", f"维护异常: {e}")
        sys.exit(1)
