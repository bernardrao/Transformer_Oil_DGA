#!/bin/bash
# =============================================================================
# scripts/make_package.sh  —  打三模塊實施包
#
#   dga-edge/
#   ├── 1-edge_datasource/   數據模擬（61850 模擬源 + docker 模擬器/broker）
#   ├── 2-edge_collector/   採集服務（可執行文件 + 配置 + run.sh）
#   ├── 3-edge_diagnose/   邊緣診斷（凍結的可執行文件 + 配置 + run.sh）
#   ├── data/          ★2 與 3 共用的 stack.db★
#   └── run.sh         採集+診斷合起來起停
#
# ★2 和 3 為什麼必須放在一起★
#   它們通過**同一個 SQLite 文件**耦合（採集寫 readings，診斷讀 readings 寫
#   diagnosis）。SQLite 是本地文件不是網絡服務，所以這兩個模塊不能分裝到不同
#   主機。目錄分開只是組織上的分開，共用的庫統一放在 data/。
#   若各模塊各自帶一個 run/，兩邊會生成**兩個不同的庫**，診斷讀到空庫 ——
#   表現為「頁面一直沒有診斷結論」，極難查。
#
# ★包必須可搬遷★ 不能殘留任何指回構建樹/源碼樹的絕對路徑；需要絕對路徑的地方
#   （SQLite）一律由 run.sh 首次啟動時按實際落腳位置計算。
#
# 用法：
#   bash scripts/make_package.sh
#   IC_DIST_DIR=/tmp/pkg bash scripts/make_package.sh
# =============================================================================
set -e

REPO="$(cd "$(dirname "$0")/.." && pwd)"          # 仓库根（拆分后七个模块的父目录）
ALGO="$REPO"                                      # PyInstaller 从这里跑，包路径才解析得到
BUILD="${IC_BUILD_DIR:-/projects/91_transformer_algorithm/build}"
DIST="${IC_DIST_DIR:-/projects/91_transformer_algorithm/dist}"
PKG="$DIST/dga-edge"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
info() { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn() { echo -e "${YELLOW}[WARN]${NC}  $*"; }
die()  { echo -e "${RED}[FAIL]${NC}  $*"; exit 1; }

[[ -x "$BUILD/industrial_collector" ]] || die "缺少 $BUILD/industrial_collector，先跑 edge_collector/scripts/bootstrap.sh"
[[ -x "$BUILD/dga_61850_server"     ]] || die "缺少 $BUILD/dga_61850_server，先跑 edge_datasource/scripts/build.sh"
python3 -c "import PyInstaller" 2>/dev/null || die "缺少 PyInstaller，執行: pip3 install pyinstaller --break-system-packages"

# 前端編進二進制。二進制比前端源舊 = 內嵌的是舊頁面，裝到現場是舊界面且難察覺。
NEWEST_WEB="$(find "$REPO/edge_web/www" -type f -newer "$BUILD/industrial_collector" | head -1 || true)"
[[ -z "$NEWEST_WEB" ]] || die "前端 $NEWEST_WEB 比二進制新，請先 (cd $BUILD && make) 再打包"

rm -rf "$PKG"
mkdir -p "$PKG"/{1-edge_datasource/{bin,etc,simulators},2-edge_collector/{bin,etc},3-edge_diagnose/{bin,etc},data,doc}

# ═══ 1  數據模擬 ═════════════════════════════════════════════════════════════
info "[1/3] 數據模擬"
cp "$BUILD/dga_61850_server" "$PKG/1-edge_datasource/bin/"
cp -r "$REPO/edge_datasource/simulators/." "$PKG/1-edge_datasource/simulators/" 2>/dev/null || true

cat > "$PKG/1-edge_datasource/etc/simulator.conf" <<'CONF'
# 數據模擬參數。run.sh 直接 source 本文件。
# ★這裏只有 61850 模擬源是 DGA 演示用的★ docker/ 下那套是通用採集器的五協議
# 模擬器 + MQTT broker，DGA 這條線用不到，見本目錄 README。

# 61850 DGA 模擬源監聽端口（採集服務必須指向同一個端口）
SIM_PORT=15638
CONF

cat > "$PKG/1-edge_datasource/run.sh" <<'SH'
#!/bin/bash
# 數據模擬：start | stop | status
SELF="$(cd "$(dirname "$0")" && pwd)"
source "$SELF/etc/simulator.conf"
BIN="$SELF/bin/dga_61850_server"
LOG="$SELF/simulator.log"
# 進程匹配帶上本模塊的絕對路徑：機器上若另有一個模擬源，只按名字匹配會誤判成
# 「已在運行」，本模塊就悄悄不啟動了。
PAT="$BIN"

case "${1:-start}" in
  start)
    pgrep -f "$PAT" >/dev/null && { echo "[sim] 已在運行"; exit 0; }
    setsid nohup "$BIN" "$SIM_PORT" >> "$LOG" 2>&1 < /dev/null &
    sleep 2
    pgrep -f "$PAT" >/dev/null && echo "[sim] 已啟動 :$SIM_PORT" || {
        echo "[sim] 啟動失敗，見 $LOG"; tail -5 "$LOG"; exit 1; }
    ;;
  stop)
    pids=$(pgrep -f "$PAT" || true)
    [[ -z "$pids" ]] && { echo "[sim] 未運行"; exit 0; }
    for p in $pids; do kill "$p" 2>/dev/null || true; done
    echo "[sim] 已停止 ($pids)"
    ;;
  status)
    p=$(pgrep -f "$PAT" | tr '\n' ' ')
    echo "[sim] ${p:-未運行}  端口 $SIM_PORT"
    ;;
  *) echo "用法: $0 {start|stop|status}"; exit 1;;
