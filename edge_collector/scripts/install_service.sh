#!/bin/bash
# ★★ 已废弃，不要用 ★★（2026-08-03）
# 它引用的 config/config.json 早已不存在，$ROOT/build 也不是现在的产物路径
# （产物在源码树外）。照它跑会装出一个起不来的单元。
#
# 现在用：  bash scripts/install.sh install_units edge timers
#          bash scripts/install.sh enable_units  edge timers
# 全部 13 个单元的模板在 scripts/systemd/*.in，安装时按实际路径渲染。
#
# 保留本文件只为不打断可能存在的旧引用；下一次清理时删掉。
# ─────────────────────────────────────────────────────────────────────────
# scripts/install_service.sh — 安装为 systemd 服务
set -e
echo "★本脚本已废弃★ 请用: bash scripts/install.sh install_units edge timers" >&2
exit 1
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BIN="$ROOT/build/industrial_collector"
CFG="$ROOT/config/config.json"

[ -f "$BIN" ] || { echo "请先编译: bash scripts/bootstrap.sh"; exit 1; }

sudo cp "$BIN" /usr/local/bin/industrial_collector
sudo mkdir -p /etc/industrial_collector
sudo cp "$CFG" /etc/industrial_collector/config.json

sudo tee /etc/systemd/system/industrial-collector.service > /dev/null << EOF
[Unit]
Description=Industrial Data Collector (Modbus/IEC104 -> MQTT + Web UI)
After=network.target

[Service]
ExecStart=/usr/local/bin/industrial_collector /etc/industrial_collector/config.json
WorkingDirectory=/etc/industrial_collector
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable industrial-collector
sudo systemctl start  industrial-collector
echo "服务已启动，查看日志: journalctl -fu industrial-collector"
