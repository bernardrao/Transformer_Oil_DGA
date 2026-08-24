# Industrial Collector v1.5.0

> 工业数据采集程序：六协议 → MQTT
>
> ★P3·D（2026-07-28）起 Web 已拆为独立进程 `edge_web_server`★ —— 本二进制里
> 不再有任何 HTTP 服务器。理由与设计见 [`../edge_web/README.md`](../edge_web/README.md)。
> 面向嵌入式 Linux / Ubuntu 18，全静态链接，**零运行时依赖**

---

## 支持协议

| 协议 | 标准 | 典型场景 | 默认端口 |
|------|------|---------|---------|
| **Modbus TCP** | IEC 60870 | PLC、变频器、仪表 | 502 |
| **IEC 60870-5-104** | IEC 60870 | 电力 RTU、变电站 | 2404 |
| **IEC 61850 MMS** | IEC 61850 | 智能变电站、保护装置 | 102 |
| **OPC UA** | IEC 62541 | 现代 PLC、SCADA 服务器 | 4840 |
| **DL/T 645-2007** | DL/T 645 | 单相/三相电表（RS485 总线 / TCP 网关） | — |
| **DL/T 698.45** | DL/T 698 | 智能电表（RS485 总线 / TCP 网关） | — |

**混合协议**：单进程可同时采集多种协议；DLT645/DLT698 采用"总线模型"
（一条总线一个线程，挂载多块表），支持串口直连与 TCP 网关两种接线方式。

---

## 主要特性

| 功能 | 说明 |
|------|------|
| **零依赖部署** | 全静态链接（libmodbus / paho / libiec61850 / open62541 / sqlite3 / OpenSSL 均以 `.a` 编入） |
| **自动重连** | 所有协议按 `reconnect_interval_sec` 无限重连，断线不中断其他设备 |
| **Web 管理** | AdminLTE 风格三页 SPA：实时监控 / 配置管理 / 系统日志。★由**另一个进程** `edge_web_server` 提供★，本进程只写快照文件 + 开控制套接字 |
| **SSE 实时推送** | 监控页通过 `GET /api/stream` SSE 长连接接收推送，设备数据更新后即时到达，无轮询开销 |
| **配置 CRUD** | Web UI 完整增删改设备 & 采集点，`POST /api/config/full` 保存到 JSON |
| **HTTPS** | 静态 OpenSSL 1.1.1w，`bash scripts/gen_cert.sh` 生成自签证书，证书无效自动回退 HTTP |
| **Debug 前端** | `--debug` 或 `web.debug:true`，从磁盘 `web/` 实时伺服，改前端无需重编 |
| **本地缓存** | SQLite 批量写入（16 条/次 或 2s 定时提交，I/O 减少 10x），MQTT 离线期间持续写入 |
| **断点续传** | 收到指令后按游标/时间段回放缓存，支持掉线保存断点 |
| **glibc 兼容** | `src/compat.c` 提供 `strlcpy` / `__isoc23_strtol` 等符号，可在 Ubuntu 20（glibc 2.31）直接编译 |

---

## 快速开始（Ubuntu 18.04）

```bash
# 1. 解压
tar xzf industrial_collector-v1.5.0.tgz && cd industrial_collector

# 2. 一键编译（首次约 20~25 分钟，下载并静态编译所有依赖）
bash scripts/bootstrap.sh

# 3. 配置（修改设备 IP、选择协议）
nano config/config.json

# 4. 运行
./build/industrial_collector config/config.json

# 5. 浏览器打开 Web 管理界面（Admin 风格）
#    http://<设备IP>:8080
```

---

## 变压器 DGA 演示 / 实施

上面是采集器**自身**的通用流程。用于变压器油中气体（DGA）监测时，还要配上模拟
数据源、诊断进程和演示配置——这三件事有各自的脚本，不必手工拼。

完整步骤见 **[../BUILD_AND_RUN.md](../BUILD_AND_RUN.md)**（编译、启动顺序、
端口、排障），这里只列各脚本的分工：

| 脚本 | 做什么 | 什么时候用 |
|------|--------|-----------|
| `scripts/bootstrap.sh` | 编译依赖 + 采集器 | 首次，或改了 C++ |
| `../edge_datasource/scripts/build.sh` | 编译 DGA 模拟数据源 | 首次（**bootstrap 不含它**） |
| `../scripts/setup_run.sh` | 建运行目录 + 落地配置 | 开发机上跑演示 |
| `../scripts/make_package.sh` | 打自包含实施包 | 要拿到现场时 |

### 开发机上跑起来

```bash
bash ../scripts/setup_run.sh
```

`run/` 目录和里面的 `stack.json` **不是编译产物**，`bootstrap.sh` 不会创建它们
——换台机器直接去启动会卡在"找不到 stack.json"。这个脚本负责建目录，并把
`edge_collector/config/stack.json` 拷过去、改写其中四处绝对路径指向本机：

| 配置项 | 指向 |
|--------|------|
| `logging.file` / `cache.db_path` / `dga_db.db_path` | 运行目录 |
| `runtime.dir` | tmpfs（默认 `/run/industrial_collector`）★采集器与 edge_web 必须一致★ |
| `web.debug_root` | **`edge_web/www/`**（方向与上面相反） |

最后一项方向相反，所以不建议用 `sed` 手改。运行目录可换：
`IC_RUN_DIR=/srv/dga/run bash ../scripts/setup_run.sh`。

脚本幂等：`stack.json` 已存在时保留不动，不会盖掉现场改过的端口和对象引用；
确实要重建才加 `--force`。

### 打实施包

```bash
bash ../scripts/make_package.sh
# → <build 树>/dist/dga-edge  （约 34 MB）
```