esac
SH

cat > "$PKG/1-edge_datasource/README.md" <<'MD'
# 1 · 數據模擬

```bash
bash run.sh start | stop | status
```

## 這個目錄裡有兩套東西，別混

| | 用途 | DGA 這條線 |
|---|---|---|
| `bin/dga_61850_server` | **變壓器 DGA 模擬源**，三台 × 16 個量 | **要**，這就是數據來源 |
| `docker/` | MQTT broker + 五協議模擬器(Modbus/104/OPC UA/DLT645/698) | **不要**，通用採集器的驗證環境 |

DGA 這條線的數據流是：`dga_61850_server` → 採集服務 → SQLite → 邊緣診斷。

`docker/` **只是驗證用的，現場部署時不存在** —— 那套五協議模擬器是驗證通用採集
器各規約用的，跟變壓器 DGA 無關。隨包帶著只為在裝機前能自測，正式投運時整個
`1-edge_datasource/` 都不需要（數據來自現場真實裝置）。

MQTT broker 也是可選的 —— 它只做北向上送，不起也能看到全部數據
（採集服務會把數據緩存在庫裡，broker 恢復後續傳）。要起：

```bash
cd docker && docker compose up -d --build mqtt
```

## 參數

`etc/simulator.conf`：

| 項 | 說明 |
|----|------|
| `SIM_PORT` | 61850 監聽端口，默認 15638。**改了要同步改採集服務的配置** |

## 三台模擬的工況

| 台 | 工況 | 特徵 | 預期判別 |
|----|------|------|---------|
| T1 | 正常 | 乙炔恆為 0 | `NORMAL` |
| T2 | 局部放電 | 氫氣 60→160，乙炔可檢出 | `REVIEW` |
| T3 | 過熱 | 乙烯偏高 + 油溫偏高 | `REVIEW` |

可直接用來核對診斷結論對不對。
MD

# ═══ 2  採集服務 ═════════════════════════════════════════════════════════════
info "[2/3] 採集服務"
cp "$BUILD/industrial_collector" "$PKG/2-edge_collector/bin/"

