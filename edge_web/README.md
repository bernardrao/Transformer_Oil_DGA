# edge_web — 边缘 Web 管理界面（独立进程）

> P3 · D 已落地（2026-07-27）。此前 `web_server.cpp` 虽在本目录，却是**编进采集器
> 二进制**的 —— 源码分离，不是进程分离。现在是真的两个进程、两个可执行文件。

| | 进程 | 可执行 | 职责 |
|---|---|---|---|
| 采集侧 | `industrial-collector.service` | `industrial_collector` | 采集 / 缓存 / 北向；**不再监听任何 HTTP 端口** |
| 展示侧 | `edge-web.service` | `edge_web_server` | HTTP + 前端 + 只读查询 |

---

## 为什么要拆（TODO 里那句"想清楚值不值"的答案）

TODO 原来的结论是"除了目录没完全对齐之外没有实际问题"。**这个结论漏了一条，而且
是与本项目最高目标（零漏报）直接相关的一条：**

**httplib 跑在采集器进程里，任何一个 Web 处理函数出问题就会把采集一起带走。**
不是假想 —— 之前踩过的 502 就是 SSE 连接吃满线程池、Web 负载与采集线程抢同一个
进程的资源。`Restart=always` 只能缩短这个数据空洞，消除不了它。

采集中断 = 数据空洞 = 潜在漏报通道。展示功能挂掉只该丢界面，不该丢数据。

**推论：这件事没有"折中版本"。** 崩溃隔离只有进程边界能给，线程池调参、异常
包裹、看门狗都换不来。所以它是个二选一的决定，值得先写下来再动 700 行代码。

代价（如实记）：多一个进程；实时性要靠下面的快照通道自己保住；配置写入和
start/pause/stop 要跨进程。

---

## 关键设计决策：实时数据从哪来

TODO 原来假设"改读 `readings` 表，代价是 SSE 退化成轮询"。**查过库之后这条路是死的**，
而且死因比"延迟退化"更硬：

```
readings 表结构：(company_id, station_id, transformer_id, ts,
                  h2, ch4, c2h6, c2h4, c2h2, oil_temp, core_current, clamp_current)
```

1. **没有 `device_id` 这一列**。它按变压器三级身份建的主键，非变压器设备
   （电表、其它 modbus/104 装置）**根本不进这张表**。监控页是按 device 分组显示
   全部设备的 —— 少一半设备。
2. **只有 8 个量**。缺 co / co2 / o2 / n2 / total_hc / micro_water / gas_content /
   oil_level，前端 DGA 页要的它给不全。
3. **没有 quality / unit / description**。前端靠 `quality` 上色（这是"坏质量绝不当
   正常"在显示层的落点），表里没有。
4. **节流**。`dgaShouldWrite` 是事件感知节流，平稳工况下 15 分钟才写一行 —— 拿它当
   实时源，界面会停在 15 分钟前。

`cache_ring` 好一些（16 个规范列 + 双掩码 + extra + 每轮都写），但仍然缺 quality
字符串 / unit / description / `device_stats`，而且**日志根本不在库里**（`log_ring`
是纯内存的 500 条环）。

**结论：`/api/all` 的内容无法用任何一张表复原。** 所以不走库。

### 走的方案：快照文件出、Unix 套接字进

```
                     ┌─────────────────────────┐
   采集线程 ──push──> │  industrial_collector   │
                     │  SharedState (内存)      │
                     └───┬─────────────────▲───┘
        原子写 (tmp+rename)│                 │ 控制/配置（低频）
                         ▼                 │
        /run/industrial_collector/snapshot.json    control.sock
                         │                 ▲
                     inotify│                 │
                     ┌───▼─────────────────┴───┐
                     │     edge_web_server     │ ──HTTP──> 浏览器
                     └─────────────────────────┘
```

**出向（高频、实时）：快照文件。** 采集器每次 `push_seq_` 跳变就把
`stateToJson()`（就是原来的 `buildAllJson`，整体搬过去的同一段代码）原子写到
tmpfs：写临时文件 → `rename()`。读侧永远看到完整的一版，绝不会读到半截 JSON。
Web 用 inotify 监听目录的 `IN_MOVED_TO`，**SSE 的即时性一点没退化**——采集器
写完的下一毫秒 Web 就醒。而且不用设计任何协议：文件里就是原来 `/api/all` 的响应体。

