# 文件说明（全系统）

> 本文说明**每个目录/文件是干什么的**，以及改它要注意什么。
> 配套文档：`README.md`(总览) `BUILD_AND_RUN.md`(构建部署) `TODO.md`(待办与已完成决策)
> `ALERT_CODES.md`(报警码表·边↔中心契约) `center_sink/README.md`(中心消费端)
> `DIAGNOSIS.md`(★诊断逻辑总说明：五层各判什么、判不出来时说什么、
> 哪些标定过哪些没有、改一个数会牵动什么★)。 

## 全局数据流

```
 现场装置                边缘 (edge_*)                          中心 (center_*)
┌────────┐   六协议    ┌───────────────────────────┐   MQTT    ┌──────────────────┐
│Modbus  │──────────▶ │ industrial_collector (C++) │ ────────▶ │ history_consumer │
│IEC104  │            │  采集→报警评估→双写         │  QoS1     │        ↓          │
│IEC61850│            │   ├─ cache_ring(北向环)     │ history   │   DI 库      │
│OPC UA  │            │   └─ readings (诊断输入)    │           │  center.readings │
│DLT645/8│            │  + edge_web (:15680 HMI)   │           │  + current_state │
└────────┘            └───────────────────────────┘           └────────┬─────────┘
                              │ readings                          只读 SELECT │
                              │                              ┌─────────▼─────────┐
                              │                              │ center_web(:15690)│
                              │                              │ 总览/SOE/工单(只读)│
                              │                              └───────────────────┘
                              ▼
                       edge_diagnose (Python)
                        诊断 → diagnosis / review_event
```

**两套路径根**（易混，务必分清）：
- 源码：`/projects/91/transformer/algorithm/`（本仓）+ `third_party/`（依赖**源码**，随代码一起搬，换机器不必联网下载）
- 构建与运行：`/projects/91_transformer_algorithm/`（下划线）→ `build/`(二进制) `third_party/{install,build}`(依赖的**编译产物**) `run/`(cwd、stack.db、stack.json、日志)
- ★源码树里一个编译产物都不落★：变量 `IC_TP`(源码) / `IC_TP_INSTALL`(静态库) / `IC_TP_BUILD`(中间树) 分开，见 BUILD_AND_RUN.md

---

## edge_collector — 边缘采集器（C++，主程序）

编译产物 `industrial_collector` 是**单文件零动态依赖**二进制（含静态 SQLite），
由 systemd `industrial-collector.service` 托管（开机自启 + 崩溃永远重试）。
★P3·D 起 `edge_web` 已是**独立进程/独立可执行文件** `edge_web_server`★——
采集器二进制里不再有任何 HTTP 服务器（连 httplib/openssl 都不链了）。
构建仍是一次 `make`（`edge_collector/CMakeLists.txt` 用 `add_subdirectory` 引入
`edge_web/CMakeLists.txt`，复用同一套三方 imported target）。