# 模板裡不留本機絕對路徑：run.sh 首次啟動時按落腳位置重算（自檢會攔住殘留）
python3 - "$REPO/edge_collector/config/stack.json" "$PKG/2-edge_collector/etc/collector.json.tmpl" <<'PY'
import json, sys
c = json.load(open(sys.argv[1], encoding='utf-8'))
c.setdefault('logging', {})['file']    = '<DATA>/collector.log'
c.setdefault('cache',   {})['db_path'] = '<DATA>/stack.db'
c.setdefault('dga_db',  {})['db_path'] = '<DATA>/stack.db'
w = c.setdefault('web', {})
w['debug'] = False          # 實施包走內嵌前端
w.pop('debug_root', None)   # 這一項指回源碼樹，包裡絕不能留
json.dump(c, open(sys.argv[2], 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
PY

cat > "$PKG/2-edge_collector/run.sh" <<'SH'
#!/bin/bash
# 採集服務：start | stop | status
SELF="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$SELF/.." && pwd)"
DATA="$ROOT/data"                     # ★與邊緣診斷共用★
CFG="$SELF/etc/collector.json"
BIN="$SELF/bin/industrial_collector"
PAT="$BIN"
mkdir -p "$DATA"

# 配置在首次啟動時按**當前落腳位置**生成（SQLite 要求絕對路徑，打包時算不出）。
# 已存在則保留：現場可能改過端口和對象引用，不能沖掉。
if [[ ! -f "$CFG" ]]; then
    python3 - "$SELF/etc/collector.json.tmpl" "$CFG" "$DATA" <<'PY'
import json, sys
tmpl, dst, data = sys.argv[1:4]
c = json.load(open(tmpl, encoding='utf-8'))
c['logging']['file']  = f'{data}/collector.log'
c['cache']['db_path'] = f'{data}/stack.db'
c['dga_db']['db_path'] = f'{data}/stack.db'
json.dump(c, open(dst, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print(f'[collector] 已生成 {dst}')
PY
fi

case "${1:-start}" in
  start)
    pgrep -f "$PAT" >/dev/null && { echo "[collector] 已在運行"; exit 0; }
    setsid nohup "$BIN" "$CFG" >> "$DATA/collector_stdout.log" 2>&1 < /dev/null &
    sleep 5
    PORT=$(python3 -c "import json;print(json.load(open('$CFG'))['web']['port'])")
    pgrep -f "$PAT" >/dev/null && echo "[collector] 已啟動  Web http://127.0.0.1:$PORT" || {
        echo "[collector] 啟動失敗"; tail -5 "$DATA/collector_stdout.log"; exit 1; }
    ;;
  stop)
    pids=$(pgrep -f "$PAT" || true)
    [[ -z "$pids" ]] && { echo "[collector] 未運行"; exit 0; }
    for p in $pids; do kill "$p" 2>/dev/null || true; done
    echo "[collector] 已停止 ($pids)"
    ;;
  status)
    p=$(pgrep -f "$PAT" | tr '\n' ' ')
    echo "[collector] ${p:-未運行}"
    [[ -f "$CFG" ]] && {
        PORT=$(python3 -c "import json;print(json.load(open('$CFG'))['web']['port'])")
        curl -s -o /dev/null -w "[collector] Web http://127.0.0.1:$PORT -> %{http_code}\n" \
             "http://127.0.0.1:$PORT/" || echo "[collector] Web 無響應"; }
    ;;
  *) echo "用法: $0 {start|stop|status}"; exit 1;;
esac
SH

cat > "$PKG/2-edge_collector/README.md" <<'MD'
# 2 · 採集服務

按 IEC 61850 輪詢變壓器，寫入 SQLite，同時提供 Web 界面。

```bash
bash run.sh start | stop | status
```

## 配置

首次啟動時由 `etc/collector.json.tmpl` 生成 `etc/collector.json`，
其中的絕對路徑按包的實際落腳位置計算。**之後改配置直接改
`etc/collector.json`**，不會被覆蓋。

| 字段 | 默認 | 說明 |
|------|------|------|
| `web.port` | 15680 | Web 界面端口 |
| `web.bind` | `0.0.0.0` | 只允許本機訪問改 `127.0.0.1` |
| `devices[].iec61850.port` | 15638 | **必須等於數據模擬的 `SIM_PORT`**，三台各一處 |
| `devices[].iec61850.poll_interval` | 5.0 | 輪詢秒數。現場設計值 15 min(900) |
| `dga_db.db_path` | `../data/stack.db` | ★與邊緣診斷共用，不要改成別的路徑★ |
| `mqtt.port` | 15631 | 北向 broker，可選 |

> `iec61850.port` 在配置裡出現**三次**（三台變壓器各一份）。只改一兩處的表現是
> 「有的變壓器有數、有的沒數」，看著像設備故障，實際是配置沒同步：
> `sed -i 's/"port": 15638/"port": 新端口/g' etc/collector.json`

## 與其他模塊的關係

- 上游：數據模擬（或現場真實裝置）。改端口要兩邊一致。
- 下游：邊緣診斷**讀同一個 `data/stack.db`**，所以這兩個模塊必須在同一台機器上。
- 61850 對象引用是**演示命名**，現場須按廠家 ICD/CID 替換。

## Web 界面

前端已編進可執行文件，不依賴任何外部目錄。瀏覽器打開
`http://<機器IP>:15680/` → 左側「油中氣體」。

**無鑑權，僅限內網部署。**
MD