- **放 tmpfs**（默认 `/run/industrial_collector`，systemd `RuntimeDirectory=`）。
  ★不能放 SD 卡/eMMC★：每 5 秒一次写、一天 1.7 万次，边缘盘会被写穿。
- 写入做了合并限流（`min_interval_ms`，默认 200ms）。设备多的时候不至于让快照写
  变成新的热点。
- 采集器**不解析**它，Web 解析它 —— 单向，没有回路。

**入向（低频、写操作）：Unix 域套接字** `control.sock`，一次连接一个 JSON 请求、
一行 JSON 响应。只有三个动词：

| 动词 | 对应 HTTP | 说明 |
|---|---|---|
| `config_get` | `GET /api/config`、`GET /api/config/full` | 取采集器**内存里**的活配置（不是读文件，避免与热改漂移） |
| `config_set` | `POST /api/config/full`、`PUT /api/config` | 采集器改内存 + `saveConfig()` 落盘 |
| `control` | `POST /api/control` | start / pause / stop |

权限就是文件权限（0660，root）。**不开 TCP**，跨主机访问不了，也就没有新的网络面。

为什么不选"采集器留一个内部小 HTTP、Web 当反向代理"：那样 httplib 和线程池还留在
采集器里，正是我们要拆掉的那部分暴露面 —— 拆了个寂寞。

---

## 依赖方向（这条搞反就白拆了）

```
edge-web.service:            After=industrial-collector.service   ← 只有这一条
industrial-collector.service: 不得出现任何指向 edge-web 的 After/Requires/Wants
```

★采集器绝不能依赖 Web★。如果 Web 崩溃重启循环能拖住或拖垮采集器，那就是**新增**了
一条故障链，而不是消除了一条 —— 拆分的全部意义反过来了。

用 `After=` 而不是 `Requires=`：采集器没起来时 Web 照常启动，页面显示"采集器未运行"
（快照文件不存在 / 套接字连不上时的降级路径，已实现），而不是跟着一起起不来。

`StartLimitIntervalSec` 必须写在 `[Unit]` 段（写 `[Service]` 里 systemd 不认，踩过）。

## 端口交接

同一次改动里：采集器不再 `listen()`，`edge_web_server` 开始 `listen()`。
两边同时绑会有一个失败，而且**可能是静默的**（原来 listen 失败只打一行 error log）。
现在采集器侧的 WebServer 已整个删除，不存在"忘了关"的可能。

两个进程**读同一份 `stack.json`**：`web.port/bind/tls_*/debug*` 由 Web 进程用，
采集器侧只用 `runtime.dir`。改 Web 端口要重启 Web 进程（配置里也如实回了 `restart`）。

## 前端资源

`WEB_ASSETS[]` / `gen_web.py` / debug 模式磁盘伺服**整套跟到新进程**，
`IC_WEB_SOURCE_DIR` 现在指向 `edge_web/www`。★debug 模式下改前端仍然不用重编任何
东西★ —— 这是有意保住的既有能力，拆分不能把它弄丢。

## 那个"第二处 diagnosis 查询点"

`web_server.cpp` 里注释标过的第二处 `diagnosis`/`review_event` 查询点跟着搬到了
Web 进程。**依旧只 SELECT，绝不写** —— 多进程共用 `stack.db` 的并发前提是
"写入方按表分离"（C++ 写 cache_ring/readings、Python 写 diagnosis/review_event/
upload_cursor），Web 进程只读不写，不参与这个划分。

打开方式仍是 `SQLITE_OPEN_READWRITE`：库是 WAL，只读打开也要对 `-wal`/`-shm` 有写
权限，用 `READONLY` 会失败或读到陈旧数据。★这里"读写打开"是 WAL 的要求，不是写意图★。

合并规则（OPEN 复检单优先于最新 diagnosis）一字未动 —— 那是召回优先在显示层的落点。

---

## 组成