| 文件 | 说明 |
|---|---|
| `CMakeLists.txt` | 构建定义；`add_subdirectory(../edge_web)` 产出第二个可执行；注册各纯函数测试目标(EXCLUDE_FROM_ALL) |
| `include/snapshot_ipc.h` | ★采集器↔Web 契约★：运行时目录/快照与套接字路径、存活判据 `collectorAlive`、控制协议编解码。**全纯函数**，放采集器侧由 edge_web 反向 include（依赖方向不能反） |
| `include/shared_state.h` | `SharedState`（原在 `web_server.h`）：测点/统计/日志环/配置 + `push_cv_` |
| `src/state_snapshot.cpp` | `stateToJson`（＝原 `buildAllJson`）+ 快照写线程：原子写(tmp+rename)、200ms 合并限流、5s 心跳写、退出时删快照 |
| `src/control_server.cpp` | Unix 套接字服务端：`config_get/config_set/config_patch/control` |
| `test/config_roundtrip_test.cpp` | ★stack.json 往返回归★：守住"保存配置不会静默丢 `dga_db`/`alert_limits`/变压器身份"——丢了＝`readings` 停写＝无声漏报（详见 TODO P3 与 edge_web/README.md） |
| `src/main.cpp` | 入口 + 各协议采集循环(`runSingleLoop`/DLT 总线循环)；每轮：读点→报警评估(`evalAlertMasks`)→发布+缓存→写 readings |
| `src/config.cpp` `include/config.h` | `stack.json` 解析；`AppConfig` 各段(mqtt/devices/web/logging/cache/dga_db/**alerts**)；`alert_limits` 覆盖 + 未识别键告警 |
| `include/types.h` | `DataPoint`/`Quality`/`TransformerId`/`nowIso()`(用 `gmtime_r`，曾修过跨线程撕裂漏报) |
| **协议采集器** | 每个 = `.h` + `.cpp`，统一 `readAll()` 接口 |
| `modbus_collector.*` | Modbus TCP/RTU |
| `iec104_collector.*` | IEC 60870-5-104；★断链即全 BAD★(`linkAlive_` + 新鲜度)，修过"断链供陈旧 GOOD"漏报 |
| `include/iec104_quality.h` | 上者的**纯函数判据** `iec104DecideQuality`：链路活+命中+本轮刷新 才可能 GOOD |
| `iec61850_collector.*` | IEC 61850 MMS；现网走轮询(实时读，无缓存)；报告模式是存根，未订阅则自动退回轮询(`reportsActive_`) |
| `opcua_collector.*` | OPC UA |
| `dlt645_collector.*` `dlt698_collector.*` | DL/T 645 / 698 电表总线（一端点多表，同线程顺序轮询） |
| `io_transport.*` | 串口/TCP 传输层（协议采集器共用） |
| `src/mqtt_publisher.cpp` `include/mqtt_publisher.h` | 北向发布：实时 `/batch`(best-effort) + **`/history` 可靠续传**(按块等 PUBACK、连续前缀推进 `send_cursor`)；断连自动补送 |
| `src/data_cache.cpp` `include/data_cache.h` | `cache_ring` 环形缓存(store-and-forward)：定长多列、`slot=seq%max_rows` 就地覆写、文件大小恒定 |
| `include/cache_schema.h` | cache_ring 列的**核心种子 + 校验基线**；★运行期列权威是 `meta.cache_columns` 不是本文件★；`CACHE_SCHEMA_VERSION=3` |
| `include/alert_codes.h` | **装置级报警**：32 位事件码注册表 + 纯函数评估器 `evaluateAlerts`；阈值默认=前端那套 |
| `src/dga_writer.cpp` `include/dga_writer.h` | 写 `readings`(诊断输入宽表)；★五气缺一即整条丢，绝不补 0★；事件感知节流 |
| `include/dga_throttle.h` | readings 节流**纯函数** `dgaShouldWrite`：首条/15min 心跳/乙炔出现/越 deadband 才写(fail-open) |
| `config/stack.json` | 运行配置**模板**（真正生效的是 `run/stack.json`，改配置两边都要改） |
| `config/config.json` `config/transformer_dga.json` | 旧/示例配置 |
| `scripts/db_maintenance.py` | SQLite 韧性维护：integrity_check → `VACUUM INTO` 压缩快照 → 校验 → 轮转(留 7 份)；由 `dga-db-maintenance.timer` 每日 03:30 跑 |
| `test/*.cpp` | 纯函数回归(无网络/无 DB)：`iec104_quality_test` `dga_throttle_test` `alert_codes_test` `dlt_frame_test` |
| `test/alert_limits_dump.cpp` | 把编译期默认与生效阈值吐成 JSON（走真正的序列化器，不另列字段清单），供 `test_threshold_consistency.py` 对账 |
| `test/TESTING.md` | 测试说明 |

### ★两张表是有意冗余，别删任何一个★
| 表 | 写入方 | 消费方 | 生命周期 |
|---|---|---|---|
| `cache_ring` | C++ `DataCache` | 北向 MQTT 续传 | 环覆盖，`max_rows=3000000`(≈2 月，**≥1 月是硬 SLA**) |
| `readings` | C++ `DgaWriter` | **仅** Python 诊断 | Python `--retention-days` 删除 |
> Web 两张都不读（它用进程内 SharedState + SSE）。

---

## edge_web — 边缘 HMI 网页（:15680）

★已进程分离（P3·D，2026-07-28）★：独立可执行 `edge_web_server` + systemd
`edge-web.service`。数据源全在进程外：实时数据读采集器写的**快照文件**（inotify
唤醒，SSE 实时性零退化）、配置与启停走 **Unix 套接字**、诊断结论**只读** SQLite。
拆分动机与完整设计见 **[edge_web/README.md](edge_web/README.md)**。
（以下为历史描述，保留以便对照）~~`web_server.cpp` 编进采集器二进制，靠进程内~~
`SharedState` 拿实时数据（拆独立进程的设计见 TODO P3·D）。
**调试模式从磁盘实况伺服 `www/`：改前端只需刷浏览器，不必重编。**

| 文件 | 说明 |
|---|---|
| `src/web_server.cpp` `include/web_server.h` | httplib 服务：`/api/all` `/api/stream`(SSE) `/api/config/full` `/api/control` 等；★线程池 64★(SSE 每连接占一线程，默认池会被饿死导致 502) |
| `src/main.cpp` | ★Web 进程入口★：读同一份 stack.json → 起 WebServer → 等信号；日志单独一份(`*_web.log`)，不与采集器抢 rotating sink |
| `src/snapshot_reader.cpp` `include/snapshot_reader.h` | 读快照 + inotify(★盯目录 IN_MOVED_TO，不盯文件★) + 存活注入/降级视图 |
| `src/control_client.cpp` `include/control_client.h` | 控制套接字客户端；采集器不在时返回明确原因，★绝不静默成功★ |
| `CMakeLists.txt` | `edge_web_server` 目标 + `snapshot_ipc_test`；由 edge_collector `add_subdirectory` 引入 |
| `test/snapshot_ipc_test.cpp` | 契约纯函数回归 41 条：路径/存活判据/协议往返/★陈旧快照不当当前值★ |
| `scripts/gen_web.py` | 把 `www/**` 打进 `web_assets_gen.h`（自动发现，加删文件无需改表） |
| `www/index.html` | 外壳；viewport 固定 `width=1200`（**已禁用手机响应式，只做 PC**） |
| `www/assets/app.js` | 路由/懒加载/`defineStore`/`switchTab` 等基础设施 |
| `www/assets/alpine.js` | Alpine.js（vendored，离线可用） |
| `www/assets/style.css` `dga.css` | 全局样式 / DGA 与 HMI 风格（`--app-w:1200px`，已删所有 @media） |
| `www/assets/dga.js` | 油中气体页：`ALARM_RULES`/`GAS_LEVELS` 阈值、`severityOf`(★-1无数据/-2无阈值 都不算正常★)、诊断结论显示 |
| `www/assets/config.js` `trend.js` `device-modal.js` | 配置页 / 趋势 / 设备弹窗 |
| `www/pages/*.html` | 各子页（懒加载片段）：`dga` `stats`(系统信息+采集控制) `config` `logs` + 两个 modal |
| `test/boot_order_check.js` `web_render_check.js` | 前端回归（jsdom）；`package.json` 固化 jsdom 版本 |
> ★`dga.js` 的召回安全显示逻辑(severityOf 等)已锁定，勿改★；阈值是占位，须现场标定。

---

## edge_diagnose — 边缘诊断流水线（Python）

读 `readings` → 出 `diagnosis` / `review_event`（与 C++ **按表分离**写入，无并发冲突）。

| 文件 | 说明 |
|---|---|
| `models/recall_first_triage.py` | **召回优先分诊闸门**（快照版），"漏报清零"的阈值调整 |
| `models/recall_first_scheme.py` | 召回优先完整方案(两级)：阈值闸门 + 历史趋势判别 + D-S 证据分型 |
| `pipeline/storage.py` | 存储层 DAO；★与 C++ `dga_writer.cpp` 的 readings 建表是**两份手写副本**，改一处必须改另一处★ |
| `pipeline/snapshot_runner.py` | 常驻任务：对新到读数跑快照闸门（C++ 直写 readings 后，这一步没人做了才加的） |
| `pipeline/service.py` | 业务服务层：两种判别节拍 + 结果查询（对模型的薄封装，不含诊断逻辑） |
| `pipeline/result_uploader.py` | **结论北向上送**：`diagnosis`/`review_event` → MQTT → 中心。整块等 PUBACK 才推进游标(连续前缀，同 C++ `doReplay`)；游标存 `upload_cursor` 表 |
| `pipeline/diagnosis_main.py` | 独立入口（供 PyInstaller 冻结成单可执行文件交付） |
| `tests/` | 2321 条真实 DGA 数据验证、真实案例、保留期清理等回归 |
| `tests/test_threshold_consistency.py` | ★四份 `alert_limits` 对账★：alert_codes.h 默认 / 两份 stack.json / **dga.js**。前三份走配置、第四份★编进 edge_web 二进制且不读配置★——漂了的表现是同一个值 :15680 与 :15681 画两种颜色。C++ 侧的值由 `alert_limits_dump` 吐出，★不在 Python 里重写合并语义★ |

---

## standards — 国标条文与取值策略（★2026-08-07 新增★）

详见 [standards/README.md](standards/README.md)。刻意分成三层，**分层本身就是规矩**：

| 文件 | 说明 |
|---|---|
| `source/dlt722-2014.json` | DL/T 722-2014 原文（表2 投运前 / 表3 运行中注意值 / 表4 绝对产气速率 / 9.3.2 相对产气速率 / 9.3.3b 乙炔首检 / 10.2.3.1 CO2·CO），2026-08-07 对照标准原文 PDF 逐格核过 |
| `source/dlt596-1996.json` | DL/T 596-1996 变压器油质量标准，★只抄了「水分」一行★（其余项本系统不采，抄了会让人以为已经在判） |
| `custom_limit_policy.json` | ★本项目自己的取值策略，一个原文数都没有★；两条非权威规则自带 `authoritative:false` |
| `resolver.py` | 铭牌(`voltage_kv`+`op_state`) → 该台的 warn/alarm。★只动这两个数，不动 op、不动 danger★ |
| `__init__.py` | 使其可 `from standards import resolver` |

★为什么非拆不可★：混在一起的话「调策略」与「标准改版」会互相污染，最后没人说得清
某个数是标准写的还是我们定的 —— 而「这个数有没有出处」是这个系统里最要紧的元信息。

## shared — 边/中心共用算法

| 文件 | 说明 |
|---|---|
| `params.py` | **可调参数唯一读取入口**（阈值/判据表统一进 `config/dga_params.json`，改参数不改代码） |
| `iec60599_table.py` | IEC 60599 三比值法判据表（有出处的真实数值；**6 条＝Table 1 全部**，含 NS 通配符故非 3×3×3 网格。★"27 格只填 7 格"是旧文档的错误说法，已订正★；实测 29.1% 落 `None`＝方法自身覆盖上限） |
| `iec60599_table.py` 与 `../config/dga_params.json` | ★没有搬进 standards/★ 它们挂在已锁定的诊断路径上，搬动要连带跑召回回归 |
| `rate_rules.py` | 气体增长**速率**判据（纯函数，零依赖）。四个窗口三种量：`daily`/`monthly` 是浓度增长率 ppm，`relative_monthly` 是 **相对产气速率 %/月**（总烃 >10），`absolute_gas` 是 **绝对产气速率 mL/天**（总烃 >6、乙炔 >0.1，★唯一按台算、要铭牌油量★）。两条都出自 DL/T 722-2014。★每条"不判"闸门都是防漏报★；`TOTAL_HC_PARTS` 是总烃的第三份定义，与 `alerts.py::_THC_PARTS`、`alert_codes.h` 必须一致（回归里有对账断言） |
| `ds_evidence.py` | D-S 证据理论多源证据合成 |
| `history_discriminator.py` | 历史趋势判别（15min×多年 气+温 历史下的漏报兜底） |
| `../config/dga_params.json` | ★三比值等诊断参数；改动需回归，**报警阈值不在这里**（那在 stack.json 的 alert_limits）★ |

---

## edge_datasource — 协议模拟器（联调用，非生产）

`simulators/{modbus,iec104,opcua,dlt}_sim.py` + `run_all.py`；
`src/dga_61850_server.c` 等 = IEC 61850 服务器示例(含 .icd 模型)。**这里没有 MQTT broker**。

| 文件 | 说明 |
|---|---|
| `src/dga_61850_server.c` | 三台变压器 × 16 个量的 61850 服务端（运行时动态建模，本机没 Java 跑不了 genmodel）。**两套场景**由 `DGA_SCENARIO` 选：`tour`(默认，逐级跨阈值、SET+CLEAR 都有) / `steady`(20 秒锯齿，★SOE 去抖那组实测数字的夹具，掩码几乎恒定★)。`DGA_DUMP_SEC=N` = **只算不发**，把 N 个仿真秒打成 CSV 后退出，不开端口 —— 格式正好是 `alert_fixture_dump` 吃的那种 |
| `tests/test_demo_scenario.py` | ★"演示装完是个空页面"这条的回归★ 掩码按**类别**编码，所以「数字在动」≠「掩码在动」≠「有 SOE 事件」。跑真模拟源 + 真评估器(采集器自己的 `evaluateAlerts`)，Python **只做** SOE 去抖那一层；三样一个都不复制。还钉了"台阶 <25s 会静默吃掉 CLEAR 而 SET 一次不少"这条方向安全 |

★场景写在单元模板的 `Environment=` 里，不是靠 `all_demo` 临时 export★ ——
否则单独跑一次 `install_units` 就把场景静默换回去，而页面空了不报错。
默认台阶 600 秒由 `IC_DGA_TOUR_STEP_SEC` 覆盖，**必须 > 25 秒**（poll 5s × HOLD 5）。

---

## center_sink — 中心侧消费入库

| 文件 | 说明 |
|---|---|
| `di/schema.sql` | `center.readings`/`diagnosis`/`review_event`(均 ReplacingMergeTree，★按业务键去重★、TTL 3 年) + 两个视图：`alert_events`(报警 SOE) `open_reviews`(未关闭工单) |
| `di/schema_current.sql` | 「当前状态」表 `current_state`/`current_diagnosis`（每台一行）+ 物化视图 + 回填。★加列必须 DROP 再 CREATE 视图★ |
| `di/schema_waveform.sql` | 局放(含噪声)`pd_features` 与振动 `vib_features` **特征值**长表（`subsystem`+`channel_no`）。★中心只收计算值，原始波形留边缘★ |
| `di/migrate_v4_reserved.sql` | 给**已部署**的库补 v4 预留列 + 重建物化视图 + 回填。建表语句是 `IF NOT EXISTS`，光跑 schema.sql 线上一列都不会多 |
| `ingest/history_consumer.py` | 订阅**三个**主题(history/diagnosis/review_event) → 归一 → 按表分组灌 DI 库；★persist-then-ack(落库后才 PUBACK) + 持久会话 + 背压★；`--selftest` 10/10。★`NUMERIC_COLS` 漏一个点名 = 中心静默丢弃★ |
| `ingest/bridge_map.json` | device_id → (公司/站/变压器) 映射 |
| `ingest/collector_bridge.py` | **旧的**可选路径：MQTT `/batch` → SQLite readings（喂诊断用，不是本归档路径） |
| `mqtt/` | 测试用 mosquitto broker(docker)：`mosquitto.conf` 已改 **persistence true + 队列不限**；`Dockerfile.mqtt` 把 conf 烤进镜像 |
| `README.md` | 中心侧联调/生产化说明 |

---

## center_diagnose / center_web

- `center_diagnose/models/`：`bayesian_network.py` `gnn_model.py` `transformer_model.py` `fusion.py`
  —— ★全是占位：先验/CPD/图结构未标定，权重随机初始化未训练★（见 TODO P2）。
### center_web — 中心侧 Web（:15690，★只读★）

Vue 3 + Element Plus（Vite 静态构建，Flask 托管）。**运行时不需要 Node**。
设计、三条硬约束、四主题、选型论证见 **[center_web/README.md](center_web/README.md)**。

★结构：一页一个后端文件★，`app.py` 用 pkgutil 自动发现注册 ——
**加一页 = 加 `api/<名字>.py` + `pages/<名字>/index.vue` + NAV 一行，`app.py` 不用改**。

| 文件 | 说明 |
|---|---|
| `common/db.py` | DI 库 只读访问；★三条硬规矩写在文件头★：**不许扫历史表**（判据：读取行数随台数增长而非随历史长度）、**必须收 company 作用域**、**不按 `run_ts`/`event_ts`/`edge_id` 排序**（前两个是本地时间字符串，后者是每边缘各自的序列，多边缘不可比） |
| `common/scope.py` | `scope_company()`：★没有作用域直接 400★，不是"默认不过滤" |
| `common/route.py` | `@api`：`QueryError`→**503**（★绝不返空数据装作正常★）、`ValueError`→400 |
| `api/overview.py` | 总览页：汇总卡片/站点/变压器列表，全部走 `current_state`（每台一行） |
| `api/alerts.py` | 报警 SOE：★本模块唯一随历史增长的查询★，内联窗口+1h 引子+不加 FINAL；不下钻单台时窗口上限 72h |
| `api/reviews.py` | 复检工单（只读）；★排序用 `ingest_ts` 不用 `edge_id`★ |
| `api/transformer.py` | 单台详情/趋势；作用域来自 URL 路径，**不走 `scope_company()`** |
| `api/meta.py` | 健康检查、公司列表；同上，是作用域规则的另一个合法例外（★只有这两个★） |
| `contract.py` | ★API 字段契约，唯一真源★ —— 手写 TS 类型**防不住前后端契约漂移**（`warn_only` 写成 `warn`，页面静默显 `—`，TypeScript 抓不到） |
| `gen_types.py` | 由契约生成 `frontend/src/lib/types.gen.ts`；`--check` 供 CI 校验一致性 |
| `app.py` | 注册蓝图 + 托管静态 + gzip/缓存头。★不含任何 SQL★ |
| `frontend/src/lib/api.ts` | ★所有取数唯一出口★：强制带作用域、错误显形 |
| `frontend/src/lib/display.ts` | ★召回红线★：无结论→"暂无结论"（绝不"正常"）、alarm 优先、缺失→"—"（绝不补 0） |
| `frontend/src/theme.css` | OpenBridge 6.1 四主题令牌 + Element Plus 变量映射；★必须挂 `:root[data-theme]`★，写 `:root` 会被 EP 的 `html.dark` 静默盖掉 |
| `frontend/src/router.ts` | 文件路由（`import.meta.glob`，不用插件——插件会被上游大版本拖住） |
| `test/render_check.js` | 渲染回归（Playwright + 自带 chromium）：★接口全 200 不等于页面能看★。断言 [A]–[G] 是**规格**，换框架只改钩子（`window.__test__`） |
| `test/contract_check.py` | 字段契约 + 每个作用域端点的 400 校验 |

★工单只读★：没有关单按钮，闭环在边缘（见 TODO「复检工单的闭环流程」）。

---

## adv_edge_web — 边缘"高级版"页面（Vue3+Flask，:15681，★已接线★）

边缘端最终分**基础版**（`edge_web/`，:15680，C++ 单静态二进制）与**高级版**（本目录，
:15681，Vue 3 + Element Plus + Flask，★构建期用 Node、运行时不用★）。
页面参照现场南网监测屏的 8 项导航；工程结构照搬 center_web（一页一后端 + 契约层 + 四主题）。

★局放/振动/负荷三页刻意返回"声明式不可用"★（`{available:false, reason}`），
不是空数组 —— 空数组会把「未接入」「断链」「后端挂了」渲染成同一个样子。

| 文件 | 说明 |
|---|---|
| `UI_REFERENCE.md` | ★页面形态的唯一持久记录★：参照现场南网监测屏（照片只在会话里）。页面清单 + **数据缺口表**（局放/振动一个点位都没有）+ 竖屏布局约束 + 局放/振动存储设计 + 「加一个标量点要改哪 8 处」+ 综合评分的报警遮蔽陷阱 |
| `README.md` | 与基础版的分工、已落实的纪律、与 center_web 的三处实质差异 |
| `app.py` | Flask :15681，托管 dist/，★不含任何 SQL★ |
| `contract.py` / `gen_types.py` | 字段契约唯一真源 → 前端 types.gen.ts。★bool 与 num 分开声明★ |
| `common/db.py` | 只读 SQLite（`mode=ro`，WAL）；三条硬约束写在文件头 |
| `common/points.py` | 当前值/趋势的共用查询。★倒序 LIMIT 早停、按窗口聚合，绝不整环扫★ + `unavailable()` |
| `common/scope.py` | 作用域 = device。★不认识的 device 必须 400★（与中心的 company 纪律方向相反） |
| `common/route.py` | 统一异常出口：QueryError→503、ValueError→400 |
| `api/*.py` | 一页一个（home/gas/pd/core/load/oil/vib/system/meta），pkgutil 自动注册 |
| `frontend/src/pages/*` | 一页一个 Vue；`App.vue` 是竖屏外壳（胶囊导航 + 铭牌底栏） |
| `test/contract_check.py` | 字段契约 + 未知 device 400 + pd/vib/load 声明式不可用 |
| `test/render_check.js` | Playwright，★1080×1920 竖屏视口★，[A]–[H] 八组断言 |
| `www/` | 旧 Alpine 前端，**已无人引用**，留作对照 |

---

## 其它

| 路径 | 说明 |
|---|---|
| `scripts/stack.sh` | ★全流程总控★ status(全貌)/start/stop/test/adopt；status 看的是**每一跳行数在不在涨**，不只是 PID。路径与 install.sh 共用 `IC_SRC/IC_OUT/IC_RUN/IC_DB/IC_CH_*`，status 第一段就把解析结果打出来 |
| `scripts/install.sh` | ★编译与安装的函数库★ 含 `vendor_pack/vendor_unpack`（把第三方依赖源码带到没网的机器；★包里绝不含 `third_party/install/`★，带上它目标机会跳过编译直接链外来静态库） 每一步一个函数、各自幂等，可 `source` 只加载不执行；`list` 列出全部。三个路径根 `IC_SRC/IC_OUT/IC_RUN` 可覆盖 |
| `scripts/setup_run.sh` | 只准备运行目录 + 改写 stack.json 的四处绝对路径（★不装单元★，那归 install.sh） |
| `scripts/systemd/*.in` | ★全部 13 个 systemd 单元的模板★ `@SRC@/@BUILD@/@RUN@` 安装时替换。★凭据一行都没有★，由 `/etc/dga/*.env`(600) 提供 |
| `scripts/make_dga_csv.py` | 生成 `dga_2321.csv`（原始 2321 条 + 12 行测试夹具），可重复、可审阅 |
| `scripts/make_package.sh` | 打交付包 |
| `.gitignore` | ★"什么随代码走"这件事有两份定义，必须对齐★ 一份是这里，一份是 `install.sh` 的 `_VENDOR_EXCLUDE`（vendor_pack 打包用）。漂了的表现是"打包能编、clone 下来编不了"。另外排除了 openssl 那 775 个**就地编译产物**（生成汇编/configdata.pm/opensslconf.h，全钉死本机架构）—— 见下条 |
| `doc/` | 任务 2.2 的验证/部署 .docx、漏报归因 csv、参考图。★现场设备实拍(`*.jpg`)不进仓库★，界面参照价值已落进 `adv_edge_web/README.md` 的文字 |
| `data/` | 样例/测试数据（`dga_2321.xlsx` 是 2321 条真实标注样本的**原件**，测试脚本读它） |
| `dga_2321.csv` | 上面那份的 CSV 导出 + 补充夹具。★以 `补充-` 开头的行是造的★，按原始数据集算基线的脚本必须先剔掉它们，否则 `test_dga_2321.py` 那套数字对不上 |

## systemd 服务一览（本机）

| 服务 | 作用 |
|---|---|
| `industrial-collector.service` | 采集器 + Web(:15680)；开机自启、崩溃永远重试 |
| `dga-db-maintenance.timer/.service` | 每日 03:30 跑 `db_maintenance.py` |
| `dga-rate-baseline.timer/.service` | 每 6 小时跑速率判据：留存前日零时基线 + 日/月窗比对，命中开复检单 |
| `center-sink-broker.service` | MQTT broker 容器 `ic_mqtt`(:15631)；★依赖 snap 版 docker★，挂持久卷 |
| `center-sink-consumer.service` | 消费端(三个主题)；崩溃自愈，配合 persist-then-ack 不丢数据 |
| `dga-61850-source.service` | 模拟数据源 :15638（★2026-07-30 新建★，此前是裸 nohup，重启即断链） |
| `edge-diagnose-runner.service` | 诊断闸门 snapshot_runner（★2026-07-30 新建★，同上） |
| `edge-result-uploader.service` | 边缘结论上送(diagnosis/review_event)；断点续传，崩溃自愈 |
| `edge-web.service` | 边缘 Web(:15680) 独立进程；`Restart=on-failure`（★不是 always★：`web.enabled=false` 时进程正常退出，always 会无限重启） |
| `center-web.service` | 中心 Web(:15690)；只读账号 `center_web`(仅 SELECT ON center.*)；崩溃自愈 |

## 改动前必读的几条铁律

1. **漏报清零优先**，误报可接受；`dga.js` 的召回安全逻辑与 `dga_params.json` 三比值参数勿动。
2. **只增不改**：`cache_schema.h` 的 `CORE_POINTS` 与 `alert_codes.h` 的位注册表——重排/复用位会让旧行被错位解码 = 静默漏报。
3. **加列要同时加进 `insertSql_` 的 bind 列表**（只加 CREATE = 该列永远 NULL）。
4. **双写副本**：readings 建表在 C++ 与 Python 各一份，必须同步改。
5. **北向可恢复性 ≥1 个月**是硬生产指标（`cache_ring.max_rows` 别调小）。
