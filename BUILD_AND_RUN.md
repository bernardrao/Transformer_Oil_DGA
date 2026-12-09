# 編譯、安裝與運行說明

變壓器油中氣體(DGA)在線監測 —— 從源碼到頁面出數的完整步驟。

本文描述的是**當前實際在跑的那一套**,命令逐字取自運行中的系統,不是通用範例。

---

## 0. 倉庫結構(邊緣 / 中心已拆分)

```
algorithm/
├── edge_datasource/    數據模擬   61850 模擬源 + 五協議模擬器
├── edge_collector/     採集服務   C++ 採集主體 + CMake + bootstrap
├── edge_web/           邊緣頁面   web_server.cpp + www/ + 渲染自檢
├── edge_diagnose/      邊緣診斷   pipeline/ + models/(召回優先閘門)
├── center_sink/        中心接收   MQTT broker 配置 + 入庫橋
├── center_diagnose/    中心診斷   融合算法(torch/pgmpy 棧)
├── center_web/         中心頁面   (待實現)
├── shared/             兩側共用   ★不能有第二份★
├── config/             可調參數   dga_params.json
├── scripts/            跨模塊     make_package.sh / setup_run.sh
└── doc/ data/
```

**`edge_web` 目前只是源碼分離,不是獨立進程。** `web_server.cpp` 仍編進採集器
二進制,通過進程內 SharedState 拿實時數據(SSE、`/api/all`)。要拆成獨立服務
得改成從 SQLite 讀,那是數據通路重新設計,不是搬目錄。

**`shared/` 為什麼不能清空:** `ds_evidence.py`、`history_discriminator.py` 是
邊緣和中心**都在 import** 的算法實現。各存一份的話,兩邊一旦分叉不會有任何報錯。
可調**數值**已全部抽到 `config/dga_params.json`,留下的是代碼。

### 兩棵目錄樹,不要混

| 路徑 | 內容 |
|------|------|
| `/projects/91/transformer/algorithm/` | **源碼與文檔** + `third_party/`(依賴**源碼**)。★不含任何編譯產物★ |
| `/projects/91_transformer_algorithm/` | `build/`、`third_party/{install,build}`、`run/`、`dist/` |

右邊那棵樹**全部是生成的**,整個刪掉再按本文重來一遍即可。

★依賴的「源碼」和「編譯產物」是兩個根★(2026-08-03 調整):

| 變量 | 位置 | 內容 |
|---|---|---|
| `IC_TP` / `THIRD_PARTY_DIR` | **源碼樹** `third_party/` | 十份依賴源碼與頭文件 —— 跟著代碼一起搬,換機器不必再下載 |
| `IC_TP_INSTALL` / `THIRD_PARTY_INSTALL_DIR` | 產物樹 `third_party/install/` | 編出來的靜態庫 |
| `IC_TP_BUILD` | 產物樹 `third_party/build/` | 中間構建樹 |

不設這幾個變量時退回舊行為(全在 `$THIRD_PARTY_DIR` 下),老的構建目錄不受影響。

> **openssl 是唯一沒有樹外構建的依賴** —— 它的 `Configure` 就地生成 Makefile、
> 就地編譯(實測 56M 的源碼編完變 72M,多出 763 個 `.o`)。所以 bootstrap 會先把它
> **複製一份到構建樹**再編,源碼樹保持乾淨。其餘依賴都是 cmake/autotools 樹外構建。

---

## 0. 一條命令看全貌 / 起停 / 跑測試

```bash
cd /projects/91/transformer/algorithm
./scripts/stack.sh            # 全貌：8 個服務 + 端口 + ★數據流每一跳是否在漲★ + 頁面自檢
./scripts/stack.sh start      # 按依賴順序拉起（冪等）
./scripts/stack.sh test       # 全部回歸：C++ 純函數 / Python 診斷 / 前端渲染
./scripts/stack.sh stop       # 逆序停止（★不動 DI 库★，那是本機公共服務）
./scripts/stack.sh logs edge-web
```

