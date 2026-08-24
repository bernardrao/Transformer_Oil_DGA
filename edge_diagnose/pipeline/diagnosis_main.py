"""diagnosis_main.py — 邊緣診斷的獨立入口(供 PyInstaller 凍結成可執行文件)

**為什麼要這一層**：實施包裡不放源碼,診斷以單個可執行文件交付;現場需要調的
東西(庫路徑、輪詢間隔、留存天數)全部進 JSON 配置文件,不再靠命令行參數。

**它不重新實現任何判別邏輯**。判別規則只有一份,在 models.recall_first_triage;
本文件只做「讀配置 → 調用 snapshot_runner 的既有循環」。snapshot_runner 的
命令行入口原樣保留,開發機上仍然可以 `python3 -m pipeline.snapshot_runner`。

配置文件(etc/diagnosis.json):
    {
      "db_path": "/絕對路徑/stack.db",   ← 必須與採集服務指向同一個庫
      "interval_sec": 10,
      "retention_days": 7,
      "max_rows_per_device": 200000,
      "quiet": true
    }
"""
import argparse
import json
import os
import sys

from edge_diagnose.pipeline.snapshot_runner import main as runner_main

DEFAULTS = {
    "db_path": "",
    "interval_sec": 10.0,
    "retention_days": 7.0,
    "max_rows_per_device": 200000,
    "quiet": True,
}


def load_config(path: str) -> dict:
    if not os.path.isfile(path):
        sys.exit(f"[diagnosis] 找不到配置文件: {path}")
    try:
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
    except json.JSONDecodeError as e:
        sys.exit(f"[diagnosis] 配置文件不是合法 JSON: {path}\n  {e}")

    cfg = dict(DEFAULTS)
    unknown = [k for k in user if k not in DEFAULTS]
    if unknown:
        # 不靜默忽略：拼錯的鍵會讓人以為改生效了，實際還在用默認值。
        print(f"[diagnosis] 警告：配置中有無法識別的鍵 {unknown}，已忽略",
              file=sys.stderr, flush=True)
    cfg.update({k: v for k, v in user.items() if k in DEFAULTS})

    if not cfg["db_path"]:
        sys.exit(f"[diagnosis] 配置文件缺少 db_path: {path}")
    # ★必須絕對路徑★ 凍結後的可執行文件工作目錄不確定，相對路徑會指到別處，
    # 進而讀到一個空庫 —— 表現為「一直沒有診斷結論」，很難查。
    if not os.path.isabs(cfg["db_path"]):
        sys.exit(f"[diagnosis] db_path 必須是絕對路徑，當前: {cfg['db_path']}")
    return cfg


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="變壓器邊緣診斷(快照閘門)")
    ap.add_argument("-c", "--config", default="etc/diagnosis.json",
                    help="配置文件路徑(默認 etc/diagnosis.json)")
    ap.add_argument("--once", action="store_true", help="只跑一輪就退出(自檢用)")
    a = ap.parse_args(argv)

    cfg = load_config(a.config)
    print(f"[diagnosis] 配置 {a.config}", flush=True)

    # 轉成 snapshot_runner 的參數形式調用 —— 判別循環只有那一份實現
    args = ["--db", cfg["db_path"],
            "--interval", str(cfg["interval_sec"]),
            "--retention-days", str(cfg["retention_days"]),
            "--max-rows-per-device", str(int(cfg["max_rows_per_device"]))]
    if cfg["quiet"]:
        args.append("--quiet")
    if a.once:
        args.append("--once")
    return runner_main(args)


if __name__ == "__main__":
    sys.exit(main())