# ═══ 3  邊緣診斷 ═════════════════════════════════════════════════════════════
info "[3/3] 邊緣診斷（PyInstaller 凍結，約需 1 分鐘）"
FRZ="$(mktemp -d)"
( cd "$ALGO" && python3 -m PyInstaller --onefile --clean \
    --distpath "$FRZ/dist" --workpath "$FRZ/work" --specpath "$FRZ" \
    --name dga_diagnosis \
    --exclude-module torch --exclude-module torch_geometric \
    --exclude-module pgmpy --exclude-module pandas \
    --exclude-module matplotlib --exclude-module IPython \
    --hidden-import edge_diagnose.models.recall_first_triage \
    --hidden-import edge_diagnose.models.recall_first_scheme \
    --hidden-import shared.history_discriminator \
    --hidden-import shared.ds_evidence \
    edge_diagnose/pipeline/diagnosis_main.py ) > "$FRZ/build.log" 2>&1 \
  || { tail -20 "$FRZ/build.log"; die "PyInstaller 打包失敗，完整日誌 $FRZ/build.log"; }
cp "$FRZ/dist/dga_diagnosis" "$PKG/3-edge_diagnose/bin/"
rm -rf "$FRZ"

# ★参数文件必须随包★ 冻结后 params.py 在可执行文件同级的 etc/ 找它。
# 漏了这个文件，诊断一启动就 FileNotFoundError（源码跑得好好的，包里跑不了）。
cp "$REPO/config/dga_params.json" "$PKG/3-edge_diagnose/etc/"

cat > "$PKG/3-edge_diagnose/etc/diagnosis.json.tmpl" <<'JSON'
{
  "db_path": "<DATA>/stack.db",
  "interval_sec": 10,
  "retention_days": 7,
  "max_rows_per_device": 200000,
  "quiet": true
}
JSON

cat > "$PKG/3-edge_diagnose/run.sh" <<'SH'
#!/bin/bash
# 邊緣診斷：start | stop | status | once
SELF="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$SELF/.." && pwd)"
DATA="$ROOT/data"                     # ★與採集服務共用★
CFG="$SELF/etc/diagnosis.json"
BIN="$SELF/bin/dga_diagnosis"
PAT="$BIN"
mkdir -p "$DATA"

# ★不要刪★ dga_diagnosis 是 PyInstaller --onefile，啟動時會把捆綁的 .so 解壓到
# $TMPDIR 再 exec。不少嵌入式/邊緣鏡像把 /tmp 掛成 noexec，那樣程序一啟動就死在
# 動態加載器上，報錯很難懂。改用包內目錄解壓，繞開 /tmp 的掛載選項。
# 若包本身所在分區也是 noexec，就只能換位置或改用 --onedir 重新打包。
export TMPDIR="$SELF/tmp"
mkdir -p "$TMPDIR"

if [[ ! -f "$CFG" ]]; then
    python3 - "$SELF/etc/diagnosis.json.tmpl" "$CFG" "$DATA" <<'PY'
import json, sys
tmpl, dst, data = sys.argv[1:4]
c = json.load(open(tmpl, encoding='utf-8'))
c['db_path'] = f'{data}/stack.db'
json.dump(c, open(dst, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
print(f'[diagnosis] 已生成 {dst}')
PY
fi

case "${1:-start}" in
  start)
    pgrep -f "$PAT" >/dev/null && { echo "[diagnosis] 已在運行"; exit 0; }
    setsid nohup "$BIN" --config "$CFG" >> "$DATA/diagnosis.log" 2>&1 < /dev/null &
    sleep 3
    pgrep -f "$PAT" >/dev/null && echo "[diagnosis] 已啟動" || {
        echo "[diagnosis] 啟動失敗"; tail -5 "$DATA/diagnosis.log"; exit 1; }
    ;;
  stop)
    pids=$(pgrep -f "$PAT" || true)
    [[ -z "$pids" ]] && { echo "[diagnosis] 未運行"; exit 0; }
    for p in $pids; do kill "$p" 2>/dev/null || true; done
    echo "[diagnosis] 已停止 ($pids)"
    ;;
  once)   "$BIN" --config "$CFG" --once ;;   # 跑一輪就退出，自檢用
  status)
    p=$(pgrep -f "$PAT" | tr '\n' ' ')
    echo "[diagnosis] ${p:-未運行}"
    DB=$(python3 -c "import json;print(json.load(open('$CFG'))['db_path'])" 2>/dev/null)
    [[ -f "$DB" ]] && python3 - "$DB" <<'PY' || echo "[diagnosis] 庫尚未生成"
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
for t in ('readings', 'diagnosis', 'review_event'):
    try: print(f'[diagnosis]   {t:14s}', c.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0])
    except Exception as e: print(f'[diagnosis]   {t:14s} —', e)