路徑與 `install.sh` 共用同一組環境變量,不必改腳本:

```bash
IC_OUT=/opt/dga/out ./scripts/stack.sh status          # 換產物樹
IC_DI_USER=center_web IC_DI_PASSWORD=… ./scripts/stack.sh status   # 用只讀賬號查中心庫
```

`status` 第一段就把解析後的 `IC_SRC/IC_OUT/IC_RUN/IC_DB` 打出來並標明邊緣庫在不在
—— ★覆蓋寫錯了必須當場看見★,否則它會去查一個不存在的庫,
"行數沒在漲"和"數據真的停了"在屏幕上長得一模一樣。

★為什麼 status 要看行數而不是只看 PID★：全鏈路最常見的故障形態是
「進程都在、界面不報錯、數據其實沒在流」。2026-07-30 就抓到一個活例子：
採集器在 broker 未就緒時啟動 → 北向靜默中斷（見 TODO）。

---

## 1. 運行時總覽

```
   ①  dga_61850_server :15638          模擬數據(三台 × 16 個量)
              │  IEC 61850 MMS 輪詢
              ▼
   ②  industrial_collector              採集(★不再監聽任何 HTTP 端口★)
              │  寫 readings 表          ├─ 快照 → /run/industrial_collector/snapshot.json
              │                          └─ 控制 ← control.sock
              │                                    ▲ ▼
              │                        ②′ edge_web_server :15680   Web/HMI(獨立進程)
              ▼
        stack.db  (SQLite, WAL)
              │  讀 readings / 寫 diagnosis
              ▼
   ③  snapshot_runner                  診斷(快照閘門)

   ④  MQTT broker                      北向上送 —— **中心側**,邊緣可選
```

**啟動順序不能亂**:②連不上①就沒有數據;③要等②寫出 readings 才有東西可判。
②′ 可以任意時刻起——連不上②時界面如實顯示「採集器未運行」,不會跟著起不來。
★②絕不能依賴②′★(unit 裡不得出現指向 edge-web 的 After/Requires/Wants),否則
Web 崩潰循環會拖住採集 = 新增故障鏈。拆分緣由見 `edge_web/README.md`。

---

## 2. 編譯(一次性,約 20~25 分鐘)

### 2.0 ★每一步都是一個函數：`scripts/install.sh`★

換一台機器時需要的往往只是其中幾步（邊緣機不裝中心那三個服務、只改前端的
機器不必重編 C++），所以編譯與安裝**全部拆成獨立函數**，各自冪等、可單獨跑：

```bash
bash   scripts/install.sh list             # 列出所有步驟
bash   scripts/install.sh all_edge         # 一台邊緣機從零到能跑

bash scripts/install.sh deps_system
bash scripts/install.sh build_collector      # 依赖源码已在源码树里，不联网
bash scripts/install.sh build_datasource
bash scripts/install.sh build_frontend_adv
bash scripts/install.sh setup_run
bash scripts/install.sh install_units edge timers
bash scripts/install.sh enable_units  edge timers
bash scripts/install.sh verify

source scripts/install.sh                  # 只載入函數，什麼都不做
```

三個路徑根全部可覆蓋（★默認值保持本機現狀★，換機器時覆蓋即可）：

```bash
IC_SRC=/opt/dga/src IC_OUT=/opt/dga/out bash scripts/install.sh all_edge
```

下面 2.1~2.4 是這些函數各自在做什麼，手工照著敲也一樣。

### 2.0.5 ★離線編譯：把依賴源碼一起帶過去★

`bootstrap.sh` 每一步都是「文件在就跳過，不在就 wget」。所以只要先把源碼放進
`$IC_TP`(默認 `$IC_SRC/third_party`),整個拉取階段一步都不走網絡 —— 內網機、網絡差的現場機都能編。