需要 PyInstaller（诊断要冻结成可执行文件）：
`pip3 install pyinstaller --break-system-packages`

包分成三个模块，各自带 `bin/`、`etc/`、`run.sh`（`start|stop|status`）和 README：

```
dga-edge/
├── 1-edge_datasource/   数据模拟   dga_61850_server + docker 验证环境
├── 2-edge_collector/   采集服务   采集 + Web
├── 3-edge_diagnose/   边缘诊断   冻结的判别可执行文件
├── data/          ★2 与 3 共用的 stack.db 与日志★
└── run.sh         采集+诊断一起起停
```

整个目录拷到目标机**任意位置**，然后：

```bash
bash 1-edge_datasource/run.sh start     # 接真实装置时跳过
bash run.sh start                 # 采集 + 诊断
```

目标机只需 `python3`（run.sh 用它读写 JSON 配置）。**不需要 pip 装任何东西**
——采集器与模拟源全静态链接，诊断是冻结可执行文件，numpy 已打进去。

**四条必须遵守的约束**（改打包脚本前先看）：

1. **打包前必须先 `make`。** 实施包走**内嵌前端**（`debug:false`），因为 debug
   模式的 `web.debug_root` 指向源码树，目标机上不存在。`make_package.sh` 会比对
   前端源码与二进制的时间戳，前端更新则拒绝打包——否则装到现场是旧界面，且很难
   察觉。
2. **包内不能残留绝对路径。** 打包最后会 grep 整个包，发现指回构建树/源码树的
   路径就直接失败。需要绝对路径的地方（SQLite）一律由 `run.sh` 首次启动时按实际
   落脚位置计算；已存在的配置保留不动，不会冲掉现场改过的端口和对象引用。
3. **模块 2 和 3 必须放在同一台机器上。** 它们通过**同一个 SQLite 文件**耦合
   （采集写 `readings`，诊断读 `readings` 写 `diagnosis`），SQLite 是本地文件不是
   网络服务。共用的库统一放在 `data/`。若让各模块各带一个 `run/`，两边会生成
   **两个不同的库**，诊断在空库上空转且不报错——表现为"页面一直没有诊断结论"。
4. **改端口要两边同步。** `1-edge_datasource/etc/simulator.conf` 的 `SIM_PORT` 与
   `2-edge_collector/etc/collector.json` 里**三处** `iec61850.port`（三台变压器各一份）。

### 诊断的可执行化

`edge_diagnose/pipeline/diagnosis_main.py` 是给 PyInstaller 用的入口：读 JSON 配置，然后调用
现有的 `snapshot_runner` 循环。**判别逻辑没有重写**，规则仍然只有一份
（`edge_diagnose/models/recall_first_triage.py`）；开发机上 `python3 -m edge_diagnose.pipeline.snapshot_runner`
照旧可用。

冻结时排除了 torch / torch-geometric / pgmpy，只带 numpy，所以是 26 MB 而不是 2 GB。

现场要调的东西全部进 `3-edge_diagnose/etc/diagnosis.json`（库路径、轮询间隔、留存
天数、行数上限），不再靠命令行参数。

> 验收要在**另一个路径**下做，不要原地测——原地跑通会掩盖硬编码路径。期望：
> Web 返回 200，`readings`/`diagnosis` 持续增长，三台判别为
> T1 `NORMAL` / T2 `REVIEW` / T3 `REVIEW`。

---

## 项目结构

```
industrial_collector/
├── CMakeLists.txt
├── TODO.md                          功能清单（全部已交付）
├── config/
│   ├── config.json                  完整配置示例（六协议混合）
│   ├── transformer_dga.json         DGA 混协议示例（61850+104+Modbus）
│   └── stack.json                   DGA 演示配置（全 61850，三台×16点）
├── include/
│   ├── types.h                      公共数据结构（六协议点定义）
│   ├── config.h                     配置结构体 + appConfigTo/FromJsonString
│   ├── data_cache.h                 SQLite 缓存接口
│   ├── mqtt_publisher.h             MQTT 发布 + 缓存 + 断点续传
│   ├── shared_state.h               SharedState（测点/统计/日志环/配置）
│   ├── snapshot_ipc.h               ★边↔Web 契约★（路径/存活判据/控制协议，纯函数）
│   ├── state_snapshot.h             快照写线程（出向通道）
│   ├── control_server.h             Unix 套接字服务端（入向通道）
│   ├── io_transport.h               ITransport（串口 / TCP）
│   ├── modbus_collector.h
│   ├── iec104_collector.h
│   ├── iec61850_collector.h
│   ├── opcua_collector.h
│   ├── dlt645_collector.h
│   └── dlt698_collector.h
├── src/
│   ├── main.cpp                     多设备线程调度、信号处理
│   ├── config.cpp                   加载/保存/内存序列化配置
│   ├── data_cache.cpp               SQLite WAL 缓存（批量写入 / prune）
│   ├── mqtt_publisher.cpp           连接 + 缓存写入 + 回放线程
│   ├── state_snapshot.cpp           stateToJson（＝原 buildAllJson）+ 原子写快照
│   ├── control_server.cpp           config_get/config_set/config_patch/control
│   ├── compat.c                     glibc 2.31 兼容符号（strlcpy / __isoc23_strtol）
│   ├── modbus_collector.cpp
│   ├── iec104_collector.cpp
│   ├── iec61850_collector.cpp
│   ├── opcua_collector.cpp
│   ├── dlt645_collector.cpp
│   ├── dlt698_collector.cpp
│   └── io_transport.cpp
├── (前端与 web_server.cpp 都在 ../edge_web/，且已是独立进程/独立可执行)
├── scripts/