PY
    ;;
  *) echo "用法: $0 {start|stop|status|once}"; exit 1;;
esac
SH

cat > "$PKG/3-edge_diagnose/README.md" <<'MD'
# 3 · 邊緣診斷

對採集到的讀數跑**召回優先快照閘門**，寫診斷結論、開複檢單。

```bash
bash run.sh start | stop | status
bash run.sh once      # 只跑一輪就退出，用來自檢
```

`bin/dga_diagnosis` 是凍結後的可執行文件，**不含源碼、不需要裝 Python 依賴**
（numpy 等已打進去）。目標機只要有 python3 供 run.sh 讀配置即可。

> **裝機前先看一眼 `mount | grep /tmp`。** 這個可執行文件是 PyInstaller
> `--onefile`，啟動時要把捆綁的 `.so` 解壓出來再執行。不少嵌入式鏡像把 `/tmp`
> 掛成 `noexec`，那樣程序一啟動就死在動態加載器上，報錯很難懂。
> `run.sh` 已經把解壓目錄改到包內的 `tmp/` 來繞開這一點——但如果**包所在的分區**
> 本身也是 `noexec`，就得把包換個位置，或用 `--onedir` 重新打包。

## 配置

首次啟動時由 `etc/diagnosis.json.tmpl` 生成 `etc/diagnosis.json`：

| 字段 | 默認 | 說明 |
|------|------|------|
| `db_path` | `../data/stack.db` | ★必須與採集服務指向同一個庫，且是絕對路徑★ |
| `interval_sec` | 10 | 輪詢間隔 |
| `retention_days` | 7 | 只保證一週數據完整，防邊緣硬盤無限膨脹 |
| `max_rows_per_device` | 200000 | 每台行數兜底上限，清理失靈時的第二道保險 |
| `quiet` | true | false 則逐條打印判別結果 |

配置裡有拼錯的鍵會**打印警告**而不是靜默忽略 —— 否則你以為改生效了，
實際還在用默認值。

## 為什麼必須和採集服務在同一台機器

兩者通過**同一個 SQLite 文件**耦合：採集寫 `readings`，診斷讀 `readings`、
寫 `diagnosis`。SQLite 是本地文件不是網絡服務，跨機共享會損壞數據。

`db_path` 指到別處的表現是「頁面一直沒有診斷結論」——診斷在一個空庫上空轉，
不報錯。改 `db_path` 前想清楚。

## 判別邏輯

- 規則只有一份：召回優先三比值閘門（IEC 60599），**寧可誤報、不可漏報**
- 五種特徵氣體任一缺失或質量非 GOOD，整條讀數丟棄，**絕不用 0 代替**
- 只有人工確認能關閉複檢單；之後再出現 NORMAL 也不會沖掉已開的複檢
- 進度不另存游標：由 `diagnosis` 表裡的 `reading_ts` 表達，重啟自然續判

## 長週期趨勢診斷

當前只跑快照閘門。長週期（8 天以上）趨勢診斷規劃放到**中心側**大服務器，
結果經 MQTT 反推回來。相關代碼隨包帶著但邊緣端不調用。
MD

# ═══ 頂層 ════════════════════════════════════════════════════════════════════
cp "$ALGO/BUILD_AND_RUN.md" "$PKG/doc/" 2>/dev/null || warn "沒找到 BUILD_AND_RUN.md"

cat > "$PKG/run.sh" <<'SH'
#!/bin/bash
# 採集服務 + 邊緣診斷 一起起停（這兩個共用 data/stack.db，本來就得同進同退）
# 數據模擬是獨立的一塊，單獨用 1-edge_datasource/run.sh；現場接真實裝置時不需要它。
SELF="$(cd "$(dirname "$0")" && pwd)"
case "${1:-start}" in
  start)
    # ★順序不能反★ 診斷要讀採集建的庫；採集先起才能把庫和表建好
    bash "$SELF/2-edge_collector/run.sh" start
    bash "$SELF/3-edge_diagnose/run.sh" start
    ;;
  stop)
    bash "$SELF/3-edge_diagnose/run.sh" stop
    bash "$SELF/2-edge_collector/run.sh" stop
    ;;
  status)
    bash "$SELF/2-edge_collector/run.sh" status
    bash "$SELF/3-edge_diagnose/run.sh" status
    ;;
  *) echo "用法: $0 {start|stop|status}"; exit 1;;