```bash
# 【有網、已經編過的那台】打包（約 25 MB）
bash scripts/install.sh vendor_pack
#   → $IC_OUT/dist/third_party-src.tar.gz  (+ .sha256)

# 【目標機】落地，然後照常編
bash scripts/install.sh vendor_unpack /path/to/third_party-src.tar.gz
bash scripts/install.sh build_collector
```

★依賴源碼在**源碼樹** `$IC_SRC/third_party`(= `install.sh` 的 `IC_TP`),
編譯產物全在 `$IC_OUT` 之下 —— 2026-08-03 起 openssl 也是**複製到構建樹**再編的★

**★包裡絕不含 `third_party/install/`★** —— bootstrap 的跳過判據不是「源碼在不在」,
而是**編譯產物在不在**(`[[ ! -f "$TP_INSTALL/openssl/lib/libssl.a" ]]`)。帶上它的話,
目標機會把**打包那台機器**用 gcc-9/本機 glibc 編出來的靜態庫直接鏈進去,
而且**編譯全過、一句警告都沒有**,跑不跑得起來看運氣。所以只帶源碼,讓它自己編那 20 分鐘。
`build/` 只是白佔地方,`install/` 是會**悄悄改變構建結果**的那個。

**怎麼證明它真的不聯網**(光「解包成功」什麼也證明不了):

```bash
mkdir -p /tmp/nowget
printf '#!/bin/sh\necho "★wget 被禁★ $*" >&2; exit 1\n' > /tmp/nowget/wget
chmod +x /tmp/nowget/wget
PATH=/tmp/nowget:$PATH IC_TP_DIR=<解包出來的 third_party> IC_BUILD_DIR=<空目錄> \
  bash edge_collector/scripts/bootstrap.sh
```

2026-08-03 實測:**退出碼 0,wget 攔截器被調用 0 次**,兩個二進制都編出來
(`industrial_collector` 4.2 MB / `edge_web_server` 6.0 MB),`ldd` 只剩
libstdc++/libgcc/libc/libm 這些系統庫。★openssl 那步也過了★ ——
它是 bootstrap 裡唯一**在源碼樹裡就地編譯**的,包裡那份帶著打包機的 Makefile,
靠它自己 `make clean` + 重新 `./config` 恢復,這條實測成立。

> **只有 C++ 這一半是離線的**:`build_frontend_*` 仍然要連 npm registry,
> `deps_node_test` 還要拉 Playwright 的 chromium。要整套離線得另做
> (`npm ci` + 私有 registry 緩存),那是另一件事。
> 另外 `deps_system` 的 `apt-get` 也要源,那不歸這個包管。

### 2.1 採集器

```bash
cd /projects/91/transformer/algorithm/edge_collector

# ★依賴源碼在**源碼樹**★（= install.sh 的 IC_TP，默認 $IC_SRC/third_party）
IC_TP_DIR=/projects/91/transformer/algorithm/third_party \
IC_BUILD_DIR=/projects/91_transformer_algorithm/build \
bash scripts/bootstrap.sh
```

全靜態鏈接,產出的二進制**沒有運行時依賴**。重編加 `--clean`。

那兩個環境變量**不能省**——省掉的話幾百 MB 的第三方庫會落進源碼樹。

產出**兩個**可執行(P3·D 起 Web 已拆獨立進程,但構建仍是一次 `make`):

| 可執行 | 路徑 | 進程 |
|---|---|---|
| 採集器 | `<build>/industrial_collector` | `industrial-collector.service` |
| Web    | `<build>/edge_web/edge_web_server` | `edge-web.service` |

> 前端在 `edge_web/www/`,由 `edge_web/CMakeLists.txt` 打進 **Web** 二進制
> (`edge_collector/CMakeLists.txt` 用 `add_subdirectory` 引入它)。
> 改前端後 `make` 重編的是 `edge_web_server`,**採集器不用動**;
> debug 模式(`web.debug=true`)下改前端連 `make` 都不用。

### 2.2 模擬數據源(獨立的一步,別漏)

