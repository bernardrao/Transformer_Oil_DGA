# center_sink — 中心侧消费入库

边缘（industrial_collector）经 MQTT 北向上送，本模块消费入 ClickHouse。

三条北向流都已打通：

| 主题 | 内容 | 落表 |
|---|---|---|
| `{prefix}/history` | 采集数据（含报警双掩码） | `center.readings` + `center.alert_events`(视图) |
| `{prefix}/diagnosis` | 诊断结论 | `center.diagnosis` |
| `{prefix}/review_event` | 复检工单事件流(OPEN/ACK) | `center.review_event` + `center.open_reviews`(视图) |

后两条由边缘 `edge_diagnose/pipeline/result_uploader.py` 上送（systemd:
`edge-result-uploader.service`）。

## 组成

| 路径 | 作用 |
|---|---|
| `clickhouse/schema.sql` | 建库表 + 两个视图（ReplacingMergeTree 按业务键去重；窗口函数 diff 出报警 SOE） |
| `clickhouse/schema_current.sql` | 「当前状态」每台一行的表 + 物化视图 + 回填（总览页的地基） |
| `clickhouse/schema_waveform.sql` | 局放(含噪声)/振动的**特征值**长表。★中心只收计算值，原始波形留边缘★ |
| `clickhouse/migrate_v4_reserved.sql` | 给**已部署**的库补 v4 预留列 + ★重建物化视图★ + 回填 |
| `ingest/history_consumer.py` | 订阅**三个**主题 → 抽列/归一 → 按目标表分组批量灌 ClickHouse。★`NUMERIC_COLS` 漏一个点名 = 中心静默丢弃（值只留 points_raw，独立列恒 NULL，零报错）★ |
| `ingest/bridge_map.json` | device_id → (公司/站/变压器) 映射（consumer 与旧 collector_bridge 共用） |
| `mqtt/` | 测试用 mosquitto broker（docker）+ 各协议模拟器 |
| `ingest/collector_bridge.py` | **旧的**可选路径：MQTT `/batch` → SQLite readings（喂诊断，非本归档路径） |

## 跑起来（本机联调）

```bash
# 1) 建 schema（default 用户密码见环境；21.8 窗口函数需实验开关，schema.sql 顶已 SET）
clickhouse-client --password "$CH_PW" --multiquery < center_sink/clickhouse/schema.sql
clickhouse-client --password "$CH_PW" --multiquery < center_sink/clickhouse/schema_current.sql
clickhouse-client --password "$CH_PW" --multiquery < center_sink/clickhouse/schema_waveform.sql

# 1b) ★已有库★才需要：上面三个文件的建表都是 `IF NOT EXISTS`，对已存在的表是空操作，
#     光跑它们线上**一列都不会多**。补列 + 重建物化视图走迁移脚本：
clickhouse-client --password "$CH_PW" --multiquery < center_sink/clickhouse/migrate_v4_reserved.sql

# 2) 起 MQTT broker（测试用；★persistence=false，突发会丢，仅联调★）
docker run -d --name ic_mqtt -p 127.0.0.1:15631:1883 docker_mqtt:latest

# 3) 起消费端（★先订阅，再让采集器排空★，否则 persistence=false 会丢未订阅时的消息）
CLICKHOUSE_PASSWORD="$CH_PW" MQTT_BROKER=127.0.0.1 MQTT_PORT=15631 \
  python3 center_sink/ingest/history_consumer.py --config center_sink/ingest/bridge_map.json

# 4) 采集器（另起）连同一 broker；离线期缓存的 backlog 会自动排空到消费端
#    纯函数离线自测（无需 broker/CH）：
python3 center_sink/ingest/history_consumer.py --selftest
```