esac
SH

cat > "$PKG/README.md" <<'MD'
# DGA 邊緣側實施包

拷到目標機**任意位置**即可運行，不依賴源碼樹和構建樹。

```
dga-edge/
├── 1-edge_datasource/   數據模擬   61850 模擬源 + docker 模擬器/broker
├── 2-edge_collector/   採集服務   採集 + Web 界面
├── 3-edge_diagnose/   邊緣診斷   快照閘門判別
├── data/          ★2 與 3 共用的 stack.db 與日誌★
├── run.sh         採集+診斷一起起停
└── doc/           完整編譯與運行說明
```

## 快速開始

```bash
bash 1-edge_datasource/run.sh start     # 模擬源（接真實裝置時跳過）
bash run.sh start                 # 採集 + 診斷
bash run.sh status
```

瀏覽器打開 `http://<機器IP>:15680/` → 左側「油中氣體」。

停止：`bash run.sh stop && bash 1-edge_datasource/run.sh stop`

## 依賴

- Linux x86_64 —— 採集器與模擬源全靜態鏈接，診斷是凍結可執行文件，**均無運行時庫依賴**
- `python3` —— 僅 run.sh 用來讀寫 JSON 配置
- Docker —— **可選**，只有要起 MQTT broker 時才需要

不需要 pip 裝任何東西。診斷所需的 numpy 已打進可執行文件。

## 模塊之間的關係

```
1-edge_datasource :15638 ──61850──▶ 2-edge_collector :15680 ──寫──▶ data/stack.db
                                                            │
                                              3-edge_diagnose ──┘ 讀 readings / 寫 diagnosis
```

**2 和 3 必須在同一台機器上** —— 它們通過同一個 SQLite 文件耦合，
SQLite 是本地文件不是網絡服務。1 可以換成現場真實裝置。

改端口要**兩邊同步**：`1-edge_datasource/etc/simulator.conf` 的 `SIM_PORT`
與 `2-edge_collector/etc/collector.json` 裡三處 `iec61850.port`。

## 各模塊詳情

見各自目錄下的 README：
[1-edge_datasource](1-edge_datasource/README.md) ·
[2-edge_collector](2-edge_collector/README.md) ·
[3-edge_diagnose](3-edge_diagnose/README.md)

## 驗收

```bash
bash run.sh status
```

期望：Web 返回 200，`readings`/`diagnosis` 持續增長且大體相等。
用模擬源時三台的預期判別為 T1 `NORMAL` / T2 `REVIEW` / T3 `REVIEW`。

## 現場注意

- 61850 對象引用是**演示命名**，須按廠家 ICD/CID 替換
- 告警閾值只有一級標定過，二三級是 ×2/×4 佔位值，須按 DL/T 722 重新標定
- `poll_interval` 目前 5 s，設計值 15 min(900)
- Web 無鑑權，僅限內網部署
MD

chmod +x "$PKG"/run.sh "$PKG"/*/run.sh

# ── 自檢 ─────────────────────────────────────────────────────────────────────
info "自檢：包內不應殘留構建樹/源碼樹的絕對路徑"
LEAK=$(grep -rIl "/projects/91_transformer_algorithm\|/projects/91/transformer" \
         "$PKG" --exclude-dir=doc 2>/dev/null || true)
[[ -z "$LEAK" ]] || die "以下文件殘留絕對路徑，包無法搬遷：\n$LEAK"

info "自檢：凍結的診斷可執行文件能否運行"
"$PKG/3-edge_diagnose/bin/dga_diagnosis" --help >/dev/null 2>&1 \
    || die "凍結的 dga_diagnosis 無法運行"
# ★--help 過得去不等於參數讀得到★ 真讓它加載一次參數文件
DGA_PARAMS="$PKG/3-edge_diagnose/etc/dga_params.json" \
"$PKG/3-edge_diagnose/bin/dga_diagnosis" --config /dev/null 2>&1 | grep -q "找不到配置文件\|不是合法 JSON" \
    || die "凍結件讀不到參數文件 —— 檢查 shared/params.py 的凍結態路徑"

echo ""
info "打包完成: $PKG  ($(du -sh "$PKG" | cut -f1))"
for d in 1-edge_datasource 2-edge_collector 3-edge_diagnose; do
    printf '    %-14s %s\n' "$d" "$(du -sh "$PKG/$d" | cut -f1)"
done
echo "    cd $PKG && bash 1-edge_datasource/run.sh start && bash run.sh start"