```bash
cd /projects/91/transformer/algorithm/edge_datasource

# ★依賴源碼在**源碼樹**★（= install.sh 的 IC_TP，默認 $IC_SRC/third_party）
IC_TP_DIR=/projects/91/transformer/algorithm/third_party \
IC_BUILD_DIR=/projects/91_transformer_algorithm/build \
bash scripts/build.sh
```

### 2.3 中心側前端（Vue，改前端才需要）

```bash
cd /projects/91/transformer/algorithm/center_web/frontend
npm install          # 首次
npm run build        # ★改完前端必須重新構建★ —— Flask 伺服的是 dist/
```

構建產物 `dist/` 約 520K，由 `center-web.service` 直接伺服；
★中心側運行時不需要 Node★，Node 只在構建時用。
改了 `center_web/contract.py`（API 字段契約）之後，還要重新生成前端類型：

```bash
python3 center_web/gen_types.py
```

### 2.4 Python 依賴

邊緣診斷**只需要 numpy**:

```bash
pip3 install numpy --break-system-packages
```

> `center_diagnose/requirements.txt` 裡的 torch / torch-geometric / pgmpy 約
> 2 GB,是**中心側**融合模型才用的,邊緣端不必裝。這台機器上根本沒裝 torch,
> 整套系統照常運行。numpy 是**導入鏈**需要的,判別邏輯本身一行不用。

---

## 3. 創建運行目錄(**編譯不會生成它**)

```bash
cd /projects/91/transformer/algorithm
bash scripts/setup_run.sh
```

建 `run/` 並把 `edge_collector/config/stack.json` 拷過去、改寫四處絕對路徑:

| 配置項 | 指向 |
|--------|------|
| `logging.file` / `cache.db_path` / `dga_db.db_path` | 運行目錄 |
| `runtime.dir` | tmpfs(默認 `/run/industrial_collector`)★兩個進程必須一致★ |
| `web.debug_root` | **`edge_web/www`**(方向與上面相反) |

冪等:已存在則保留,不會蓋掉現場改過的端口。重建加 `--force`。
換位置:`IC_RUN_DIR=/srv/dga/run bash scripts/setup_run.sh`。

★本腳本只管運行目錄,不裝 systemd 單元★ —— 單元歸 `install.sh` 一處所有。

---

## 3.5 安裝 systemd 單元(★13 個單元都在倉庫裡,是模板★)

```bash
bash scripts/install.sh install_units edge timers   # 邊緣機
bash scripts/install.sh enable_units  edge timers
```

單元源文件在 `scripts/systemd/*.service.in`,裡面的 `@SRC@ / @BUILD@ / @RUN@`
在安裝時按當前三個路徑根替換。裝完會**回頭檢查有沒有漏替換的佔位符** ——
漏一個的表現是服務起不來加一句看不懂的報錯,屬於「不看就發現不了」那一類。

分組(一台機器只裝它該裝的):

| 組 | 單元 |
|---|---|
| `edge` | 61850 模擬源 / 採集器 / edge-web / adv-edge-web / 診斷 runner |
| `north` | 結論上送 |
| `center` | MQTT broker / 入庫消費端 / 中心看板 |
| `timers` | 速率判據 + 庫維護兩個定時任務 |

★中心側默認不啟用★:邊緣機裝上 `center-*` 只會得到三個連不上 DI 库 的
服務,日誌裡刷認證失敗 —— 噪聲會淹掉真問題。

### ★DI 库 憑據不在倉庫裡★

`center-sink-consumer` 與 `center-web` 用的是**兩個不同的**最小權限賬號
(前者可寫,後者只讀)。模板裡**一行憑據都沒有**,連佔位符都沒留 ——
留了就會有人填上去然後提交。憑據由 `install_credentials` 落在:

```
/etc/dga/center-sink.env    chmod 600
/etc/dga/center-web.env     chmod 600
```

已存在則不動;不存在則嘗試從**正在跑的單元**裡搶救出來(那可能是這台機器上
口令僅存的一份);都沒有就寫空模板並**大聲說出來**。