连接参数走环境变量：`MQTT_BROKER` `MQTT_PORT`、`CLICKHOUSE_URL`(默认 http://localhost:8123)
`CLICKHOUSE_USER`(default) `CLICKHOUSE_PASSWORD` `CLICKHOUSE_DB`(center)。

## 结论上送的两条关键约束

1. **★未上送的结论一行都不删★**（`storage.py::purge` 规则4）。边缘保留期默认只有 7 天，
   中心断网超过它、若照常按时间删，结论就在"还没送出去"的状态下被永久删除，**没有任何报错**。
   故删除条件加了 `id <= upload_cursor`。区分两种状态：游标为 `None`＝**从未配置上送**
   （保持原行为，否则没接中心的现场会永不清理、磁盘涨死）；`0`＝已配置但一条没送成功
   → 一行都不能删。
2. **★review_event 排在 diagnosis 前面上送★**（`UPLOAD_TABLES` 的顺序）。复检单是**未关闭的
   告警工单**（一台一次故障才两行），diagnosis 是每条读数一行、积压可达几十万。若大表在先，
   一次长断网后工单会被压在几十万条结论后面 —— 告警送达被数据搬运饿死。实测印证：改序前
   跑满 60s 复检单仍是 0 条，改序后立即送达。

## 查复检工单 / 报警 SOE 事件

```sql
-- 未关闭的复检工单（与边缘 open_review_queue 同语义）
SELECT * FROM center.open_reviews;
```
> `open_reviews` 用 `argMax(..., edge_id)` 取每个 item 的最新事件——★不按 event_ts 排序★，
> 因为它是 Python 写的**本地时间字符串**（`reading_ts` 才是 C++ 的 UTC），跨时区/夏令时不可靠；
> `edge_id` 是自增单调的，可靠。

## 查报警 SOE 事件

```sql
-- 需带实验开关（或在 default profile 全局开）
SET allow_experimental_window_functions = 1;
SELECT transformer_id, ts, prev_warn, event_warn, prev_alarm, event_alarm
FROM center.alert_events ORDER BY transformer_id, ts;
```
掩码位定义见根 `ALERT_CODES.md`。SET（进报警）与 CLEAR（回落）都出现；持续报警只出一条。

> **★复位保持（去抖）：`SOE_HOLD_SAMPLES = 5`★**（2026-08-13）
> 视图 diff 的不是原始掩码，而是**最近 5 拍的按位或**（`groupBitOr` 开窗）：
> 置位当拍立即透出（★进入报警一拍都不延迟★），复位要连续 5 拍都不再置位才认账。
> 目的是压掉"稳态贴阈"造成的刷屏（实测 T2 6 小时 2159 → 2 条，全量 135,430 → 33）。
> ★`groupBitOr` 不能换成 `max`★：`max(2, 16777216)` 会把 bit1 悄悄吞掉。
> 同一份逻辑在 `center_web/api/alerts.py` 还有一份（页面用），
> 两处必须一起改 —— `center_web/test/soe_debounce_check.py` 逐行对账。

> ⚠️ **上面这个视图只用于人工排查，★别拿去做页面查询★**：它把 `lagInFrame` 算在**全表**上，
> 加 `WHERE ts > …` 也挡不住全表扫（实测 275,819 行 / 140 ms @ 仅 3 台，且随历史线性增长）。
> 页面侧的正确写法见 `center_web/api/alerts.py`（窗口内联、先切时间再开窗）。

## 写库节奏（2026-07-28 运维定的口径）

**规则：每秒写一次，单批不超过 50 万行；超了就该加机器。**

三个旋钮全部可用环境变量覆盖（原先写死在函数签名里，没有任何开关）：

| 环境变量 | 默认 | 作用 |
|---|---|---|
| `SINK_FLUSH_MS` | `1000` | 定时器节奏＝**主节奏**，每秒 flush 一次 |
| `SINK_BATCH_MAX` | `500000` | 单批**上限**，不是常规触发点。一秒内攒满就立刻插并打印★加机器★告警 |
| `SINK_MAX_INFLIGHT` | `500000` | 在途窗口。★必须 ≥ 上限，否则上限形同虚设★ |

### ★上限的真正约束是在途窗口，不是 batch★

persist-then-ack 的背压：未 ack 的 QoS1 消息占住在途窗口，窗口满了 broker 就停发，
所以 **`buf` 的上限是 `max_inflight`，不是 `batch`**。原来 `max_inflight=500`，
把 `batch` 设成 50 万也永远够不着 —— 规则等于没设。这个坑踩过一次（broker 端默认
20，吞吐锁死在 40 行/s 且无报错）。

为此把 **broker 的 `max_inflight_messages` 改成 `0`（无上限）**：在途上限原本由
broker 与消费端两处共同决定、取小者生效，是个天然会忘一处的结构。改成 0 之后
**只剩消费端一个旋钮**。兜底没变（persistence=true + 队列无上限 + 不 ack 不推进）。

### 现网实测与一处**没能验证**的地方（如实记）

- 改前：5.6 秒一批 / 6.14 行；改后同样约 5.5 秒一批 —— **当前 3 台的规模下这条规则
  根本不 binding**：数据每 5s 才来一拨，`flush()` 遇空 buf 直接返回，写库频率由数据
  到达速率决定（≤1 次/秒是上限，不是下限）。规则要到高流量才起作用。
- **★没能在高流量下验证★**：想用「南向 `cmd/replay` 指令 + 调低 `replay_rate_ms`」
  灌一波量，结果撞上"cache 配置热更新是假的"（见 TODO）——`replay_rate_ms` 改不动，
  重放始终 20 行/秒。所以 **50 万行上限与满批告警这条路径目前只有代码、没有实测**。
- 顺带一个被推翻的猜测：原以为 flush 从 500ms 放慢到 1000ms 会让断网重放变慢一倍
  （边缘是整块等 PUBACK 才推进）。A/B 实测 **19 vs 20 行/秒，无差别** —— 瓶颈是边缘
  的 `replay_rate_ms=50`（有意限速），不是 flush 节奏。**这条规则不带排空变慢的代价。**

### 量级参考（实测压缩后 15 字节/行）

| 台数 | 行/天 | 3 年累计 | 3 年磁盘 |
|---|---|---|---|
| 3000（5s 轮询） | 5184 万 | 567 亿 | 0.77 TiB |
| 10000（5s 轮询） | 1.73 亿 | 1892 亿 | 2.58 TiB |

★存储不是瓶颈★。真正的瓶颈是**总览页别扫历史表**——见 TODO 的 center_web 一节。

## ★broker 配置的三个坑（都踩过，默认值全是错的）★

`mosquitto.conf` 里三条都**不是可选优化，是必配**——默认值会静默丢数据或把吞吐卡死：

| 配置 | 默认 | 不改会怎样 |
|---|---|---|
| `persistence true` | false | broker 一重启，边缘已认为"送达可删"的 QoS1 消息全没；持久会话也不留存 |
| `max_queued_messages 0`(不限) | 1000 | 突发排空时边缘远快于消费端，队列一溢出**静默丢消息**（实测丢过 ~7.8 万行） |
| `max_inflight_messages 500` | **20** | ★吞吐被卡死★ 见下 |

**在途窗口这个坑最隐蔽**：消费端是 persist-then-ack（落库确认后才批量 ack，攒够 200 条
或 500ms）。broker 默认只允许 **20 条**未确认在途，窗口一满就停发 —— 吞吐被死死锁在
`20 条 / 每次 flush ≈ 40 行/秒`，排空 20 万行要一个多小时，且**没有任何报错**，看起来
就像"消费端很慢"。把窗口放大到 ≥ 消费端批量大小，批量确认才能真正流水线化：
**实测 40 行/s → 5443 行/s（136 倍）**。

> 换任何其它 broker（EMQX/VerneMQ/云 IoT）都要找对应的这三个参数，别假设默认值可用。

## 排空很慢时先查什么

1. broker 的 `max_inflight_messages` 是不是还是默认 20（最常见）。
2. 边缘 `stack.json` 的 `cache.replay_rate_ms`（每条之间的 sleep，生产值 50ms≈20 行/s，
   **这是有意的限速**；只在本地补历史时才临时调小，完事必须调回）。
3. 消费端日志里的 `★灌库失败…未 ack 留待重试★` —— 那是 ClickHouse 侧的问题，不是 broker。

## 生产化待办（见 TODO P1 遗留）

- 消费端固化为 systemd 服务；broker 换生产配置（**`persistence true` + 持久订阅**，否则突发丢数据）。
- ClickHouse 建最小权限专用用户（勿用 default 超级用户）。
- 诊断结论上送（C）：加订阅结论主题 → 写 `center.diagnosis` / `center.review_event`。
