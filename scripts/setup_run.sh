#!/bin/bash
# =============================================================================
# scripts/setup_run.sh  —  創建運行目錄並安裝演示配置
#
# ★為什麼需要這一步★
#   run/ 目錄**不是編譯產物**，bootstrap.sh 不會創建它。演示配置 stack.json 裡
#   有四處絕對路徑（日誌、緩存庫、DGA 庫、debug 前端根目錄），必須指向本機的
#   實際位置才能跑起來。以前這個目錄是手工建的，換一台機器就沒了，照著文檔
#   走到「啟動採集器」那一步會直接卡住 —— 所以固化成腳本。
#
# 用法：
#   bash scripts/setup_run.sh
#   IC_RUN_DIR=/srv/dga/run bash scripts/setup_run.sh     # 自定義運行目錄
#
# 冪等：重複執行不會覆蓋已有的 stack.json（怕蓋掉現場改過的端口/對象引用）。
#       要強制重建加 --force。
# =============================================================================
set -e

REPO="$(cd "$(dirname "$0")/.." && pwd)"        # 仓库根
ROOT="$REPO/edge_collector"
# 與 bootstrap.sh 同一套約定：產物與運行數據都在源碼樹外
RUN="${IC_RUN_DIR:-/projects/91_transformer_algorithm/run}"
SRC_CFG="$REPO/edge_collector/config/stack.json"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
info() { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn() { echo -e "${YELLOW}[WARN]${NC}  $*"; }
die()  { echo -e "${RED}[FAIL]${NC}  $*"; exit 1; }

[[ -f "$SRC_CFG" ]] || die "找不到演示配置 $SRC_CFG"

mkdir -p "$RUN"
info "運行目錄: $RUN"

DST_CFG="$RUN/stack.json"
if [[ -f "$DST_CFG" && "$1" != "--force" ]]; then
    warn "$DST_CFG 已存在，保留不動（要覆蓋加 --force）"
else
    # 用 python 改 JSON 而不是 sed：sed 改路徑容易誤傷（同一串路徑在多個 key
    # 裡出現，且 debug_root 指向源碼樹、db_path 指向運行目錄，方向不同）。
    python3 - "$SRC_CFG" "$DST_CFG" "$RUN" "$REPO" <<'PY'
import json, sys
src, dst, run, root = sys.argv[1:5]   # root = 仓库根
c = json.load(open(src, encoding='utf-8'))

# 三處指向運行目錄
c.setdefault('logging', {})['file']  = f'{run}/stack.log'
c.setdefault('cache',   {})['db_path'] = f'{run}/stack.db'
c.setdefault('dga_db',  {})['db_path'] = f'{run}/stack.db'
# 一處指向源碼樹（debug 模式下前端從磁盤實時伺服）
# 前端已拆到 edge_web/www（拆分前是 edge_collector/web）
c.setdefault('web',     {})['debug_root'] = f'{root}/edge_web/www'

json.dump(c, open(dst, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print(f'[setup_run] 日誌      {c["logging"]["file"]}')
print(f'[setup_run] 數據庫    {c["dga_db"]["db_path"]}')
print(f'[setup_run] 前端根    {c["web"]["debug_root"]}')
print(f'[setup_run] Web 端口  {c["web"]["port"]}')
PY
    info "已生成 $DST_CFG"
fi

# ★本脚本只管运行目录，不装 systemd 单元★
# 单元的安装归 scripts/install.sh 一处所有（那里要做模板渲染、凭据抢救、
# 分组启用）。两个地方各装一遍的话，逻辑一定会分叉，而分叉的那一天
# 表现是"某台机器上的单元和别的机器不一样"，没人查得出为什么。
echo ""
info "单元与定时任务：bash scripts/install.sh install_units edge timers"
info "下一步："
echo "    cd $RUN"
echo "    <build>/dga_61850_server 15638 &        # 先起模擬源"
echo "    <build>/industrial_collector stack.json &"