★一個服務一個文件,絕不合併★ —— 合成一個文件裡兩組同名變量,systemd 只保留
最後一組,兩個服務會拿到張冠李戴的用戶名+口令。實測過:合併之後 consumer 灌庫
403、center_web 報 "Authentication failed"。

---

## 4. 啟動

### ① 模擬數據源

```bash
cd /projects/91_transformer_algorithm/run
setsid nohup /projects/91_transformer_algorithm/build/dga_61850_server 15638 \
    >> dga61850.log 2>&1 < /dev/null &
```

| 台 | 工況 | 預期判別 |
|----|------|---------|
| T1 | 正常,乙炔恆為 0 | `NORMAL` |
| T2 | 局部放電,氫氣 60→160 + 乙炔可檢出 | `REVIEW` |
| T3 | 過熱,乙烯偏高 + 油溫偏高 | `REVIEW` |

### ② 採集器　＋　②′ Web(兩個進程)

```bash
cd /projects/91_transformer_algorithm/run
# ② 採集器（不監聽任何端口）
setsid nohup /projects/91_transformer_algorithm/build/industrial_collector stack.json \
    >> stack_run.log 2>&1 < /dev/null &
# ②′ Web（讀同一份 stack.json）
setsid nohup /projects/91_transformer_algorithm/build/edge_web/edge_web_server \
    --config stack.json >> stack_web.log 2>&1 < /dev/null &

curl -s -o /dev/null -w "web=%{http_code}\n" http://127.0.0.1:15680/   # 期望 200
ls -l /run/industrial_collector/          # 期望有 snapshot.json 與 control.sock
```

> ★兩個進程必須讀同一份 `stack.json`★——`runtime.dir`(默認
> `/run/industrial_collector`)是它們的會合點,不一致的話 Web 永遠顯示「採集器未運行」。
> 該目錄必須在 **tmpfs**:快照每 5 秒一版,放 SD/eMMC 會把盤寫穿。

> **上面的 `setsid nohup` 起法保留**——沒有 systemd 的系統(精簡發行版、部分容器)就用它。
> **有 systemd 的機器建議走服務**(見下 ②′,開機自啟 + 崩潰自愈)。
> 兩種**二選一,別同時起**,否則會搶 15680 端口。

#### ②″ 托管為 systemd 服務(2026-07 起,有 systemd 時推薦)

裸進程一崩就沒人管,採集停擺 = 全程漏報,與「漏報清零」直接衝突。故有 systemd 時把②托管給它,
**開機自啟 + 崩潰自愈**。

> **沒有 systemd 的系統**:仍按上面 §4② 的 `setsid nohup` 裸進程起;自愈另配
> supervisord / monit / 外部看門狗(或 cron `@reboot` 補開機自啟)。下面的 systemctl 命令
> 不適用,停止見 §7 的裸進程分支。

```bash
# unit：/etc/systemd/system/industrial-collector.service
# 關鍵：Restart=always  RestartSec=3  StartLimitIntervalSec=0（崩潰永遠重試，不因頻繁崩潰被放棄）
#      WorkingDirectory=run/  ExecStart=…/build/industrial_collector stack.json  KillSignal=SIGTERM（優雅停+flush）

systemctl enable --now industrial-collector     # 首次：開機自啟 + 立即啟動
systemctl restart industrial-collector          # 改了 C++ 重編後，用它重啟（不要 setsid）
systemctl status  industrial-collector          # 看狀態 / MainPID
journalctl -u industrial-collector -f           # 看日誌（stdout/err 走 journal，不再是 run/*.log）

# ②′ Web 是**另一個** unit：/etc/systemd/system/edge-web.service
# 關鍵：After=industrial-collector.service（★只此一條、且不能反向★）
#      Restart=on-failure（web.enabled=false 時進程正常退出，用 always 會變成無限重啟循環）
systemctl enable --now edge-web
systemctl restart edge-web                      # 只改了前端/Web 代碼時，只重啟它，採集不受影響
journalctl -u edge-web -f
```