| 路径 | 作用 |
|---|---|
| `src/main.cpp` | Web 进程入口：读 stack.json → 起 WebServer → 等信号 |
| `src/web_server.cpp` | HTTP 路由；数据源＝快照文件 + 控制套接字 + 只读 SQLite |
| `include/snapshot_reader.h` `src/snapshot_reader.cpp` | 快照读取 + inotify 监听 + 存活注入/降级 |
| `include/control_client.h` `src/control_client.cpp` | Unix 套接字客户端（四个动词） |
| `www/**` | 前端（`gen_web.py` 打包进 Web 二进制） |
| `CMakeLists.txt` | 由 `edge_collector/CMakeLists.txt` `add_subdirectory` 引入 |
| `test/snapshot_ipc_test.cpp` | 契约 + 降级路径回归（41 条，`make snapshot_ipc_test`） |

采集器侧对应新增：

| 路径 | 作用 |
|---|---|
| `edge_collector/include/snapshot_ipc.h` | ★契约★：路径、存活判据、协议编解码，**全是纯函数**。放采集器侧、由 edge_web 反向 include —— 依赖方向不能反 |
| `edge_collector/include/shared_state.h` | `SharedState` 从 `web_server.h` 搬来（它本来就是采集器的状态） |
| `edge_collector/{include,src}/state_snapshot.*` | 快照写线程；`stateToJson` 就是原 `buildAllJson` |
| `edge_collector/{include,src}/control_server.*` | 套接字服务端 |

## 跑起来

```bash
cd /projects/91_transformer_algorithm/build && make -j8 industrial_collector edge_web_server
systemctl restart industrial-collector && systemctl restart edge-web
curl -s localhost:8080/api/all | head -c 200
```

## ★拆分过程中挖出来的一个无声漏报通道（与拆分无关，但必须记）★

联调时发现 `/api/diagnosis` 突然返回"未配置 dga_db"，追下去是个**早就存在**的坑：

`config.cpp` 的 `appConfigToJson` **漏写了三处只在解析侧被认的字段** ——
`dga_db`、`alert_limits`、以及设备条目里的 `company_id/station_id/transformer_id`。
后果不是"少个字段"，而是：

> 在 Web 上点一次「保存配置」（`PUT /api/config` 或 `POST /api/config/full`，两者
> 都会 `saveConfig`）→ 这三处从 `stack.json` 里被**静默抹掉**，没有任何报错 →
> 下次采集器重启，`dga_db.enabled` 回到默认 `false`、变压器身份为空 →
> **`DgaWriter` 不再往 `readings` 落任何一行** → 诊断流水线断粮。
>
> 而此时：采集正常、北向正常、`cache_ring` 正常、界面全绿、日志无异常。
> ★一条完全无声的漏报通道★，触发条件只是"运维在页面上改了个轮询周期"。

已修（序列化补齐三处）+ 已加回归 `test/config_roundtrip_test.cpp`（20 条断言，
`make config_roundtrip_test`），并对整个 `config.cpp` 做了"解析侧键 vs 序列化侧键"
的全量比对，现已无差集。

**这个修复带来的一个副作用，得知道：`alert_limits` 现在会被"物化"进 `stack.json`。**
修之前它压根不出现在文件里，阈值默认值来自 `alert_codes.h`；修之后**第一次保存配置**
就把当时的默认值整块写进文件。于是：日后有人在代码里收紧某条默认阈值，**所有存过一次
配置的现场都不会跟着变** —— 文件里那份会一直盖住新默认值，而且没有任何提示。

这是有意选的一边（写在文件里、看得见、能现场改 > 藏在代码里），但它把"默认值"的含义
变了。★升级时若动了 `alert_codes.h` 的默认阈值，必须同时检查现场 `stack.json` 里有没有
物化过的 `alert_limits`★——否则就是"以为收紧了其实没有"，与上面那个坑同一族。

**留下的规矩：`AppConfig` 新增字段时，解析与序列化必须成对改，并在往返测试里加断言。**
`op` 串尤其要注意 —— `parseAlertOp` 认的是 `">="/">"/"<="`，写出去必须是同一套；
写成 `"ge"/"gt"/"le"` 就会让 `oil_level` 的 `<=`（低为坏）方向在一次保存后翻掉，
等于油位低到底也不报警。

## 排障顺序
1. `ls -l /run/industrial_collector/` —— 没有 `snapshot.json` = 采集器没起来或
   `runtime.dir` 不一致。
2. `curl localhost:8080/api/status` 里 `collector_alive` 为 false = 快照太旧
   （超过 `stale_after_s`）或套接字连不上。
3. 配置改不了 / 控制按钮无效 = 套接字权限或路径问题，看 Web 进程日志的
   `[control]` 行。