> **改前端(www/**，debug 模式)不必重啟**;改 C++ 或要更新嵌入版 → 重編後
> `systemctl restart industrial-collector`。

> **httplib 線程池已設 64**(`edge_web/src/web_server.cpp` 的 `new_task_queue`)。SSE(`/api/stream`)
> 的 content-provider 阻塞在條件變量上,**每條 SSE 連接獨佔一個工作線程直到斷開**;默認池僅
> `max(8, 核數-1)`,SSE 連接一多就把常規請求(`/api/all`、`/api/sysinfo`、`/api/diagnosis`)
> 餓死 → 經前置隧道(cloudflared)表現為 **502 Bad Gateway**。死連接靠 `write_timeout`(5 s)
> 自動放線程。若前端 502 而本機 `curl 127.0.0.1:15680` 卻正常,先查這裏。

### ③ 診斷

**必須在倉庫根下跑**(用的是 `-m` 模塊路徑,拆分後包路徑變了):

```bash
cd /projects/91/transformer/algorithm
setsid nohup python3 -m edge_diagnose.pipeline.snapshot_runner \
    --db /projects/91_transformer_algorithm/run/stack.db \
    --interval 10 --quiet \
    --retention-days 7 --max-rows-per-device 200000 \
    >> /projects/91_transformer_algorithm/run/runner.log 2>&1 < /dev/null &
```

進度不另存游標:由 `diagnosis` 表裡的 `reading_ts` 表達,重啟自然續判。

---

## 5. 可調參數

**所有要按現場標定的數值都在 `config/dga_params.json`,改它不用動代碼、
也不用重新凍結診斷可執行文件。**

| 段 | 內容 |
|----|------|
| `iec60599.fault_rules` | 三比值判據(6 條,含區間) |
| `iec60599.fault_code_to_bpa` | 故障編碼 → BPA |
| `recall_gate.normal_band` | 五種特徵氣體正常帶 |
| `recall_gate.c2h2_detect` | 乙炔檢出閾值 |
| `ds_evidence.*` | 衝突閾值、電流跳變、溫度趨勢 |
| `history.*` | 採樣率、回看窗口、油溫速率 |

讀取入口只有 `shared/params.py` 一處。現場可用環境變量整套替換:
`DGA_PARAMS=/etc/dga/params.json`。

配置文件缺失、`fault_rules` 為空、`normal_band` 缺任一特徵氣體,**一律直接報錯**,
不靜默退回內置默認值——那會讓「改了配置」和「配置沒讀到」表現完全一樣。

> ★改 `fault_rules` / `normal_band` 直接影響漏報率★ 改後必須跑
> `edge_diagnose/tests/` 回歸。

---

## 6. 驗證

```bash
# 頁面與拆分後的前端資源
for u in / /assets/dga.js /pages/dga.html; do
  curl -s -o /dev/null -w "$u -> %{http_code}\n" http://127.0.0.1:15680$u; done

# 數據與診斷都在漲
python3 - <<'EOF'
import sqlite3
c = sqlite3.connect('/projects/91_transformer_algorithm/run/stack.db')
for t in ('readings', 'diagnosis', 'review_event'):
    print(f'{t:14s}', c.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0])
EOF
```

`readings` 與 `diagnosis` 應**大體相等**且持續增長。`diagnosis` 不動 = ③ 掛了。

### 前端渲染自檢

**接口返回 200 不等於頁面有數**,這條曾經真的漏過去:

```bash
mkdir -p /projects/91_transformer_algorithm/nodeenv
cd /projects/91_transformer_algorithm/nodeenv && npm install jsdom

cd /projects/91/transformer/algorithm/edge_web
NODE_PATH=/projects/91_transformer_algorithm/nodeenv/node_modules \
    node test/web_render_check.js
```

啟動順序 / 召回安全 / HMI 結構回歸(`test/` 已自帶 `package.json`,鎖定 jsdom):

```bash
cd /projects/91/transformer/algorithm/edge_web/test
npm install        # 首次；之後直接 npm test
npm test           # boot_order_check.js —— app.js 優先、SSE、DGA 召回安全、禁用態…
```

**中心側用的是 Playwright,不是 jsdom**(邊緣側是 Alpine,jsdom 夠用):

```bash
cd /projects/91/transformer/algorithm/center_web/test
npm install && npx playwright install chromium   # 首次
npm test                                          # render_check.js
python3 ../test/contract_check.py                 # 字段契約 + 作用域 400
```

★中心側不能用 jsdom★:Vue/Vite 產出 ESM 模組腳本,jsdom **不執行 `type="module"`**
(實測 `ERR_VM_DYNAMIC_IMPORT_CALLBACK_MISSING`)。
★也不要用系統 Chrome★:本機 headless 截圖會協議報錯,必須用 Playwright 自帶的 chromium。

> 上面兩套都可以直接 `./scripts/stack.sh test` 一起跑。

### 診斷回歸

```bash
cd /projects/91/transformer/algorithm
python3 edge_diagnose/tests/test_purge_retention.py
python3 edge_diagnose/tests/test_real_dga_cases.py
```

---

## 7. 停止

```bash
# 採集器②：
#   systemd 部署 → 直接 kill 沒用（Restart=always 會 3 秒拉回），用 systemctl：
systemctl stop industrial-collector             # 真正停（要徹底不啟：再 systemctl disable）
#   裸進程部署 → 按 pgrep 停：
#   for p in $(pgrep -f "build/industrial_collector"); do kill $p; done

# Web ②′：獨立進程，單獨停（停它不影響採集，這正是拆分的意義）
systemctl stop edge-web
#   裸進程部署：for p in $(pgrep -f "edge_web/edge_web_server"); do kill $p; done

# ① 數據源、③ 診斷始終是裸進程，按 pgrep 停
for p in $(pgrep -f "edge_diagnose.pipeline.snapshot_runner"); do kill $p; done
for p in $(pgrep -f "build/dga_61850_server");     do kill $p; done
```

> 別用 `pkill -f`。它會把**執行這條命令的 shell 自己**也匹配掉。
> systemd 部署下別對採集器用 `kill`:會被立刻重啟,你會以為「殺不死」——那台請用 `systemctl stop`。

---

## 8. 改了代碼之後

| 改了什麼 | 要做什麼 |
|---------|---------|
| `edge_web/www/**`(debug 模式) | **什麼都不用做**,Ctrl+Shift+R |
| `edge_web/www/**`(要進生產包) | `cd <build> && make` → `systemctl restart edge-web` |
| `edge_collector/src/**` | `cd <build> && make` → `systemctl restart industrial-collector` |
| `edge_web/src/**`、`edge_web/www/**`(生產) | `cd <build> && make` → `systemctl restart edge-web`　★採集器不用重啟★ |
| `include/snapshot_ipc.h`(邊↔Web 契約) | 兩個都重編、兩個都重啟 |
| `edge_diagnose/**`、`shared/**` | 重啟 ③ |
| `config/dga_params.json` | 重啟 ③(生產包連重編都不用) |
| `run/stack.json` | `systemctl restart industrial-collector`(即重啟 ②) |

> 表中 `systemctl restart industrial-collector` 是 systemd 部署的說法;**裸進程部署**等價於
> 「§7 pgrep 停採集器 → §4② setsid 重起」。

前端資源由 `edge_web/scripts/gen_web.py` **遞歸掃描**打包,新增文件不用登記。
白名單後綴、單文件 2 MB 上限,被跳過的會在構建日誌裡列出。

---

## 9. 端口

| 端口 | 用途 | 改哪裏 |
|------|------|--------|
| **15638** | 模擬數據源 | 啟動參數 + `stack.json` **三處** |
| **15680** | Web(★由 `edge_web_server` 監聽,採集器 0 個監聽端口★) | `stack.json` 的 `web.port`;改完重啟 **edge-web** |
| **15631** | MQTT(中心側) | `stack.json` + 中心側 broker |
| **15690** | 中心 Web(`center-web.service`,★只讀★) | 環境變量 `CENTER_WEB_PORT`;見 `center_web/README.md` |
| **8123** | DI 库 HTTP(中心側) | `center-web.service` / `center-sink-consumer.service` 的 `DI_URL` |
| (無端口) | 邊↔Web 控制通道 = Unix 套接字 `/run/industrial_collector/control.sock` | `stack.json` 的 `runtime.dir`,★兩個進程必須一致★ |

15638 在 `stack.json` 裡出現**三次**(三台變壓器各一份)。只改一兩處的表現是
「有的變壓器有數、有的沒數」,看著像設備故障:

```bash
sed -i 's/"port": 15638/"port": 新端口/g' /projects/91_transformer_algorithm/run/stack.json
```

長期生效要同時改源碼樹模板 `edge_collector/config/stack.json`。

---

## 10. 打實施包

```bash
cd /projects/91/transformer/algorithm
bash scripts/make_package.sh
# → /projects/91_transformer_algorithm/dist/dga-edge  (約 34 MB)
```

需要 PyInstaller:`pip3 install pyinstaller --break-system-packages`

```
dga-edge/
├── 1-edge_datasource/   模擬源(+ 五協議模擬器)
├── 2-edge_collector/    採集 + Web
├── 3-edge_diagnose/     凍結的判別可執行文件 + dga_params.json
├── data/                ★2 與 3 共用的 stack.db★
└── run.sh               採集+診斷一起起停
```

```bash
bash 1-edge_datasource/run.sh start     # 接真實裝置時跳過
bash run.sh start                       # 採集 + 診斷
bash run.sh status
```

目標機只需 `python3`。**不需要 pip 裝任何東西**——numpy 已凍結進去。

### 四條約束

**① 打包前必須先 `make`。** 實施包走內嵌前端(`debug:false`),`web.debug_root`
指向源碼樹,目標機上不存在。打包腳本會比對時間戳,前端更新則拒絕打包。

**② 包內不能殘留絕對路徑。** 打包最後會 grep 整個包。需要絕對路徑的地方
(SQLite)由 `run.sh` 首次啟動時按落腳位置計算。

**③ 2 和 3 必須同機。** 通過同一個 SQLite 文件耦合,SQLite 是本地文件不是網絡
服務。共用庫在 `data/`。各帶一個 `run/` 會生成**兩個庫**,診斷在空庫上空轉且
不報錯——表現為「頁面一直沒有診斷結論」。

**④ 參數文件必須隨包。** 凍結後 `params.py` 在可執行文件同級的 `etc/` 找
`dga_params.json`。漏了它診斷一啟動就 `FileNotFoundError`——**源碼跑得好好的,
包裡跑不了**。打包自檢會真讓它加載一次,`--help` 過得去不算數。

### 驗收

在**另一個路徑**下驗,不要原地測:

```bash
cp -r /projects/91_transformer_algorithm/dist/dga-edge /tmp/relocate-test/
cd /tmp/relocate-test/dga-edge
bash 1-edge_datasource/run.sh start && bash run.sh start && bash run.sh status
```

期望:Web 200,計數持續增長,T1 `NORMAL` / T2 `REVIEW` / T3 `REVIEW`。

---

## 需要注意的邊界

- **61850 對象引用是演示命名**,須按廠家 ICD/CID 替換
- **告警閾值只有一級標定過**,二三級是 ×2/×4 佔位值,須按 DL/T 722 標定
- **`poll_interval` 目前 5 s**,設計值 15 min(900)
- **Web 無鑑權**,僅限內網
- **北向送達無憑據** —— 見 `TODO.md` 的 A 階段。邊緣目前無法確認數據是否已到
  中心,按保留期刪除有丟數風險
