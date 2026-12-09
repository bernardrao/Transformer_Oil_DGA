# 待办

> 优先级：**正确性/漏报缺陷 > 打通边→中心 > 模型标定 > 边缘收尾**。
> 每条都标了为什么急。

## P0 · 正确性缺陷（漏报通道，最先做）

### ~~IEC104 断链后供陈旧数据~~ ✅ 已修（2026-07-24）
~~链路断开后 `readAll()` 仍返回 `cache_` 里的旧值，带旧 GOOD 质量位 + 新时间戳……~~
根因确认得更精确：**掉线重连链本来就有**（main.cpp `runSingleLoop` 连续 N 轮 good==0 → 重连），
但被 IEC104 谎报的质量位架空——断链后 `readAll` 照供旧 GOOD，good 恒 >0，重连永不触发。
- 修法（已落地）：新增 `iec104_quality.h` 纯决策 `iec104DecideQuality`——只有「链路活
  (`linkAlive_`) + 命中 + 本轮刷新过(`ts>=上轮GI`)」才可能 GOOD，否则一律 BAD；
  `recvLoop` 断开即 `linkAlive_=false`，`connect` 重连清空 `cache_`。断链 → 全 BAD →
  既有重连链触发（顺带修好「一次 recv 超时就永久停收」）。
- 回归：`test/iec104_quality_test.cpp`（纯函数，无 socket），`make iec104_quality_test`。

### ~~IEC61850 陈旧数据~~ ✅ 已审计（2026-07-24）：现网安全，报告模式已加固
审计结论——**现网 3 台 61850 全 `use_reports:false` = 轮询模式，安全**：readPoint 每轮
`IedConnection_readObject` **实时读**，读失败/DATA_ACCESS_ERROR → BAD，只有真读成功才 GOOD，
**无缓存**，不存在 104 那种断链供旧 GOOD（结构同 Modbus）。
- 报告模式(use_reports=true)当前是**存根未实现**（`enableReports` 不订阅）。已加固：
  新增 `reportsActive_`，未真正订阅就**自动退回轮询**（原来会读空缓存全 BAD）；并在
  `reportCallback`(硬编码 GOOD)、`enableReports`、readPoint 缓存分支留下三条硬约束注释。
- **遗留（P3，非漏报）**：若要正式启用报告订阅，须按注释实现——quality 取自报告 q 属性、
  缓存分支加新鲜度+存活判据（参照 `iec104_quality.h`），否则会引入 104 同款漏报。

### ~~写入频率 180×（readings 节流）~~ ✅ Phase 1 已修（2026-07-26）
DgaWriter 每 5s 写一行 readings（设计 15min，180× 过密，拖累 diagnosis 1:1 膨胀）。
- 修法（已落地）：**事件感知节流**，纯函数 `dga_throttle.h::dgaShouldWrite`——首条/心跳
  (15min)/乙炔出现/气体越 deadband(5%或2ppm) 任一即写，否则跳过。★fail-open★：首条+心跳
  在事件判定之前 return，事件函数即使有 bug 心跳仍落行（≤15min，绝不漏报）；deadband 参照
  上次**写入**行（累积漂移也触发）。`DgaWriter` 加 `DgaWrite{Written/Throttled/Dropped}` +
  每台 last-written 状态；main.cpp 只在 Dropped 告警、Throttled 静默。
- 回归：`test/dga_throttle_test.cpp`（13 条，纯函数），`make dga_throttle_test`。
- 现网实测：T1(平稳)5s→10s 已削；T2/T3(demo 锯齿波狂跳)每拍写属正确（真机气体 5s 近乎不动
  → 吃满心跳 ~180×）。deadband 是唯一旋钮，真机可放宽到 10%/3-5ppm 吸收噪声（召回靠心跳兜底）。

### ~~Phase 2 · 报警事件子系统（边缘侧）~~ ✅ 已落地（2026-07-26）
> 装置级限值越限报警，双掩码随每行 cache_ring 上北向。**中心侧消费端仍未做**（见 P1）。

**★关键设计变更（用户拍板）★ 边沿触发 → 每行带当前电平 + 中心侧 diff。**
cache_ring 本就每台每轮写一行，两种方案写的行数**完全一样**，唯一区别是掩码列
"只在跳变行非零"还是"每行都带当前电平"。改选后者：采集侧**无状态**（每轮拿当前值比
阈值，同 dga_throttle.h 纯函数模式，无报警状态机）、mask=0 无 CLEAR 歧义、单行被环
覆盖也不丢报警态——对"零漏报"更硬。中心靠相邻行 diff 还原 before/after 事件（**SET
与 CLEAR 都能看见**，持续报警 3 小时仍只两条事件，非 2000 条）。详见 `ALERT_CODES.md`。

已落地：
- **纯函数评估器** `include/alert_codes.h`：`evaluateAlerts(AlertInputs, AlertLimits)
  → {event_warn, event_alarm}`。忠实移植前端 `severityOf` 的方向(GE/GT/LE)与"缺数据/
  坏质量绝不当正常"。总烃派生(组分不全不判)。回归 `test/alert_codes_test.cpp`（9 组全过）。
- **32 位注册表**（`alert_codes.h`，★只增不改、永不复用旧位★，同 quality_mask 铁律）：
  bit0 乙炔检出 / 1 特征气体越限 / 2 质量掉 / 3 总烃 / 4 含气量 / 8 油温 / 9 油位 /
  10 微水 / 16 铁芯 / 17 夹件，其余分区预留。
- **双掩码** warn(≥一级) + alarm(≥二级)；alarm 位是 warn 子集。前端三级的严重级(未标定)不入。
- **阈值** 默认=前端 dga.js；`stack.json` 可选 `alert_limits` 逐条覆盖（现场标定不重编）。
  ★不碰 dga_params.json★。config.{h,cpp} 加 `AppConfig.alerts` + `parseAlertLimits`。
- **cache_ring v3**：`cache_schema.h` 版本 2→3，加 `event_warn/event_alarm` 两列——
  CREATE + ALTER + **`insertSql_` bind 列表**（advisor 提醒的坑，已同时加，实测非 NULL）+
  readRows 尾部偏移解码（放 cols_ 之后不顶掉 5+idx 偏移）+ 北向 JSON 顶层始终带两字段。
- **评估入口**：main.cpp 三处采集循环（runSingleLoop + dlt645/698 bus）统一调 `evalAlertMasks`
  → `publishPoints(...,ew,ea)` → `store(...,ew,ea)`。非变压器设备无气体点 → 输入全缺 → 0/0。
- **中心码表文档** `ALERT_CODES.md`（边↔中心契约，含 diff 解码参考）。
- **现网实测**：v2→v3 ALTER 补列、schema_version=3；tx2 warn=3(乙炔+气体越限)、
  tx3 warn=266(气体+总烃+油温)，老行 NULL→中心读 0；readRows 偏移逐位核对 OK。

**遗留（P1，与 center_sink 一起）**：中心消费端解双掩码 + diff 出 SOE 事件入库。

---

## P1 · 打通边缘 → 中心

### C · 结论上送
`diagnosis` / `review_event` 也走 MQTT 回传中心(已确认要做)。

**验证上限**:这个包里没有中心侧消费端,只能验证"已发布并被 broker 确认",
**验证不了端到端**。报告时不要说成打通了。

删除门槛会因此变成三条水位线(cache / diagnosis / review_event 都要满足)。

### ~~center_sink · history 归档消费端~~ ✅ 已落地并端到端验证（2026-07-27）
> P1 切了第一刀：**history 流 → ClickHouse 归档 + 报警 SOE 派生**，端到端跑通。
> C（diagnosis/review_event 上送）**有意推后**（碰 edge_diagnose 召回关键 Python，单独一刀）。

已落地：
- **ClickHouse schema** `center_sink/clickhouse/schema.sql`：`center.readings`
  (ReplacingMergeTree，★去重按业务键 company/station/transformer/ts★——QoS1 至少一次会
  重投、cursor 环重建会归零，都不能当身份) + `center.alert_events` **视图**(窗口函数
  `lagInFrame` 按变压器相邻行 diff 出 SOE，★幂等可重算,不做有状态消费循环★)。
  ts 声明 `DateTime64(3,'UTC')` 对齐边缘 UTC。★21.8 窗口函数是实验特性,建/查视图都需
  `allow_experimental_window_functions=1`(schema.sql 顶已 SET;查询方也要带)★。
- **消费端** `center_sink/ingest/history_consumer.py`：订阅 `{prefix}/history`(QoS1) →
  解 device→业务键(复用 bridge_map.json,已修正 stale 的 dga_tx3_modbus→dga_tx3) →
  抽数值列(★GOOD 才有值,缺失/坏质量 NULL,绝不补 0★) + 双掩码 + 全量 points_raw → 批量
  JSONEachRow 灌库(纯标准库,无第三方 CH 客户端)。**无状态**(去重交 ReplacingMergeTree)。
  ★归档语义:保留所有样本、按点标质量,不套 collector_bridge 的"五气缺一即丢"(那是喂诊断)★。
  离线自测 7/7(`--selftest`)。连接参数走环境变量(MQTT_BROKER/PORT、CLICKHOUSE_*)。
- **端到端实测**(本机 mosquitto docker :15631 + 本机 ClickHouse:8123)：停采集器→起 broker→
  起消费端(先订阅)→起采集器排空 backlog。灌 13 万+行、掩码非零 2.4 万+行；SOE 视图:
  **T3 恒 mask=266 → 仅 1 条事件**(持续报警不刷屏)，T2 锯齿越 c2h2=2 边界 → 6158 条真跳变
  (含 alarm 级 0↔2，★现网观测到二级报警路径,不只单测★)。FINAL 去重掉 QoS1 重投重复行。

★两个"丢数据"表象,均已查清、都不是代码缺陷★：
- `_replay:done` 控制帧(边缘每次续传结束发一条)曾被消费端误计"解析失败"。**一条数据没丢**,
  已修:识别 `_replay` 跳过、单独计"控制帧"。
- 突发排空时测试 broker(`persistence false` + 默认队列 1000)丢过 ~78k 行(队列溢出);
  **重放即补回**(实测 ClickHouse 129028→132039),★生产用 persistence=true + 持久订阅即不丢★
  (见"部署要求")。边缘 send_cursor 以 broker-PUBACK 为界推进,是既定语义(见 A)。

### ~~P1 收尾 · 可靠性 + 保留期 + 权限~~ ✅ 已完成（2026-07-27）
- **persist-then-ack**（`history_consumer.py`）：`manual_ack=True`，**落库确认后才 `client.ack()`**；
  失败则不 ack、放回缓冲 → broker 之后重投，不丢。★补上了"崩溃丢在飞数据"那个窗口★。
  配 **持久会话**(`clean_session=False` + 固定 client_id `center_sink_history`) + **背压**
  (`max_inflight` 让内存 buf 天然有界)。**实测**：`kill -9` 消费端后重启，落地 cursor
  `lo=L+1`、`got=span=4583`、**contiguous_no_gap=1**（跨崩溃点零缺口）。
- **systemd 固化**：`center-sink-consumer.service`(Restart=always) + `center-sink-broker.service`
  (管 docker 容器 `ic_mqtt`，挂持久卷)。★本机 docker 是 snap 版，deb 的 docker.service 是
  failed 空壳，依赖要写 `snap.docker.dockerd.service`★；`StartLimitIntervalSec` 要放 `[Unit]`。
- **保留期 TTL**：`center.readings` 加 `TTL toDateTime(ts) + INTERVAL 3 YEAR`。★依据不是省磁盘★
  (实测 17.2 B/行,3 台 3 年≈1GB、100 台≈33GB)，而是 `history_discriminator` 按"每 15 分钟 ×
  **多年**历史"设计，中心归档是那条趋势兜底路径的原料，删太早=砍掉一层漏报防线。
- **最小权限账号**：`center_sink`（`GRANT SELECT, INSERT ON center.*`），消费端已切换。
  ★坑：21.8 的**用户 XML 里 `<grants>` 段不生效**，XML 定义的用户拿的是全权限★——
  必须开 `access_management` 用 SQL RBAC(`CREATE USER`/`GRANT`)。已实测验证 DROP/CREATE/
  读 system 全部拒绝(Code 497)。service 文件含密码，已 `chmod 600`。
- **★broker 三个默认值都是错的★**（详见 `center_sink/README.md`）：`persistence`(默认 false→丢)、
  `max_queued_messages`(默认 1000→突发溢出静默丢，实测丢过 ~7.8 万行)、
  **`max_inflight_messages`(默认 20)** —— 与 persist-then-ack 的批量确认相互作用，吞吐被卡在
  `20 条/次 flush ≈ 40 行/s` 且**无任何报错**；放大到 500 后 **40 → 5443 行/s(136 倍)**。

> ★事故记录（我的操作失误，值得记住）★：验证限权时**拿真实表跑 `DROP TABLE center.readings`**
> 当"应被拒绝"的测试，而当时 XML 限权其实没生效 → 表被真删，~4.5 万行归档丢失。
> **已恢复**（回退 `send_cursor` 从环内重放，现 224005 行，比丢的更全）。教训两条：
> ① 破坏性操作**永远只对一次性靶子表**做，不碰生产表；② 限权要先**证明生效**再测边界。
> 另：这次事故意外验证了 persist-then-ack —— 表消失期间消费端日志是"未 ack 留待重试"，
> 表恢复后自动补灌，**一条没丢**。

**遗留**：
- ~~消费端崩溃丢数据窗口~~ ✅ 已由 persist-then-ack 解决（见上）
- ~~固化为 systemd 服务~~ ✅ 已做
- ~~buf 无界~~ ✅ 已由 broker 在途窗口背压解决（buf ≤ max_inflight）
- ~~center.readings 无 TTL~~ ✅ 已加 3 年
- ~~ClickHouse 用 default 超级用户~~ ✅ 已切最小权限 `center_sink`
- **C · 结论上送**（下一刀）：diagnosis/review_event 走 MQTT → 消费端加订阅入库。
- 密码仍以明文放在 systemd Environment(已 600)；更严格可换 systemd credentials / 密钥管理。

<details><summary>（历史记录）以下是本轮修复前的遗留描述</summary>

- **★消费端有崩溃丢数据窗口(零漏报要求,下一刀必做)★**：paho-v1 在 `on_message` 返回后即
  发 PUBACK,但那时行还只在内存 buf、未落 ClickHouse;边缘又已凭同一个 broker-PUBACK 推进
  send_cursor。**消费端一崩,in-flight buf 里的行:broker 认为已投、边缘认为已送,无人重发**
  —— 这跟 78k 那次同类,但**换 persistence=true 也堵不住**(缺口在 broker 下游)。对报警:
  level-on-every-row 抗**单行**丢(下一行重申电平),但一次全瞬态报警(SET+CLEAR 落在同一丢失
  窗口内)会**无痕漏掉**。所以"固化为 systemd 服务"**必要但不充分**——重启的服务照样丢在飞的 buf。
  真正要的是 **persist-then-ack**:落库确认后再手动 PUBACK;**或**中心侧记游标+检缺口→请边缘
  SINCE 重放(则边缘 cursor 不能是"中心已收"的唯一记录)。现消费端不记游标、不检缺口,两条恢复
  路都没有。★这是下一刀的可靠性需求,别塞进本刀免得弄坏已跑通的部分★。
- **消费端固化为 systemd 服务**(现在是手起 nohup;broker docker 也需固化/或换生产 broker)。
- **buf 无界**:灌库失败把行放回 buf 无限重试;ClickHouse 持续宕 + 突发时 buf 会涨爆 → 需上限/落盘。
- **center.readings 无 TTL**:ReplacingMergeTree 随边缘环循环只增不减,须加保留期 TTL。
- ClickHouse `default` 用户密码在环境里(CLICKHOUSE_PASSWORD),生产应建最小权限专用用户。
- **C · 结论上送**(下条)：diagnosis/review_event 走 MQTT → 消费端加订阅相应主题入库。

</details>

### ~~C · 结论上送~~ ✅ 已完成并端到端验证（2026-07-27）
`diagnosis` / `review_event` 经 MQTT 回传中心，落 ClickHouse。**三条北向流全打通**。

- **边缘上送端** `edge_diagnose/pipeline/result_uploader.py`（新）：只读那两张表 + 只写
  `upload_cursor`，**不碰任何诊断逻辑**。★可靠性做法与 C++ `doReplay` 对齐★——整块等
  PUBACK 才推进游标，结构上即连续前缀（取 max(已确认) 会把还在飞的当成已送达 → 之后被
  保留期删掉 = 静默漏报）。两张表都是严格追加式(ACK 也是追加新行)，AUTOINCREMENT id 天然
  可当游标。游标存**新建的 `upload_cursor` 表**而非 C++ 的 `meta`，维持"写入方按表分离"。
- **★purge 新增规则4：未上送的 diagnosis 一行都不删★**（就是这里说的"水位线"）。区分
  `None`(从未配置上送→保持原行为，否则没接中心的现场磁盘涨死) 与 `0`(已配置但没送成功→
  一行不删)。回归：`result_uploader --selftest` ⑥⑦ 两条。
- **★review_event 必须排在 diagnosis 前★**：复检单是未关闭的告警工单(一次故障才两行)，
  diagnosis 积压可达几十万。实测印证：改序前跑满 60s 复检单仍是 0 条，改序后立即送达 ——
  **告警送达会被数据搬运饿死**，顺序不是小事。
- **中心侧**：`center.diagnosis` / `center.review_event`(ReplacingMergeTree，去重键
  `(公司,站,变压器,edge_id)`，TTL 3 年) + `center.open_reviews` 视图(未关闭工单)。
  消费端 `history_consumer.py` 改为订阅三个主题、按目标表分组批量灌库。自测 10/10。
  ★时区坑★：`reading_ts` 是 C++ 的 UTC，`run_ts`/`event_ts` 是 Python 的**本地时间** ——
  后者按原样字符串存档，不强转 DateTime；`open_reviews` 也因此用 `argMax(...,edge_id)`
  取最新事件而非按 event_ts 排序。
- **实测**：271,288 条 diagnosis + 2 条 review_event 端到端送达；去重键 271260 行=271260
  唯一(零重复)；结论分布边缘/中心逐台一致(差几条是上送进程被 45s 超时中断后边缘新判的，
  非丢失)；`open_reviews` 正确列出 T2/T3 两张 OPEN 工单；固化为
  `edge-result-uploader.service`(Restart=always，30s 一轮，断点续传)。

**遗留**：
- 上送端与 broker 之间尚未做 TLS/鉴权（当前 broker `allow_anonymous true`，仅本机回环）。
  ⏸ **待定**：方案取决于现场网络与运维口径，四个待定问题见文首「待定」一节。
- 边缘 `readings` 的删除仍只看时间/行数，**未挂上送水位线**——但它本来就只是诊断输入，
  归档在 cache_ring 与中心，不构成漏报通道（cache_ring 有自己的 send_cursor 保护）。

---

## ⏸ 待定（★缺外部输入，现在无法确定，先不动手★）

2026-07-28 记：P1、P3 已收口，剩下的两大块**都不是"没时间做"，是"现在做不了"**——
缺的不是工时而是外部输入。在下面每项的「解锁条件」满足之前动手，只会产出一堆
仍然是占位、却看起来像已完成的东西，那比空着更危险（★占位值一旦被当成标定值使用，
就是一条看不见的漏报通道★）。

### ⏸ P2 模型标定 —— 解锁条件：**公司真实历史故障数据**
详见下面 P2 一节。**★这一块现在没有任何"不需要数据就能先做"的子项★**——原以为的那个
例外（补三比值表）经核查不成立，见下第一条。要点：
- ~~`fault_rules` 27 格只填了 6 格，照 IEC 60599 正文补全~~ **❌ 前提是错的，已核查订正
  （2026-07-28）**：IEC 60599 Table 1 本来就只有 6 个故障案例（PD/D1/D2/T1/T2/T3），
  六条**已全部实现，没有"21 格待补"**。"27 格"来自旧 IEC 599 / GB-T 7252 那种把比值
  量化成编码 0/1/2 的表示法（3×3×3），而标准在那张编码表里也**只给一部分组合指定了故障
  类型，其余是有意留空**（＝比值法不作判断），不是等人填的空格。`iec60599_table.py`
  文件头早就写明判据含 NS 通配符、"没有沿用简单的 3x3x3 网格查表"。
  **★而且就算真去补，对漏报的收益也是 0，还有反向风险★**（实测，见下）：
  - 2321 条实测 **29.1% 落 `None`**，其中放电类覆盖最差（局放 76.6%、低能放电 67.9%）——
    比值法在低浓度放电上本就不稳，这正是闸门用 H2/乙炔**指纹**兜放电、不用比值的原因。
  - 676 条 `None` 的实际去向：**437 条放电类照样进了 PD_CONFIRM**（靠指纹）、177 条其它
    进 PD_CONFIRM、61 条其它 AUTO_NORMAL、**只有 1 条**进 OILTEMP_CONFIRM。
    放行分支 `CLEAR_NORMAL` **根本不读 `code`** → 补比值表**不改变任何放行决策**。
  - ★反向风险★：`discharge_route = acetylene or (h2>=阈 and code not in THERMAL_CODES)`。
    给现在返回 `None` 的组合补上**过热类**编码，会把那 437 条里 h2 高、无乙炔的放电嫌疑
    **从局放队列踢到油温分支**。补表非但不提升召回，还可能把放电嫌疑路由错。
  - **真正待核的是另一处**：T3 的 `c2h2_c2h4` 上界，本仓库是 `0.1`，而 IEC 60599 Table 1
    常见写法是 `<0.2`（T2 才是 `<0.1`）。若属实，放宽到 0.2 是**扩大 T3 命中**的方向。
    ★需要标准正文核对后才能改★，且 `dga_params.json` 改动必须跑 `edge_diagnose/tests` 回归。
- 二三级阈值、BPA 先验、贝叶斯 CPD、GNN 图结构、Transformer 权重 —— **全部**要真实
  故障样本才能标定/训练。没有样本就没有依据，拍脑袋填等于伪造标定。
- **需要用户提供**：历史故障台账（故障类型 + 对应时段的气体数据）、现场执行的
  DL/T 722 / GB/T 7252 阈值口径。

### ★cache 配置的"立即生效"是假的 —— API 曾谎报 live★（2026-07-28 发现；已止血，热更新本身未修）

`POST /api/config/full` 的响应里明写 `live: ["mqtt","cache","logging"]`，但
**`cache.*` 改了对运行中的进程没有任何作用**：`MqttPublisher::cacheCfg_` 在
`mqtt_publisher.cpp:66` 赋值**一次**，此后再无更新入口（没有 setter、没有重载）。
回放线程读的是这份冻结的副本 —— `replay_rate_ms`、`replay_chunk`、`ack_timeout_ms`、
`drain_interval_sec`、`auto_drain`、`history_topic`、`command_topic` 全部如此。

实测：通过 Web API 把 `replay_rate_ms` 从 50 改成 0（返回 200 + "立即生效"），
重放吞吐**仍然精确停在 20 行/秒**＝`1000/50`，即旧值原样在用。

**为什么值得单独记**：这不是"少个功能"，是**接口主动给出了错误保证**。
与刚修掉的"保存配置静默丢字段"是同一族问题——★运维以为改了，其实没有★。
最坏的一条：中心长时间断网时想临时拉长 `cache.retention_hours` 保住积压数据，
改了、界面回"立即生效"、**实际仍按旧保留期删** = 数据真丢。
（`retention_hours` 由 DataCache 持有，是否同样冻结**未核实**，需一并查。）

**✅ 第一步已做（2026-07-28）：`live` 已诚实化。** 见 `edge_web/src/web_server.cpp`
的 `liveFields()/restartCollectorFields()/restartWebFields()`。原先七项只对两项：
`cache`/`logging` 声称 live 实则不生效；`devices` 声称要重启但 `poll_interval` 其实是
live；**`alerts`（报警阈值）两个清单里都没有，而它恰恰是 live 的**。
现按**字段级**给（按整段说必然说错），并拆出 `restart_collector` / `restart_web`
（`restart` 保留为并集）。★同时改了 `message`★——`config.js:118` 保存成功后只
`alert(j.message)`，**前端根本不读 live/restart 数组**，只改数组等于没改。
判据写进了代码注释：★凡是采集循环每轮在 `config_mutex` 下重读的字段才算 live★
（改采集器时必须同步改这里）。
实测复核：把 h2 warn 阈值 100→10，**采集器 PID 不变**，一个轮询周期内
`cache_ring.event_warn` 由 0 变 2（bit1 特征气体越限），恢复后回 0
—— `alerts` 确为 live 已实证；`poll_interval` 与它在**同一个加锁块**里取，同理。

**✅ 第二步也已完成（2026-07-28）：cache 段真的能热更新了。**
- 判据固化成**纯函数** `include/cache_hotcfg.h::mergeHotCacheConfig`，回归
  `make cache_hotcfg_test`（31 条）。★Web 的 live/restart 清单直接调
  `cacheHotFieldNames()/cacheColdFieldNames()/cacheDeadFieldNames()`，不另抄一份★——
  抄一份就会漂，正是本病的病根。
- 热字段（当场生效）：`replay_rate_ms` `replay_chunk` `ack_timeout_ms`
  `drain_interval_sec` `auto_drain` `history_topic` `command_topic`（换主题会重订阅）。
- **★冷字段绝不热改，且必出声★**：`max_rows`（**环的模数** `slot = seq % max_rows`，
  运行中改会让 slot 映射整体错位、未上送的行静默消失 —— 这是数据丢失不是配置不生效）、
  `db_path`、`enabled`、`schema_locked`。
- **★发现 `retention_hours` 是死字段★**：只存进 `DataCache::retention_hours_`、在启动日志
  打印一次，**再无任何使用**。环形缓存的保留期完全由 `max_rows` 表达，没有按小时删除的
  逻辑。故单列第三类 `unimplemented`——★不能归进 restart，那等于说"重启就好了"，
  而重启也没用★。（我上一轮把"拉长 retention_hours 保住积压"当成最坏场景，是错的，已订正。）
- 并发：`cacheCfg_` 加锁；回放线程一律 `cacheSnapshot()` 一次性拷出，
  **整轮回放用同一份**（中途换 `history_topic`/`chunk` 会把一个 block-ack 块劈两半 →
  游标推进了却有半块没到中心＝静默丢数据）。回调在 `config_mutex` **释放之后**才调，
  不持锁跨回调。`ControlServer` 声明移到 `mqtt` 之后，保证先于它析构。
- **实测（采集器 PID 全程不变）**：`replay_rate_ms` 500 → **2 行/秒**（=1000/500）、
  0 → **1168 行/秒**峰值；修复前无论怎么改都恒为 20 行/秒（=1000/50，启动值原样在用）。
  同一次保存里 `max_rows=42` 与 `retention_hours=720` 被正确拒绝并分别告警。

### ⏸ 复检工单的闭环流程 —— **目标形态已定，当前有意简化**（2026-07-28 用户拍板）

**目标形态（四步双向审批，★当前系统不做★）：**

```
边缘侧 申请   →   中心侧 通过
    ↓
边缘侧 执行 / 申请关闭   →   中心侧 通过（真正关单）
```

即工单的每次状态推进都要中心侧点头，边缘不能自己把单关掉。这需要一条**南向审批通道**
（中心→边缘），而现在南向只有 `cache.command_topic` 且**只管续传重放**
（resume/since/range，C++ MqttPublisher 处理，碰不到 diagnosis/review_event；
Python 侧根本没有 MQTT 订阅者）。

**当前简化（用户明确决定）：★边缘侧填报数据后自行关闭★，中心不参与审批。**
- 因此 **center_web 对工单是只读的**——只列 `center.open_reviews`，没有任何写回按钮。
  不引入南向通道，中心与边缘的状态不会分叉（单一事实源仍在边缘 SQLite）。
- 于是浮出一件**现在就该做、但一直没人做的事**：

#### ★今天全系统没有任何界面能关单★（发现于 2026-07-28）
`acknowledge()` 只存在于 `edge_diagnose/pipeline/storage.py:241`，**没有任何 HTTP 接口
暴露它**——edge_web 的 9 个端点里没有，中心更没有。现在只能在边缘盒子上手跑 Python。
也就是说复检队列**只进不出**，跑久了必然堆积。

要做的（边缘侧）：
1. edge_web 加「填报 + 关单」界面与端点，落到 `acknowledge(item_id, operator, note)`。
   现有字段够用：`operator` 记操作人、`note` 记填报内容；★若要结构化填报★
   （现场检查结果 / 处理措施 / 复测数据），需要给 `review_event` 加列——
   加列必须走**追加式**语义，不得改成原地 UPDATE。
2. **★召回安全红线：关单入口仍必须只有 `acknowledge()` 一个★**。加 UI 不等于加第二条
   关单路径；日常复算判 NORMAL 依然不许碰 `review_event`（现有回归断言守着这条）。
3. **★鉴权在这里第一次成为漏报问题，不再只是安全问题★**：关单＝把一个未处理的故障从
   队列里拿掉。edge_web 目前**无登录**，任何能访问 :15680 的人都能关单。
   所以「关单 UI」与「Web 鉴权」是**同一件事的两半，不能只做前一半**——见下一节。

### ⏸ broker / Web 的 TLS 与鉴权 —— 解锁条件：**现场网络与运维口径**
现状（都不是漏报通道，是安全面）：
- `center_web` :15690：**无登录**，且跑的是 **Flask 自带开发服务器**（本机无 gunicorn/waitress）。
  只读且数据库账号也是只读的（仅 `GRANT SELECT ON center.*`，实测 INSERT/DDL 均被拒），
  所以危害面比 edge_web 小，但**换 WSGI 服务器这件事应与 TLS/鉴权一起做**，别分两次改部署。
- 上送端 ↔ broker：`allow_anonymous true`，**无 TLS 无鉴权**，目前仅本机回环（第 193 行）。
- `edge_web_server` :15680：**无登录**，`/api/control` 的 `stop` 能停整个采集进程，
  任何能访问该端口的人都能调。P3·D 拆进程后端口归属变了，但这条没变。
  ★**一旦上面那个「关单 UI」落地，这条就从"安全问题"升级成"漏报问题"**★——
  关单＝把未处理的故障从队列里拿掉，无登录等于谁都能悄悄清空复检队列。
  两件事必须一起做。
- 边↔Web 的控制套接字**不在此列**：Unix 套接字 + 0660，权限即认证，没有网络面。

**需要用户先定**（定不下来就别选方案，选错了要推倒重来）：
1. 边缘盒子是否暴露在站控网/办公网，还是只在本机/专网？决定要不要 TLS。
2. Web 要不要登录？单一运维账号够，还是要接现有认证（LDAP/统一身份）？
3. broker 用自签证书还是公司 PKI 签发？证书轮换谁负责？
4. `/api/control` 的 `stop` 是保留还是直接砍掉（★运维真的需要从网页停采集吗★——
   这个动作与"采集绝不能停摆"直接冲突，砍掉可能比加鉴权更对）。

### 其余零散项
- ~~`edge_web/test/web_render_check.js` 已失效~~ ✅ 2026-08-13 已重写并重新入列（见 P3 一节）。
- `metrics_1min` —— 缺的是**消费方**：当前 web 无任何历史/趋势查询入口，
  等趋势页面需求明确再做（见 P3 一节）。
- ~~`center_web` 0 文件~~ ✅ **已落地（2026-07-30）**，见下方「center_web」一节。

### ★源码树里躺着 openssl 的就地编译产物★（2026-08-24 推 GitHub 时发现，已绕开未清理）
`BUILD_AND_RUN.md:38` 写着源码树「★不含任何編譯產物★」，但
`third_party/openssl-src/` 下有 **775 个 2026-07-20 的构建产物**（约 11MB）：
生成的 x86-64 汇编 `*.s`、`*.d` 依赖文件、`configdata.pm`、`Makefile`、
`opensslconf.h`、以及一个 4.3MB 的 `apps/openssl` 可执行文件。
说明当时有人直接在源码树里 `./Configure && make` 过一次。

★**订正（2026-12-09）**：先前这条写的是"别的机器会把它们当成已就绪而误用"，
**那是错的**，别照着那个理由去判断。★ 真实情况：

- `bootstrap.sh` 的跳过判据是**产物**在不在（`$IC_TP_INSTALL/openssl/lib/libssl.a`），
  不是源码在不在；
- 2026-08-03 起 openssl 已经**复制一份到构建树**（`$IC_TP_BUILD/openssl-src`）再编，
  正是为了让源码树"一个编译产物都不落"（见 `bootstrap.sh` openssl 段的注释）。

所以这 775 个文件是**那次改动之前的遗留，现在的构建根本不碰它们**，
既不会被误链、也不影响换机器。

**那为什么还要管**：它让这棵树与 `BUILD_AND_RUN.md:38` 的invariant 长期打架，
下一个人看到会去琢磨"到底哪份 openssl 才是真在编的那份"——
而这种"文档说没有、实际有"的分叉，正是以后真出问题时最先把人带偏的东西。

- 当前处置：`.gitignore` 已全部排除，**推上去的是干净的上游源码树**；
  磁盘上那份没动（清理会打断正在用的构建）。
- 待办：`install.sh` 加 `vendor_clean`（openssl 走 `make distclean`），
  并在 `vendor_check` 里加一条「源码树里不该有产物」的判据 ——
  ★现在的 12 个哨兵只查"文件在不在"，查不出"多了不该有的东西"★。

---

## 全流程运维

### ~~总控脚本 `scripts/stack.sh`~~ ✅ 已落地（2026-07-30）

`status`(全貌) / `start` / `stop` / `restart` / `test` / `adopt` / `logs`。
★status 不只看 PID，还要看数据流每一跳的行数在不在涨★ —— 全链路 8 个组件里，
"进程都在、界面不报错、数据其实没在流"是最常见的故障形态（下面这条就是活例子）。

同时补了两个**一直缺失**的 systemd 单元：`dga-61850-source`、`edge-diagnose-runner`。
此前它们是裸 nohup 进程 —— ★机器一重启，数据链就断在第一环和第三环★，
而且断了没有任何告警。用 `stack.sh adopt` 收编。

### ★北向静默中断：broker 未就绪时启动采集器，会永远停在"首连失败"★ ✅ 已修（2026-07-30）

**症状**：本地采集、落库、HMI、诊断**全部正常**，`cache_ring` 照常增长，
只有中心侧再也收不到 history。日志里只有一行 warning 反复刷"首连失败"。

**根因**（`edge_collector/src/mqtt_publisher.cpp:tryConnect`）：
`connOpts_` 开了 `automatic_reconnect`。首连失败后 Paho 在后台自己重连，
broker 一恢复它就把会话建起来了（broker 侧能看到本客户端的 PINGREQ）。
但 `connectAsync` 的重试线程仍在对一个**已连接**的 client 再调 `connect()` ——
返回的 token 永不完成，`wait_for(10s)` 每次都超时 → 永远停在"首连失败"。
于是 `onConnected()` 的订阅与**回放线程都不会启动** = 北向静默中断。

**修法**：`tryConnect` 里先 `client_->is_connected()`，已连上就直接认成功、
补做订阅与回放线程启动。

**复现**：停 broker → 起采集器 → 数秒后起 broker。修前连续 17 次"首连失败"、
history 一条不发；修后北向自愈，`center.readings` 恢复增长。

★注意 `stack.sh` 里把 broker 排到采集器前面只是降低踩坑概率，不是这个 bug 的修复★ ——
真机上 broker 在中心、跨广域网，随时可能不可达，顺序根本保证不了。

### ~~edge_web_server 不响应 SIGTERM~~ ✅ 已修（2026-08-14）

现象：`systemctl stop edge-web` 打出"收到信号 15，正在停止"后**挂住 10 秒**，
systemd `SIGKILL`，单元停在 `failed (Result: timeout)`。
实测已修：**0.23 秒 / `inactive` / `Result=success`**。

**★怀疑错了：不是 SSE★** 原来记的是"怀疑 httplib 的 stop() 被 SSE 长连接挡住"。
一测就否了 —— **一条 SSE 都不挂也永远退不出来**。

真因是**信号处理函数里调了 `thread_.join()`**：
`onSignal` → `g_web->stop()` → `svr_->stop()` + `thread_.join()`。
信号默认投递到**主线程**，而主线程此刻正阻塞在 `web.join()`（同一个 join）里，
于是处理函数在 pthread_join 中途又 join 同一个线程 —— 死锁。
★"日志里有'收到信号 15'"把人骗了整整三周★：收到信号 ≠ 停得下来，
那行日志只证明处理函数被调用了，不证明它能返回。
（顺带：`spdlog::warn` 也不是异步信号安全的，信号打断一次日志写入同样死锁。）

修法：处理函数只写一个 `volatile sig_atomic_t`，停机编排搬回主线程
（轮询标志 → `web.stop()`）。

**三件顺带修掉的事，都是测试逼出来的：**

1. **SSE 的等待要切片**。修好 join 之后，挂着 SSE 时停机要 3 秒 ——
   provider 卡在一次 `waitForChange(3000)` 里没有检查点。切成 200ms 一片，
   实测 0.12s。★切片不改语义★：inotify 有事件时任何一片都立即返回。
2. **★httplib 默认开 SO_REUSEPORT★**（写测试③时才发现）。后果不是"启动失败"，
   是**两个实例同时绑成功**、内核轮流分发连接：一次失败重启留下的旧进程会
   **接走一半请求**，半数刷新看到旧界面，两边日志都"一切正常"。
   已改成只设 `SO_REUSEADDR`（跨 TIME_WAIT 重绑仍然需要它）。
   ★这比干净地启动失败危险得多★，端口冲突本该是一眼可见的硬错误。
3. **监听失败要非零退出**。原来 listen 失败只打一行 error 就 `return 0`，
   systemd 认为"干净退出"，`Restart=on-failure` 不自愈 —— 服务就那么死着，
   而端口占用往往只是临时的。注意要与"被要求停机"区分开：
   stop 之后 `listen()` 也返回 false，混为一谈会让每次正常停机都退 1，
   于是 systemd 又把它拉起来，`systemctl stop` 反而停不掉。

新增 `edge_web/test/shutdown_check.py`（已入 `stack.sh test`）：
起自己的实例、用空闲端口，**绝不碰在跑的那个服务**，也★绝不用 `pkill -f`★
（那条命令会匹配到发起它的 shell 自己，本项目栽过两次）。
三组用例分别钉住上面三件事，其中②必须**真的挂一条 SSE**，不挂那条路径不执行。
预算 2 秒是相对 `TimeoutStopSec=10` 定的 —— 断言绿着而现场超时是没有意义的。

### ★按台分档 · 阶段 a：policy 引入 by_band + 按台解析★ ✅（2026-08-14，用户定架构）

**★我一开始把问题问错了★** 我准备去问用户"按台分档会让阈值放宽，要不要钳住"，
用户直接否掉：「全弄错了」。正确的结构是三句话：

1. `custom_limit_policy.json` 的 points 里**引入** `dga-handbook-v2.json` 的 `by_band`；
2. `dga-handbook-v2.json` 是业界标准，**我们不去动它**；
3. 生产中手动调阈值，**在 custom_limit_policy.json 里做**。
   最终每台设备用什么参数 = 读 policy 的数据 + 结合自身参数定。

而"会不会放宽"这个问题**策略文件里早就答了** —— `never_relax`（逐级取严）+
`ladder_monotonic`（倒挂置空）本来就在，`merge_ladder` 一直在执行它们。
我把一个已经有答案的问题当成待决策，差点浪费用户一轮。

**落地：**
- `own_limits.points.<pt>.by_band`，两种写法：
  · **引用**（默认）`"dga-handbook-v2:concentration.points.c2h2.by_band"`
    —— 与既有 `sources` 段同一个 `"文件名:JSON 路径"` 惯例，不另发明一套；
  · **内联数组**（生产手调）`[{max_kv, warn, alarm, danger, trip}, …]`
    —— 用**我们的**四级名，读的人不必再记"手册的 alarm 是我们的 danger"那条错位。
  没有 `by_band` 的点位（ch4/c2h6/c2h4/co2/tdcg/…）= 本来就没有分档表，全网一梯子。
  ★没有 by_band ≠ 没有阈值★。
- `handbook.py` 不再伸手去 `hb["concentration"]["points"][p]["by_band"]` ——
  分档表的出处成了**策略**（现场要收紧某一档改 policy，不改 .py，也不动原文）。
  新增 `band_table()` / `strictest_kv()` / `resolve_for_kv()`；
  `resolve()` 原样保留走全网口径，向后兼容。

**★行为一个数都没变★**（这是本阶段的回归线）：110kV 按台解析与全网一档**逐级相同**；
重跑 `gen_alert_limits.py` 后三份生成物的**数值逐字未变**，只有一行注释从
"手册「…」那一行"改成"分档表「…」那一行"（因为来源现在可能是 policy 内联）。

**一个当场露馅的坑**：`resolve_for_kv(base, None)` 第一版把"没传参数"和
"传了 None"都当成 None，于是**没填铭牌的设备静默按全网 110kV 判了** ——
正是"缺字段就放宽"。改用哨兵对象分开：不传 = 全网口径；传 None = 铭牌没填 →
取最严档（`unknown_voltage=strictest`）。test_standards ⑫.5 专门钉这条：
两者结果**必须不同**，否则"不猜"是句空话。

`test_standards.py` 新增 ⑫ 组 14 条，其中两条值得单独说：
- **35~1000kV 全扫一遍，没有任何一级被放宽** —— 这是"按台分档会不会放宽"的
  实测答案。乙炔在所有电压档下都是 0.3/1/2/5，因为 own_limits 的底线比每一档都严。
- **微水 220kV 档拿到 warn=22 而 110kV 档没有这一级** —— 证明分档真的在选行，
  不是空跑（只测"没放宽"的话，一个什么都不做的实现也能过）。

### ★测点方格越限上色 + DIAGNOSIS.md★ ✅（2026-08-14~16，用户提）

**PointGrid 边框上色**（用户："如果报警，就给上颜色"，随后补："不报警，border
就不用改色了"、"不用管对比色，直接用已有颜色"）：
≥1 级上色（橙/红/紫/紫加粗+斜纹）+ 数字同色；**0 级保持默认边框**；
`-1`（不可判）虚线但不上色 —— 它不是报警，但也★绝不能与"判过且合格"同形★。
颜色全部用现有 `--orange/--red/--purple`，没新增 token；四主题的对比度**只报数
不失败**（同 `[M3]` 先例，配色是用户的决定）。
顺带给 `/api/gas`、`/api/oil`、`/api/core` 三个端点补了 `bars`（此前只有首页有
电平，另外三页的方格永远不上色）；gas 的 `total_hc` 用**派生和**，与首页同一种
算法 —— 否则同一个量两页两种颜色。

★又一次"测试因数据恰好长这样而通过"★：现网所有测点长期都是 0 级，
把 `cellClass` 改成恒返回空字符串，`render_check` **全绿**。
所以把映射提到 `lib/display.ts::gridLevelClass` 并挂上 `window.__test__`
（同 `[F]` 的手法），逐级钉死 -2/-1/0/1/2/3/4/5 与 null/undefined。
变异验证：把 1 级映射成 `lv-none` → 当场红。
（中途还发现一件事：`npm run build` 失败时 `dist/` 保留旧包，
render_check 会**对着上一次编译的产物**跑而全绿 —— 与 edge_web 那条
"指向工作树而不是运行中的二进制"是同一族陷阱，已记在下面待办。）

**`DIAGNOSIS.md`**（用户："把我们现在的诊断逻辑写成一个说明文档"）：
五层判别各管什么、阈值的唯一编辑入口与三条策略规则、快照闸门的四个并列否决条件、
速率四窗口、SOE 去抖、显示层召回规则、★诚实分级★（哪些用 2321 条真实数据标定过、
哪些是占位值/未接线），以及"改一个数会牵动什么"和"回归测试守着什么"。
文档里写死的数（正常带、H2 指纹 30、乙炔 0.3/1/2/5、三比值六码、速率点位、
SOE 保持 5 拍）都回头对着代码核过一遍。

### ★按台分档 · 阶段 b（配置层）+ c（消费层）★ ✅（2026-08-14）

**b 大半早就在，缺的是"没人用"。** `DeviceEntry::alert_overrides`（稀疏覆盖）的
解析、序列化、`config_roundtrip_test` 断言、以及 `e.alerts = 全局 ∘ 本台覆盖`
的派生**全都写好了**。真正的缺口两处：

1. **采集器判级读的是全局**：`main.cpp` 三个轮询循环用 `state.config.alerts`
   而不是 `e.alerts` —— ★派生值算出来了却没人用★，配置里明明写着、四份对账
   也全绿。已改成在按 id 找设备的那个循环里顺手取 `e.alerts`。
   现网三台没有覆盖 → `e.alerts` 逐字等于全局 → **本次改动对现网是恒等的**。
2. **没有生产者**：`gen_alert_limits.py` 只写全局那一块。新增 `per_device()`：
   按每台铭牌 `voltage_kv` 展开，★只写与全局真正不同的点★（相同就不写，
   读的人按"跟随全局"理解 —— 这是真话，不是省略；全写一遍则改一次全局要同步
   N 份拷贝，漏一份就是那台悄悄用着旧值）。★空覆盖必须删键不是写 `{}`★ ——
   C++ 序列化对空 map 就是不写键，留个 `{}` 会让 `--check` 永远不一致。
   `--check` 也跟着查按台那一段。

实测展开：现网三台 → 全空；220kV → 微水收紧一档；500kV → co/h2/微水/总烃四项
收紧；没填电压 → 落到最严档。

**c · 三个消费方：**

- **采集器**：见上。
- **`dga.js`（基础版 HMI）★阈值改成随快照走★**。采集器把每台的 `e.alerts` 写进
  `snapshot.json`（`/api/all` 透传），`ruleFor()` 优先用本台那份。
  ★选"放进快照"而不是"前端另外去问一次配置"★：多一次请求就多一条失败路径，
  而失败时它只能退回全局值 —— 对高电压等级的机器**方向是放宽**，正是漏报。
  快照是前端本来就在拉的东西，判级用的阈值与显示用的阈值来自同一次 `e.alerts`，
  结构上不可能漂移。退回编译期梯子时 `store('dga').limitsLive=false`，
  页面上一条黄条明说"当前是全网值，可能偏松"—— ★降级必须看得见★。
- **`adv_edge_web/scope.py::alert_limits(device)`**：返回"全局 ∘ 本台覆盖"，
  `home.py` 传当前设备。合并语义与 C++ 侧逐字相同（★整条规则替换，不逐级合并★
  —— 逐级合并会造出配置里根本没有的第三种梯子）。

**顺带：`alertOpStr` 从 `config.cpp` 的 static 提到 `alert_codes.h`。**
快照序列化也要用它，复制一份就是第二套方向映射 —— 而方向翻掉正是 `oil_level`
那个坑（LE 写成 GE，油位低到底也不报警，编译干净、往返测试还可能照过）。

**`test_threshold_consistency` 加了第 ⑦ 组：按台三方对账。**
①~⑥ 对的都是**全局**那一份，而全局一致 ≠ 每台一致：只要三方里有一方没读
`devices[].alert_limits`，那台就按全网值判，★方向是放宽，而全局对账全绿、
没有任何症状★。三份独立实现：ⓐ采集器 `e.alerts`（随快照吐出，真正置报警位的
那份）ⓑ高级版 `scope.alert_limits(device)`（柱子上色那份）ⓒ生成器 `per_device()`
（写进配置那份）。基础版 `dga.js` 不单列 —— 它直接用 ⓐ 的快照数据，同源没有
对账意义，退化路径由页面那条黄条守。

变异验证两次：把 T3 的 `voltage_kv` 改成 220 而不重跑生成器 → ⓒ 当场红；
给 T3 写一份覆盖而采集器内存里还是旧的 → ⓐ⟷ⓑ 当场红。两次都还原并核对过。

**★收口时又抓到三处，其中一处是"建了但零覆盖"★**

1. **`web_render_check` 从来没跑过按台那条路**：它的数据入口是
   `pushRealtime({ points })` —— **漏了 `alert_limits`**，于是 `store('rt').limits`
   全程是空，`liveRule()` 每次返回 null，判级走的一直是编译期的全网梯子。
   两把梯子今天数值相同，所以测试照样全绿：★新写的整条路径零覆盖★。
   已改成连 `alert_limits` 一起灌（快照本来就带着它，漏传是测试自己的疏忽）。
2. **`limitsLive=true` 不等于"判级在用它"**：把 `liveRule()` 改成恒返回 null，
   `limitsLive` 依然是 true —— 它读的是 store，而判级走 `ruleFor`。
   ★第一版断言没抓住这个变异★。补了一条端到端的：临时给本台灌一把明显不同的
   h2 梯子（1/2/—/3），一个在全网梯子下判"正常"的值（50）必须立刻变成 sev4。
   再跑同一个变异 → 当场红。
3. **`[5]` 的探针取错了源**：它从 `ALERT_LIMITS_GEN.h2`（编译期全网那份）取梯子，
   而判级已经改用本台那份。今天相同，哪台一带 h2 覆盖就是"探针由一份算、
   判级由另一份判"。改成从 `store('rt').limits[curDev]` 取，取不到才退回。
   ——★这正是我自己在 08-13 写下的"探针值从活阈值梯子上算，不写死"★，
   源换了却没跟着换。

另外补了两条（advisor 提的，都不阻塞但会静默失效）：
- **① 扩到 `devices[].alert_limits`**：生成器只写**模板**那一份，run 的那份靠
  `setup_run.sh` 拷 —— 中间隔着一步人工动作。变异（模板加覆盖、run 不动）已验红。
- **⑦ 钉死两边读同一份配置**：设备清单取自 `RUN_JSON`（认 `COLLECTOR_CONFIG`），
  而 `scope.alert_limits` 读 `scope.CONFIG_PATH`（认 `ADV_EDGE_CONFIG`）——
  只覆盖一个就会拿 A 配置的快照去比 B 配置的阈值。直接赋值钉死，不靠约定。

### ★铭牌缺项 → 首页直接报错★ ✅ 已落地（2026-08-14，用户："没填铭牌，在首页直接报错误"）

`/api/home` 加 `nameplate_gap`，首页最上面一条红条列出缺了哪几项、各自挡住什么判据。

**★全部要点是 blocking 与 info 分开★**
- **blocking**（进红条）：`voltage_kv`（缺了阈值按★最严档★判，这一台比同类多报，
  久了被当噪声忽略）、`oil_mass_kg` / `oil_density_kg_per_l`（缺了绝对产气速率
  整条判不了，页面是一格灰"不可判"，★那不是「合格」★）。
- **info**（不进红条）：型号/容量/厂家/出厂/投运 —— 只影响台账显示。

把 info 也塞进红条的话，值班员两天就会对这条红条脱敏 —— 与"单元长期停在 failed"
是同一个道理：★一个长期亮着的红灯等于没有红灯★。所以红条只留真影响判据的。
每条都写明**后果与方向**，不写"请填写铭牌"这种没有信息量的话。

**载荷形状被契约校验逼着改对了一次**：第一版返回"只列缺项 + blocking/info 两个
数组"，结果台账填全的机器上两个数组都是空的，`contract_check` 报"数组为空，
无法校验字段" —— 而"都填全了"恰恰是我们希望的生产状态。改成
**逐项列出全部铭牌字段 + `present` 标志**之后：契约永远有素材、载荷从"变长的
异常清单"变成"一份稳定的完整描述"，`ok` 仍然一眼可读。

**测试分两半，缺一半都是假覆盖**：
- `adv_edge_web/test/nameplate_gap_check.py`（新增，15 条）用**构造数据**钉判定
  逻辑 —— 现网三台都填齐了，渲染测试**没有素材**去验"该红时会红"，
  而那正是这条功能唯一的价值。含一条 ⑥：`NAMEPLATE_IMPACT` 必须覆盖全部铭牌
  字段，★加了字段忘了标 severity 会被默默算成 info、缺了也不报★。
- `render_check [K2]` 只验**等价性**：`nameplate_gap.ok === false` ⟺ 红条在。
  现网只能验"不该红时确实不红"，无素材时打印说明。

人工验证：另起一个实例（`ADV_EDGE_PORT=15697` + 一份 T3 缺电压/油量的**配置副本**）
截图确认红条真的渲染出来，★线上配置一个字没动★，测完按 PID 停掉。
顺带修了一处显示 bug：`why` 里用 markdown 的 `**` 会原样显示成星号（HTML 不解释它），
改用本项目一贯的 ★。
★又踩了一次 `pkill -f` 自杀陷阱★（exit 144）—— 命令行里同时有模式和被匹配的
字符串。已记在 `browser-verify-headless` 里，还是犯了；改用端口找 PID / PID 文件。

### ★install.sh 补上回归★ ✅ 已落地（2026-08-14）

部署脚本此前一条测试都没有，而它出错的方式**全是无声的**：
模板漏一个 `@BUILD@` → 服务起不来加一句看不懂的报错；组清单里漏一个单元 →
**那个服务根本没装**而其它全绿，现场"看起来装好了"；凭据写进模板 → 口令进仓库；
两个服务共用一份 env → systemd 只保留最后一组同名变量，账号张冠李戴
（实测过：consumer 灌库 403、center_web "Authentication failed"）。
这些都不会让 `install.sh` 退非零码。

新增 `scripts/test/install_check.py`（已入 `stack.sh test`，38 条断言），七组：
① 模板里★零凭据★（连 `PASSWORD=` 这种**占位符**都不许有 —— 空值也会诱导人
"就在这儿填一下"，然后被记进版本库）；② 每个模板都属于某个组 **且** 每个组里
点名的单元都有模板（后者尤其要紧：`install_units` 对缺模板只 `_warn` 跳过）；
③ 真跑渲染；④ 无残留占位符；⑤ ExecStart/WorkingDirectory 指向的路径真实存在；
⑥ 一服务一 env 文件、且没有两个服务共用一份；⑦ 凭据 chmod 600。

**★为了能跑"真的渲染代码"，给 install.sh 加了 `IC_UNIT_DIR`★**
（默认仍是 `/etc/systemd/system`，非系统目录时自动不 `daemon-reload`）。
`IC_CRED_DIR` 本来就可覆盖。于是测试指到临时目录、**直接调用 `install_units`**
—— ★不在测试里另抄一份替换逻辑★，那样 install.sh 改了而测试照旧通过，
正是它要防的那类失效（render_check 刚栽过一次）。
全程不碰 `/etc/systemd/system` 与 `/etc/dga`（跑完核对过 /etc/dga 的 mtime 没变）。

变异验证三次：模板塞一行口令 → ①红；留一个 `@NOSUCH@` → ④红（且
install.sh 自带的占位符闸也返回 rc=1）；加一个不属于任何组的模板 → ②红。

★⑤ 的边界特意想过★：`install_units` 与 `build_*` 是各自独立的步骤，
**先渲染单元再编译是合法顺序**（换机器时常这么干）。所以产物树整个不存在时
⑤ 打印说明并跳过；但只要产物树在，缺哪个二进制就是真失败 ——
"编过了，可这一个没编出来"正是装完起不来的那种情况。
不这么分的话，一次正确的现场安装会红着，而红灯一多就没人看了。

## center_web · 中心侧看板

### ~~center_web 只读看板~~ ✅ 已落地（2026-07-30）

端口 15690，`center-web.service`（自启 + 崩溃自愈，已验 `kill -9` 后 6 s 恢复）。
三个页面：总览 / 报警事件 / 复检工单（★只读，无关单按钮★）。
设计与三条硬约束见 **`center_web/README.md`**。

落地时定死的几条：
- **总览走 `center.current_state`（每台一行），绝不扫历史表**。实测 3 行/3 ms，
  同样查询走 `readings` 是 273,005 行/164 ms —— 后者随历史线性变慢，★3 台上看不出来★。
- **不用 SSE，用 10 s 轮询**（★与边缘范式相反★，数千台推流不现实）。
- **每条查询都带 company 作用域**，没作用域直接 400（不是"默认不过滤"）。
- 数据库用**只读账号** `center_web`（仅 SELECT ON center.*，实测 INSERT/DDL 被 Code 497 拒）。

### ~~前端从 Alpine 迁到 Vue 3 + Element Plus~~ ✅ 已完成（2026-07-30）

**起因**：用户明确"最终会有数十个页面"，Alpine 撑不住 ——
无真组件复用（标记靠 Jinja/HTML、行为靠 `Alpine.data()`，同一组件被劈成两半）、
字符串绑定改名全靠 grep、无编译期检查。

**选型经过（免得重复讨论）**：
依次评估过 Next.js（静态导出）、htmx+Alpine、Vue3+Element Plus、React+Tailwind+shadcn、
SvelteKit。**SvelteKit 原型真做了并实测**：源码 530 行、构建 2.5 s、首屏 37 KB gzip、
路由自动分片（导航只加载 0.4 KB）。

★但 advisor 否掉了 SvelteKit，理由成立，记下来免得反复★：
1. 内网管理台首屏 37 KB 还是 200 KB **毫无业务差别** —— 我当时测的是"容易测的"，不是重要的。
2. 真正值钱的是**组件库深度**：`el-table`（固定列/多级表头/树形行）是国内 B 端事实标准；
   Svelte 侧要自己拼数据网格，手搓的表格代码量会远超框架省下的那几百行。
3. **交接面**：Svelte 5 runes 是新范式，中文资料稀薄；国内 B 端是 Vue 的天下。
4. **上游稳定性**：Svelte 4→5 刚推倒重写过反应式模型；Vue 3 已过翻新期。
   对以年计、1~2 人维护、可能换人的项目，这一条最重。
5. 行数对比是苹果比橘子：SvelteKit 的 530 行只做了**一页**，Alpine 的 519 行是**三页全量**。

**advisor 指出的最大风险 —— 交接悬崖**：第 3 年唯一懂新框架的人离职，
接替者的最小阻力路径是"前端别碰"，然后 render_check 年久失修，
503 显形/"暂无结论"这些红线从"被测试守护"退化成"祖传行为"。
★对漏报清零的系统，前端变成没人敢动的黑盒，比任何框架缺点都大★

**迁移纪律（advisor 定，已执行）**：
先把 render_check 从 jsdom 迁到 Playwright 并**对旧版跑绿** → 再逐页迁移 →
新页跑绿后旧页才下线 → 绝不整体切换。断言 [A]–[G] 一条没改，只换了钩子
（Alpine 的 `_x_dataStack[0]` → `window.__test__`，后者与框架无关）。

### ~~后端按页拆分~~ ✅ 已完成（2026-07-30）

`query.py`（355 行）拆成 `common/`（全局层）+ `api/`（★一页一个文件★，pkgutil 自动注册）。
**加一页 = 加 `api/<名字>.py` + `pages/<名字>/index.vue` + NAV 一行**，`app.py` 不用改。

踩过的坑：用脚本按"函数体头两行"做锚点从 `query.py` 抽取，
起始标记 `where, p = _scope(company)` + `if station:` 同时匹配到了 `transformers()`，
把三个不该有的函数带进了 `alerts.py`，服务起不来。
★机械切分要用函数定义行做锚点，不能用函数体的头两行★

### ~~API 字段契约层~~ ✅ 已落地（2026-07-30）

**起因**：迁移中 `/api/stations` 返回 `warn_only`，前端写成 `warn`，页面**静默显示 `—`**。
当时前端是 TypeScript ——**TypeScript 没抓到**，因为手写 `interface` 只是声明，
JSON 是运行时的。★类型层防不住前后端契约漂移★，而契约漂移在本系统里是漏报通道
（字段名错了界面就是个 `—`，和"这台没数据"长得一模一样）。

`contract.py`（唯一真源）→ `test/contract_check.py`（校验真实 API）
+ `gen_types.py`（生成前端类型，前端不许手写字段名）。
第一次跑就抓到 **`/api/history` 漏查 `oil_level`**（油位有独立报警位 bit 9，
却出不了趋势），已补。

★这一层与前端框架无关★ —— advisor 的原话：想用换框架买的安全，一多半不换框架就能买到。

### ~~OpenBridge 6.1 四主题~~ ✅ 已落地（2026-07-30）

day / bright / dusk / night，色值取自官方包 `@oicl/openbridge-webcomponents@1.0.1`
的 `src/palettes/variables.css`，**不是手调的**。左下角切换，存 localStorage。

★night 是夜航模式不是暗色皮肤★：纯黑底 + 琥珀前景是为保护暗适应视力，
该模式下不得出现亮蓝/亮白 —— 安全要求，不是审美偏好。

踩过的坑：Element Plus 令牌写在 `:root`（特异度 0,1,0）会被它自己的
`html.dark`（0,1,1）**静默盖掉** —— 页面看着没错，但 `el-tag` 用的是 EP 自带的
`#e6a23c` 而不是我们的告警色。必须挂 `:root[data-theme=...]`（0,2,0）。

**⚠️ 待决**：边缘侧仍是 GitHub-dark（`#0d1117`），"边缘/中心同一套视觉语言"
这条**暂时不成立**。要么把 `edge_web/www/assets/style.css` 的 `:root` 也换成
OpenBridge，要么接受两侧不同风格。★这是待决事项不是疏忽★

### ~~边缘分基础版/高级版~~ ✅ 高级版已接线并跑起来（2026-07-31）

边缘最终分基础版（`edge_web/`，:15680，单静态二进制）与高级版（`adv_edge_web/`）。
后者是 center_web 早期 Alpine 版原样搬来的，**只有静态前端，没有后端、没有服务**。

接线时要注意（详见 `adv_edge_web/README.md`）：
1. `center.js` 的取数路径查的是 **ClickHouse**，边缘盒子上没有，必须在 SQLite 上重实现。
2. 查询要按台数收敛，不能对历史表做"每台取最新一行"。
3. 召回红线原样带过去（无结论→"暂无结论"、工单优先于诊断、alarm 优先、503 显形）。
4. ~~`style.css` / `alpine.js` 与 `edge_web/` 分叉未决~~ —— **已消解**，见下。

**2026-07-31 追加①：技术栈已定 —— 照 center_web 那一套，多主题。**
用户："高级版的 edge web 使用多 theme，可以考虑和 center_web 架构类似。"

一次关掉两个未决项：视觉语言 → **跟中心**（OpenBridge 四主题）；
`style.css`/`alpine.js` 分叉 → **不再是问题**（换 Vue 3，两边不共用；
★基础版 `edge_web/` 保持 Alpine 不动★）。

照搬：一页一后端（`common/` + `api/`，pkgutil 自动注册）、契约层、
Vite 静态构建 + 后端托管 dist（★运行时无 Node，边缘盒子上尤其重要★）、
`:root[data-theme]` 主题（★EP 令牌特异度坑★）、Playwright 渲染回归。

★三处不能照抄★：① 数据源要在边缘 SQLite 上重实现（盒子上没有 ClickHouse）；
② `company` 作用域在单台盒子上没意义，要换成"本机身份"；
③ 布局是竖屏单列，中心那套横屏侧边栏骨架要重写 —— **只有工程结构可复用**。
现有 `www/`（Alpine 拷贝）是待替换品，不是起点。

### ~~adv_edge_web 后端接线~~ ✅ 已完成（2026-07-31）

用户："采集应该可以用 edge_collector 吧，只是参数不同啊，数据库建表也不一样，
其它逻辑应该是一样的吧。局放与振动稍晚处理，处理前页面暂时显示无数据。"

**前提核实：标量部分这个判断完全正确**，当天已实测（加 5 个温湿度点，四跳全通，
协议驱动/点表/质量掩码/环编码/北向 MQTT 一行没改）。
★但局放/振动不是"改参数"★：采集器是"轮询一点 → 一个 float"，
PRPS/PRPD 是三维谱、振动是连续序列，要另开通道。

**"数据库建表不一样"落到实处只剩局放/振动那两张。** 标量趋势直接查 `cache_ring`：
`readings` 刻意很窄（诊断输入，没有 v4 预留位），而 `cache_ring` 按冻结清单建列、
新点自动有列。容量核算 —— `max_rows=3_000_000` 且 `retention_hours` 是**死字段**
（`cache_hotcfg.h:81` 只打印不生效），演示节拍约 63 天、生产节拍数千天，
远超参考界面最长的"最近一个月"。★所以标量不需要新建历史表★
实测 24h 趋势 99 ms、30 天全窗 255 ms。

落地：`app.py` + `contract.py` + `common/{db,scope,route,points}.py` + `api/` 9 个页面
+ `frontend/` 8 页 Vue + `test/{contract_check.py,render_check.js}`；
`adv-edge-web.service` 已 enable；`scripts/stack.sh` 服务/端口/自检/测试四处已接入。
测试从 15 项增到 18 项。

★三条值得记住的★

1. **"暂时显示无数据"不能用空数组实现。** 空数组会把「未接入」「已接入但断链」
   「后端挂了」渲染成同一个样子。今天全是第一种、无害；等局放真接上、某天链路断了，
   页面还是那句"暂无数据"，**没人会去查** —— 那是我们亲手造的静默失效通道。
   改成 `{available:false, reason:"..."}`，钉进契约，翻成 true 是显式契约变更。
2. **契约里 bool 与 num 必须分开声明。** `available:false` 与 `available:0`
   在 JSON 里是两个类型；前端 `if (!d.available)` 对两者都为真、看不出差别，
   但 `=== false` 会漏判。contract_check 与 gen_types 都补了 bool 分支。
3. **边缘的作用域纪律与中心相反。** 中心不带 `company` 必须 400（多租户接缝）；
   边缘不带 `device` 默认第一台是合理的，要守的是另一半 ——
   **给了本机没有的 device 必须 400**，否则打错一个字母会静默显示成第一台的数据。

★接线当天由 advisor 抓出的一个真 bug（已修）★
`/api/home` 的气体值按台过滤了，但 `diagnosis` 与 `review_event` 是**全库查的** ——
那两张表按三级身份存，而作用域参数是 `device_id`，没换算就只能不过滤。
实测：T1 本来 0 张工单，页面显示 2 张（T2/T3 的），结论还是 T3 的。
**这压在召回链路上**：工单不是本台的，"工单优先于结论"就毫无意义；
T3 的"需复检"显示在 T1 页上 = T3 漏报 + T1 误报。
★为什么没被测到★：render_check [D] 只验证请求**带了** `device=`，
contract_check 只验证字段名 —— 两者都不看"内容有没有跟着作用域走"。
已补 [I] 组断言：换设备后 `transformer_id`/工单数/结论必须真的变，
并顺带点一下设备切换器（那个控件此前从没被测过）。

### ~~★关键气体判据改为 IEEE C57.104-91 四级表~~ ✅ 已落地（2026-07-31，用户指定）

用户提供 hamlintek 那页（Big5）作为标准参照，其中「国外溶解性关键气体(key gas)
浓度限值(ppm)」摘录自 **IEEE Std C57.104-91**，给出**四级**：正常/须注意/异常/危险。
用户原话："我们之前的正常、注意、异常、危险几个级别没有找到精准数据来区分，现在有了"。

| 状态 | H2 | CH4 | C2H2 | C2H4 | C2H6 | CO | CO2 | TDCG |
|---|---|---|---|---|---|---|---|---|
| 正常 | ≤100 | ≤120 | ≤35 | ≤50 | ≤65 | ≤350 | ≤2500 | ≤720 |
| 须注意 | ~700 | ~400 | ~50 | ~100 | ~100 | ~570 | ~4000 | ~1920 |
| 异常 | ~1800 | ~1000 | ~80 | ~200 | ~150 | ~1400 | ~10000 | ~4630 |
| 危险 | >1800 | >1000 | >80 | >200 | >150 | >1400 | >10000 | >4630 |

**表写进配置**（用户要求"未来专家可能会调整"）：`stack.json` 的 `alert_limits`，
每条多一个 `danger` 字段。★不是 `config/dga_params.json`★ —— 那是**诊断**参数，
采集器根本不读它；而且它的 `recall_gate.normal_band` 里 C2H2=1 是**召回闸门**，
与报警阈是两回事，★没有动★（动它 = 直接改漏报率，必须跑诊断回归）。

**架构上多出来的两样：**
- `AlertRule` 加第三级 `danger_v`，★未标定用 NaN 不用 0★ —— `oil_level` 是 `<=`
  方向，拿"极大值"当哨兵会让油位永远危险；0 在 `>` 方向恒成立。往返写 `null`。
- 双掩码只有两级，装不下四级 → **bit24 `ALERT_KEYGAS_DANGER`** 承载第三级，
  ★同时置入 warn 与 alarm★ 以保住 `alarm ⊆ warn` 不变量。
- **bit7 `ALERT_TDCG`**：★TDCG ≠ 总烃★ TDCG = H2+CH4+C2H6+C2H4+C2H2+**CO**（六种
  可燃气），`total_hc` 只有四种烃。拿四气之和比 720 会系统性低估 = 漏报。
  两者并存，`total_hc` 保持中国标准 150/300。气体区 0..7 至此**用满**。

**★★★ 乙炔从 1/2 放宽到 35/50/80，是 35 倍 ★★★**
用户在看过差异对比后明示选择。来源页自己给 35 打了星号：「美国认为此值太高，
其警告值订为 3 ppm/月，IEC 订为 3~50 ppm」。
**兜底仍在且已实测**：bit0 `ALERT_C2H2_DETECT` 判 `c2h2 > 0`，与阈值无关 ——
T2 的 c2h2=1.7 按 IEEE 未越限（电平 0），但 warn 掩码里「乙炔检出」照样置位。
★删掉 detect 位之前先想清楚这一条★。

**三处口径同时改**（否则又回到之前那个三方不一致）：`alert_codes.h` 默认值、
`stack.json` 的 `alert_limits`、`edge_web/www/assets/dga.js` 的
`ALARM_RULES`/`GAS_LEVELS`/`SEV_NAME`。

~~⚠️ **速率判据做不到**~~ → ✅ 已落地，见下条。

~~⚠️ **演示数据覆盖不到高等级**~~ → ✅ 已用 CSV 夹具覆盖，见下条。

### 速率判据 + CO/CO2 进 readings + 异常/危险覆盖 ✅ 已落地（2026-08-03）

**① 速率判据（用户方案：定时任务留存前日零时数据，比对时日化处理）**

- 阈值进 `stack.json` 的 **`rate_limits`**（与 `alert_limits` 同一份文件，专家改完
  重启即可）。C++ 有解析也有序列化 —— ★否则第一次"保存配置"就把整段抹掉★，
  与 `dga_db`/`alert_limits`/`nameplate` 同一个坑。加之前 gate ⑥ 实测报「丢了 50 个键」。
- 判据 `shared/rate_rules.py`（纯函数）；基线表 `gas_baseline` +
  定时任务 `edge_diagnose/pipeline/rate_baseline.py`；
  调度 `scripts/systemd/dga-rate-baseline.timer`，**由 `setup_run.sh` 安装**。
- ★日化用真实时间差，不是名义天数★：留存的是"距零时最近那条读数的**实际 ts**"。
  断链补采后按名义 1 天算会把速率算小 = 偏向漏报。实测 22 小时的间隔算出
  43.64 ppm/天，名义算法会得到 40.00。
- ★基线保留期必须严格 > 月窗★：边缘 `readings` 只留 7 天，基线跟着一起删的话
  月度判据**永远不触发且不报错**。`load_rate_limits` 校验不过就直接报错退出。
- ★没有给速率分配报警位★，理由见 ALERT_CODES.md 那一节（采集器无状态，
  留位 = 留一个永远没有生产者的位）。结论走 `diagnosis(job_type='rate')` + 复检单。
- ★co2 有意不设日速率阈★：不可燃、不在 TDCG 里，套 30ppm/天会天天报。
  界面上它显示"未标定"，不显示"正常"。

**② CO/CO2 进 `readings`**（此前诊断流水线根本看不到，结论永远说不出"涉及固体绝缘"）

- C++ `dga_writer` 与 Python `storage.py` 两份手写 schema 同步加列，老库 ALTER 补列。
- ★可空，不进"五气缺一整条丢弃"那条规则★ —— 加进硬性要求的话，CO 传感器一坏
  就会把五种好气体的整行数据一起丢掉，凭空多一条漏数通道。
- 已实测端到端：61850 模拟源 → 采集器 → `readings.co/co2` 有值。

**③ 异常/危险两级的覆盖**

- 夹具进 `dga_2321.csv`（见下节），五种气体多数抄自真实故障行。
- 逻辑：`edge_diagnose/tests/test_gas_levels_and_rate.py`，★含两份实现对账★ ——
  新增 `alert_fixture_dump`(C++) 把同一批夹具喂给 `alert_codes.h` 的评估器，
  掩码交给 `alerts.py::cross_check()` 比对。这比任何一边的自测都硬。
- 画法：`render_check.js` 的 `[M2]` 克隆真实柱子改成 2/3 级量计算样式。
  ★危险级改用斜纹★——调色板每套主题只有一个报警红，只加一圈 2px 内描边在
  壁挂屏上一米开外与"异常"完全一样。负向验证：把 danger 退化成与 alarm 相同，
  `[M2]` 当场报 3 项失败。

**顺手补上的口径缺口**：源码树那份 `stack.json` 的 `alert_limits` 是**残缺**的
（只有 IEEE 那几种气体），`total_hc`/`oil_temp`/`oil_level` 等全靠 C++ 内置默认
兜底。后果是读配置的一方（界面）以为这些量"没有阈值"而画成灰的，而采集器一直
在判它们 —— 两边口径不一致。现已补齐 17 项。

### ~~首页特征气体柱状条~~ ✅ 已落地（2026-07-31，用户要求"越限改变颜色"）

只有**特征气体**那一栏改成柱状（`components/GasBars.vue`）；油质与接地电流仍是方格，
其余页未动 —— 用户明确"其它的还没确定"。

柱长 = 占**告警阈**的比例（乙炔阈 2、二氧化碳 1500，同一绝对刻度上乙炔永远看不见，
而乙炔恰恰最要紧）；竖线 = 注意阈；超 100% 显式标记（否则 110% 与 250% 一样长）。

★不得不写第二份报警评估器★ `event_warn/event_alarm` 是**按类别**编的
（`ALERT_GAS_LIMIT` = 五种气体任一越阈，掩码说不出是哪一种），逐点上色只能拿
同一份 `alert_limits` 再判一次（`common/alerts.py`，对照 `alert_codes.h` 移植）。
所以 `cross_check()` 把逐点电平折回类别掩码与该行真实掩码对账，不一致时
`mask_check.agrees=false` → 页面弹黄条说"柱子颜色可能不可信"。★不许吞掉★。

★"没判过"必须与"判过且合格"分开★ `co`/`co2` 在 `alert_limits` 里根本没有条目。
灰色斜纹轨道 + 虚线边框 + "未设阈值"（用户 2026-07-31 要求把无数据做成灰态）——
只是"不给填充"不够：一条空轨道和"值很小、柱子很短"几乎一样，会被读成"这项很低，没事"。

⚠️ 后端 `bars` 里连油温/油位/微水/铁芯夹件的电平一起算了，但**页面没用**，
只有气体卡在渲染。要不要给油质那张卡也上色，等用户定。

★[M] 第一版是有竞态的假失败★：先调接口拿电平、再去页面量颜色，而演示数据源
约 5 秒一拍，两次读之间 h2 已从 155 掉回 100 以下 → "接口说注意、屏幕是绿的"。
改成**只在页面里一次性读 data-level 与实际填充色**，比对同一时刻的两者。
连跑三次稳定通过。教训：**跨两次读取比对活数据的测试，必然会假失败**。

### ~~★时钟让整个外壳每秒重渲染（测试 flaky 的真因）~~ ✅ 已修（2026-07-31）

`App.vue` 模板里直接放了 1 秒一跳的系统时间，于是**每秒把整个外壳 patch 一遍** ——
顶部导航、设备切换器、铭牌栏全部跟着走。表现是 `render_check` **时好时坏**：
点设备切换器时反复撞上重渲染，Playwright 的可交互性检查等到超时。
连着两次跑，一次失败一次通过。

★一个时好时坏的测试比没有测试更糟★ —— 它守着作用域/铭牌/柱子颜色那几组断言，
人一旦学会"重跑一次就好了"，真失败也会被当成 flaky 放过去。

修法：抽成 `components/Clock.vue`，重渲染范围收敛到一个文本节点。
现场屏上是同一个道理：值班员按住下拉框的那一秒，不该有东西在底下重排。
修完连跑 4 次全过。

### ~~★el-tag 全站不可见（存量缺陷）~~ ✅ 已修（2026-07-31）

首页改双列时发现的，但**与双列无关，是一直就有的**。

`el-tag` 默认套一层 `el-zoom-in-center` 过渡，而这套过渡的 CSS **根本没进包**
（`unplugin-vue-components` 按需引入只带组件自身样式）。实测
`animationName: none`，元素永远停在 `enter-from`：**opacity 0、width 0**。
DOM 在、`innerText` 也对，**屏幕上一个字都没有**。

影响面（都是状态色块，全是最不该消失的东西）：

| 位置 | 表现 |
|---|---|
| `center_web` 总览「状态」列 | ★整列空白★ T2 是告警，格子里什么都没有 |
| `center_web` 报警事件「事件」列 | 告警置位/回落 全不可见 |
| `center_web` 复检工单「状态」列 | 同上 |
| `adv_edge_web` 首页报警状态 | 不可见 |
| `adv_edge_web` 系统页每台状态 | 不可见 |

修法：全部加 `disable-transitions`。★这不是嫌它花哨★ —— 这个动画本来就播不出来，
唯二可能的结果是"闪一下"和"永远不出现"，去掉它才是正确行为。

★为什么两个 render_check 都没抓到★：断言写的是 `count()` 和 `innerText`。
**"元素存在"和"看得见"是两回事**，而这一类 bug 恰好只体现在后者。
已补 `center_web` [G] 与 `adv_edge_web` [L]：断言 **boundingBox 的宽高**。
这条通用 —— 以后凡是"值班员靠颜色扫一眼"的元素，测尺寸，不测文本。

### ~~变压器台账（铭牌）~~ ✅ 已落地（2026-07-31，用户要求"写在配置文件中"）

台账（型号/容量/厂家/出厂日期/投运日期）**任何传感器都采不到**，只能人工填。
现在填在 `stack.json` 每台设备的 `nameplate` 块里，采集器**只保管不使用**，
adv_edge_web `/api/devices` 只读透出，底栏渲染。

★动手前先撞上的那道坑★：`config.cpp` 的 `appConfigToJson` 是**白名单枚举**，
而 `control_server.cpp` 的 `kConfigSet` 会 `saveConfig()` 回写磁盘。
往 stack.json 加一个 C++ 侧不认识的块，现场在 Web 上点一次"保存配置"
就把台账**静默抹掉**，而台账没有第二份副本。所以解析与序列化必须成对改。
（同一个坑当年吃掉过 `dga_db` 和 `alert_limits`，代码里那段注释就是那次留下的。）

★这次补的是通用闸★：`config_roundtrip_test.cpp` 新增
- ③′ 逐项断言铭牌活得下来，且**空铭牌往返后仍然是空**；
- ⑥ 拿源码树里那份真 `stack.json` 往返，**逐个键路径**比对，只查"少了什么"。
  ⑥ 不点名任何字段 —— 以后新加配置项只要写进 stack.json，忘了序列化就当场失败。
  唯一豁免是 `_` 开头的注释键（JSON 没有注释，本项目用 `_comment` 代替；
  实测 run/stack.json 里那条 `_comment` 早已在某次保存中消失，属已知可接受）。
  ★负向验证做过★：把序列化那几行注掉，③′ 与 ⑥ 一起报 18 个丢失键。

### ★同一个坑的浏览器侧版本（2026-07-31 顺手挖出来，是**存量 bug**，已修）★

C++ 侧修完之后查"人真正会怎么触发保存"，发现 `edge_web/www/assets/device-modal.js`
的 `devSave()` 是**凭空 new 一个 entry**，然后 `cfg.devices[_editIdx] = entry` 整条替换。
浮层只有"协议参数 + 点表"的表单，于是设备条目里**没有表单的字段全部消失**：

- `company_id` / `station_id` / `transformer_id` ← ★这条压在召回链路上★
- `nameplate`（新加的台账）

★这个 bug 在台账之前就已经存在★，只是没人碰到：现场只要点开任意一台
改一下轮询周期再保存，三级身份就没了 → DgaWriter 认不出这台是哪台变压器 →
**readings 停写 → 诊断流水线断粮**，而采集/北向/界面一切正常，`✓ 配置已保存`。

实测（Playwright 驱动真实页面，`devEdit(0)` → `devSave()`，什么都不改）：

```
修复前   dga_tx1  tx='',   company='',       nameplate.model=''     ← 全没了
修复后   dga_tx1  tx='T1', company='DEMO-A', nameplate.model='DEMO-SFZ9-50000/110'
```

修法：从原条目深拷贝起手，`Object.assign` 覆盖表单管的那几项，
再删掉换协议后遗留的旧协议块。

★教训★：服务端的往返闸只守服务端。"配置会不会被抹掉"要按**人实际走的那条路**
验证 —— curl 打 API 证明的是 C++ 序列化，不是浏览器提交的那个对象。
（`scripts/make_package.sh:148` 的打包转换查过了，是**改字典再整份 dump**，不是重建，安全。）

⚠️ 未做：`edge_web` 的前端回归本来就是坏的（`web_render_check.js` 自 2026-07-24 失效），
所以这条修复**没有测试守着**。补 edge_web 前端测试时，第一条就加这个。
（2026-08-13 更新：`web_render_check.js` 已重写并重新入列，但它测的是 DGA 页渲染，
**这条"浏览器提交的对象会不会抹掉配置"仍然没有测试守着**，别把两件事混为一谈。）

★仍然不许编造占位值★：没填就是 null → "—"；一台一项都没填则
`configured=false`，底栏用警示色明说"铭牌未配置"，**不排一行"—"**。
两者渲染成同一个样子，就等于让"配置漏填"伪装成"本系统就是没有台账"。
render_check [K] 守这两条，外加"底栏必须跟着当前选中的那台走"（不是 `devices[0]`）。

⚠️ 现状（2026-08-14 更新）：三台都填了**物理量**四项（容量/电压/油量/油密度）
**加型号**（用户："T2 T3 的型号和 T1 一样"）。仍然空着的是
**厂家 / 出厂日期 / 投运日期**——用户只说了型号，没说这三项。

★注意：型号 `DEMO-SFZ9-50000/110` 本身仍是我编的演示值，现在它被复制成了三份★。
一份是"待替换的占位"，三份看起来像"三台互相印证的真台账" —— 屏幕上分不出来。
唯一还能标出"这不是真台账"的是 T1 的厂家字段（"演示厂家（非真实台账，现场必须替换）"），
而 T2/T3 连这个标记都没有。★现场投运前必须换成真台账★，这条现在更要紧了。

★副作用：`configured=false` 那条分支在本机已经没有素材了★
补完之后三台全是 `configured=true`，"铭牌未配置"灰态在屏幕上再也出不来。
这不是回归（现场只填一台时它会重新被覆盖），但 render_check [K] 原来把它
和"底栏跟着作用域走"共用一个 `if`，于是**整块 [K] 跟着一起停跑而且全绿** ——
详见下面 2026-08-13 那一条。现已拆成两条各自的前提 + 未覆盖时打印说明。

**2026-07-31 追加②：页面形态已定，参照现场屏幕。**
用户给了 4 张南网在线监测屏照片作为参考。★照片只存在于会话里★，
页面清单、数据缺口表、布局约束全部落在 **`adv_edge_web/UI_REFERENCE.md`**。

要点：竖屏单列 + 顶部胶囊导航 + 固定铭牌底栏（现有横屏栅格不能直接搬）；
导航 8 项（首页/油中气体/局放/铁芯夹件/负荷/油温油位/振动/系统）；
其中**局放与振动两页现在一个点位都没有**，见下面两条。

### ~~标量预留位（绕组温度/环境温湿度/负荷等）~~ ✅ 已落地（2026-07-31）

用户拍板："绕组温度、环境温湿度、负荷这些在数据中留着位置，没数据置为 null。"

追加 10 个核心量：`oil_temp_top`/`oil_temp_bottom`/`winding_temp`/`ambient_temp`/
`ambient_humidity`/`load_current_a,b,c`/`load_active_power`/`load_rate`。
`cache_schema_version` 3→4。

- 放核心量（① 层）而非配置测点（② 层）：只有 ① 是每个盒子无条件都有的列，
  已锁定 schema 的盒子上新点会落 `extra`、没有独立列 ——"留位置"只有 ① 成立。
- ★负荷那五个是推定的★，没有「负荷」页的照片。后续 append 永远安全。
- 真实部署库升级已验证：16→26 列，bit 0..4 未动，采集未中断。

★挖出两个坑，都记在 `adv_edge_web/UI_REFERENCE.md` §3★

1. **物化视图的 SELECT 建视图时就固定了**。源表和目标表都 `ALTER ADD COLUMN`
   之后，视图照旧按老 SELECT 搬运 —— 新列在 `current_state` 里永远 NULL，
   源表有值、目标表有列、零报错、所有检查全绿。21.8 scratch 库实测确认。
   必须 `DROP VIEW` 再 `CREATE`，`IF NOT EXISTS` 救不了。
2. **`history_consumer.py` 的 `NUMERIC_COLS` 漏一个点名 = 中心静默丢弃**：
   值只留在 `points_raw`，独立列恒 NULL，无任何报错。

「加一个标量点要改哪些地方」的 8 步清单已写进 UI_REFERENCE.md，别再靠记忆。

### 局放（含噪声）/ 振动采集 —— 表结构已定，★采集与文件留存未做★

用户拍板（2026-07-31）：各自单独建表、单独存放；原始图谱/波形单独存为文件、
定期删除；**一般只把计算值传回中心**。

已落地：`center_sink/clickhouse/schema_waveform.sql` →
`center.pd_features` / `center.vib_features`，长表（`subsystem` + `channel_no`），
通道号沿用界面全局编号（通道一..十六）。

**未做：边缘侧采集 + 原始文件留存。四条约束一条都不能省**（详见 UI_REFERENCE.md §4）：

1. ★报警指向的文件不许删★ —— "定期删除"+"漏报清零"意味着某次告警的原始证据
   可能在有人去查之前就被清掉。清理器需要 pin-on-alarm 豁免。
   现在做很便宜，第一次真故障之后就补不回来了。
2. ★磁盘写满不能拖垮标量通道★ —— 卷写满 → `cache_ring` 写入失败 → 北向停摆 →
   中心失明，而每个进程看起来都健康。与已修的 MQTT 静默中断同一类。
   **写入侧要有硬容量上限**，不能只靠周期清理器。部署前 `df -h` 确认波形目录
   与 `stack.db` 是否同一文件系统。
3. ★SLA 边界★ —— 北向可追回 ≥1 个月的对象是 readings/diagnosis/两张特征表，
   **不含原始波形**。不写明，下一个人会以为波形也追得回来。
4. ★`waveform_ref` 取不到文件 ≠ 记录不存在★ —— 要显示"原始图谱已过保留期"。

另：局放通道状态里的「告警：干扰」★不等于"无故障"★，别当正常处理。

### ⏸ 设备综合评分 —— 解锁条件：**用户确定评分模型**（2026-07-31 用户："晚点再聊"）

参考界面首页正中是一个"综合评分 99 分 / 优秀"的仪表盘 + 扣分项列表。我们没有这套模型。

★真正要记住的不是"待定"，是照片里那个矛盾★：
顶部飘着红色告警条「油位感知告警：低油位，扣分1分」、局放通道九与通道十三写着
「告警：干扰」，而正中央依然是 **99 分 / 优秀**。一条真实告警被压成 1 分的扣减，
视觉上完全被"优秀"两个字盖住 —— 这正是本项目「漏报清零」红线要挡的东西。

所以评分模型定下来之前，先定死这条**渲染规则**（与模型无关，可以先实现）：
**任何 `event_alarm` 位为真时，评分区不得呈现"优秀/正常"这类结论性表述**，
应让报警状态取代评分成为该区域主体。评分可以有，但不能盖住报警。

### ★报警事件 SOE 物化 —— 唯一随历史增长的查询，已定触发线★

`api/alerts.py` 已从"扫全表"修成"按时间窗扫"（原来 `center.alert_events` 视图
把 `lagInFrame` 算在全表上，窗口函数挡住谓词下推，`hours=24` 也要读完 275,819 行）。
但它仍与**台数**成正比，是本模块唯一不满足"读取行数 = 台数"的查询。

按当前 demo 速率（17,284 行/台/天）外推：

| 场景 | 读取行数 | 预计耗时 |
|---|---|---|
| 3 台 / 24h | 11 万 | 68 ms |
| **3000 台 / 24h** | **约 5,200 万** | **约 30 s** ❌ |

**触发线：台数 × 单台日行数 × 窗口小时数 / 24 超过约 1000 万行**，就必须改成**入库时物化**：
消费端持 per-transformer 上一掩码，变化才写一行 `center.alert_soe`，查询退化成普通索引读。

★做的时候要注意的坑★（现在没做，正是因为这些）：
1. 这是改 `center_sink/ingest/history_consumer.py` —— 有 persist-then-ack 契约和
   ≥1 个月可恢复 SLA 的在产组件，还要加表 + 回填，不是"顺手做了"的量级。
2. **消费端重启后 prev 掩码从哪来**：可从 `center.current_state` 播种（已有该表）。
3. **重放/乱序**：RESUME 补投会把旧行排在新行之后，内存里的 prev 会被带偏 —— 
   要么按 (c,s,t,ts) 判序丢弃回退行，要么落库后再离线补算。

## P2 · 模型标定（诊断准确率的天花板）
> ⏸ **整体待定，解锁条件见上面「待定」一节**：**本节所有子项都需要公司真实历史故障数据，
> 没有例外**。无样本时填出来的"标定值"是伪造的依据，比空着更危险。
> （曾以为 `fault_rules` 补全是个不需要数据的例外——**2026-07-28 核查后否定**：
> 那 6 条就是 IEC 60599 Table 1 的全部，没有"21 格待补"。见上面「待定」一节。）

现准确率卡在三比值法结构性上限（实测 ~20%）。README 已列，全是"能跑但数值是占位"：
- ~~**三比值判据表补全**~~ ❌ **已核查：无事可补**（2026-07-28）。`fault_rules` 的 **6 条**
  （PD/D1/D2/T1/T2/T3）＝ IEC 60599 Table 1 全部，
  → 返回 `None`（＝"比值法没给出倾向"，**不是"确认正常"**）。
  ★2026-07-28 订正：这 6 条就是 IEC 60599 Table 1 的全部，没有"27 格待补"★，
  详见上面「待定」一节里的核查结论与实测数据。
- **告警二三级阈值标定**：一级来自标定过的 `NORMAL_BAND`；二三级是机械 ×2/×4 占位，
  **无标定依据**，须按 DL/T 722 / GB/T 7252 现场标定。
- **BPA 先验 / 贝叶斯 CPD / GNN 图结构**：全占位，须用公司历史故障数据统计。
- **Transformer/GNN 权重**：目前随机初始化，**未加载任何训练权重**。
- **center_web**：**完全空（0 文件）**，中心侧展示页面尚未实现。

---

## P3 · 边缘收尾（可缓）

### ~~D · edge_web 拆成独立进程~~ ✅ 已完成并端到端验证（2026-07-28）
> 详见 `edge_web/README.md`（设计决策、依赖方向、排障）。

**"值不值"的答案：值，而且理由与最高目标直接相关。** 原来的结论"除了目录没对齐
之外没有实际问题"漏了一条：**httplib 跑在采集器进程里，任何一个 Web 处理函数出问题
就会把采集一起带走**（之前的 502 就是 SSE 吃满线程池、Web 负载与采集抢同一进程）。
采集中断 = 数据空洞 = 漏报通道；`Restart=always` 只能缩短它，消除不了。
★而且没有折中版本★：崩溃隔离只有进程边界能给，调线程池/包异常都换不来。

**实时数据源：TODO 原来假设"改读 readings，代价是 SSE 退化成轮询"——查库后这条路是
死的**，死因比"延迟退化"硬得多：`readings` 表**没有 device_id**（按变压器三级身份建
主键，非变压器设备根本不进表）、只有 8 个量（缺 co/co2/o2/n2/total_hc/micro_water/
gas_content/oil_level）、**没有 quality/unit/description**（前端靠 quality 上色）、
还叠加 15 分钟心跳节流。`cache_ring` 好些但仍缺 quality 串与 device_stats，
**日志更是纯内存的**。结论：`/api/all` 无法由任何一张表复原 → 不走库。

**落地方案：快照文件出、Unix 套接字进。**
- 出向（高频）：采集器每次 `push_seq_` 跳变把 `stateToJson()`（＝原 `buildAllJson`
  整体搬过去）**原子写**（tmp+rename）到 tmpfs `/run/industrial_collector/snapshot.json`；
  Web 用 **inotify 盯目录的 IN_MOVED_TO**（★不能盯文件★：rename 换 inode，盯文件的
  watch 第一次之后就静默失效）。★SSE 实时性零退化★，实测帧间隔跟着 5s 轮询走，
  不是 3s 心跳兜底。另有 5s 心跳写：设备全挂时 `push_seq_` 不跳，只在跳变时写会让
  快照 mtime 冻住 → Web 误判"采集器死了"，而真相是"采集器活着、设备断了"。
- 入向（低频）：`control.sock`，四个动词 `config_get/config_set/config_patch/control`，
  一次连接一个请求。★不开 TCP★，权限即文件权限（0660），不新增网络面。
- 降级：快照缺失/过期/损坏一律 `collector_alive=false` + **points 清空**
  （★被 kill -9 留下的陈旧快照绝不当当前值显示★），写操作返回 503 且带明确原因。

**依赖方向**：`edge-web.service` 只 `After=industrial-collector.service`；
★采集器 unit 里不得出现任何指向 edge-web 的 After/Requires/Wants★ —— 反了就是
"新增故障链"而不是"消除故障链"。用 After 而非 Requires：采集器不在时 Web 照常起。

**实测**：端口归属 100% 移交（采集器监听端口数 = 0）；`kill -9` Web 进程 → 采集器
PID 不变、`cache_ring` 期间照增、Web 3 秒自愈 —— **拆分前这一刀就是砍在采集器身上**。
全部 9 个端点行为不变，`/api/diagnosis` 的"OPEN 复检单优先于最新 diagnosis"合并规则
一字未动且实测仍生效（T2/T3 仍返回 REVIEW 与当初触发的那条诊断）。
回归：`snapshot_ipc_test` 41/41。

### ★★ 联调中挖出的无声漏报通道（与拆分无关，已修）★★
`config.cpp` 的 `appConfigToJson` **漏写了三处只在解析侧被认的字段**：`dga_db`、
`alert_limits`、以及设备条目的 `company_id/station_id/transformer_id`。

后果不是"少个字段"：**Web 上点一次「保存配置」就把它们从 stack.json 静默抹掉**
（`PUT /api/config` 和 `POST /api/config/full` 都会 `saveConfig`），下次采集器重启
`dga_db.enabled` 回默认 `false`、变压器身份为空 → **DgaWriter 不再往 `readings`
落任何一行** → 诊断流水线断粮。而采集、北向、`cache_ring`、界面、日志**全部正常**。
触发条件只是"运维在页面上改了个轮询周期"。本次是我在联调中真触发了它并如实修复
（`readings` 停写约 50 分钟，`cache_ring` 未受影响，数据可从环重放补）。

- 已修：序列化补齐三处；`alertOpStr` 与 `parseAlertOp` 严格互逆（★写成 "ge"/"le"
  而非 ">="/"<=" 会让 oil_level 的"低为坏"方向在一次保存后翻掉 = 油位低到底也不报警★）。
- 已加回归：`edge_collector/test/config_roundtrip_test.cpp`（20 条，
  `make config_roundtrip_test`），并对 `config.cpp` 做了解析键 vs 序列化键的全量比对，
  现无差集。
- **规矩：`AppConfig` 新增字段时，解析与序列化必须成对改，并在往返测试里加断言。**

### ~~edge_web/test/web_render_check.js 已失效~~ ✅ 已重写并重新入列（2026-08-13）

原因不止是"片段清单搬了家"，**被测对象换了两层**：
① 装载方式：`index.html` 的 `const PAGES/SCRIPTS` → `app.js` 的
   `PAGE_JS`/`PAGE_HTML_EXTRA`，导航时才拉；
② 渲染模型：`renderPts()` / `dgaDeviceIds()` / `onDgaDevChange()` **整套删了**，
   改成 Alpine store —— 数据进 `store('rt').devices`，显示由绑定自己重算。
旧测试调的三个函数今天一个都不存在，所以它不是"断言过时"，是开跑就抛异常。

**★真正的教训不是它坏了，是它坏了二十天没人管★**
`stack.sh test` 把它 `printf` 成一行黄字"已知失效"照常打绿，于是"有一个坏测试"
变成了长期背景噪声。**一个跑不起来的测试等于没有测试** —— 而它守的偏偏是
显示层那条召回规则（[5]：无数据/质量非GOOD/无阈值一律不给绿）。
也就是说这二十天里那条规则实际上是没有人守的。
★已在 stack.sh 里写死：不许再把它降级成 printf 跳过★，跑不起来就修、修不动就删。

重写要点：
- **不再手工拼装页面**。jsdom 的 `requestInterceptor` 把静态资源指到工作树
  `www/`（不是指到 15680 —— 那是**编译进二进制**的旧副本，改了 www 不重编就测不到），
  `/api/*` 放行到真服务，于是 `boot()`/`ensurePage()` 原样跑一遍，
  **装载器本身进了被测范围**。上一次正是装载器改了而测试在自己拼装，所以测不出来。
- ★jsdom 29 没有 `window.fetch`★（只有 `<script>/<link>` 走拦截器），
  而 `ensurePage` 用 fetch 拉片段 —— 不补就是所有子页都装不上，
  且只在 `#boot-error` 里留一句话。用 `beforeParse` 在任何脚本跑之前补上。
  另：jsdom 29 也删了 `ResourceLoader`，旧写法 `extends ResourceLoader` 直接 TypeError。
- 数据入口走 `pushRealtime({points})`（SSE 消息真正的落点），不直接写 store，
  顺带把"数据到了但没进 store"这类接线错误一起测掉。
- ★空态断言不能查 `innerHTML`★：那句"无DGA设备"写在 `<template x-if>` 里，
  模板标签永远留在 DOM 上，innerHTML 任何时候都搜得到 —— 在 Alpine 下恒失败。改查渲染出的行。
- ★探针值从活阈值梯子上算，不写死★：旧版写死 `h2 阈值 [100,200,400]`，
  而 08-07 手册 v2 把它改成了 `[100,300,null,700]`，那两条断言**本该失败**，
  只是那时测试已经跑不起来。现在只写死一件事："跨过第 i 级就必须显示第 i 级"。
  顺带新增一条：★落在 `null`（未标定）级区间的值必须停在下面那一级★ ——
  `v >= null` 会被 JS 强制成 `v >= 0` 恒成立，不跳过就是全局静默升一级。
- 变异验证两次：把 `severityOf` 的"无数据→-1"改成 0 → 三条召回断言 + 告警灯当场失败；
  删掉 null 级的 `continue` → 四条分级断言当场失败。

**结果：`stack.sh test` 首次 22 通过 / 0 失败 / 0 跳过。**

### metrics_1min · 高频量长趋势聚合表
**等趋势页面需求明确再做**——当前 web 无任何历史/趋势查询入口（`/api/*` 全是当前值），
建了没消费方。仅服务**高频电气量(电流/油温)的长跨度趋势图**：90 天原始 155 万点前端
画不动，按分钟聚合降到 13 万点。★做的话必须存 min/max，不能只存 avg★——电流故障
特征是瞬时尖峰，均值会把 1 秒的 200A 尖峰抹平 = 漏报通道。气体在 readings 已是稀疏
节奏，用不上此表。

### ~~B · 按周分文件~~（已弃：被环形缓存取代）
原计划整库按周切 + 三档保留期。现在 cache 走**环形**（行数恒定、无需切分）、
readings/diagnosis 走**保留期 DELETE**（freelist 复用、稳态封顶），原方案不再需要。
保留此条只为记录决策，不再实施。

---

## 已完成

### ~~readings 加电流列（同时刻对齐）~~ ✅ 已完成 2026-07-23

低频判据表 `readings` 加 `core_current`/`clamp_current` 两列（`oil_temp` 早已在），
把**同一采样时刻**的电气量与气体凑成一行，供趋势/DS 证据比对（用户 item 3）。

**召回安全不变**：仍只有 5 特征气体缺一即整条丢；电流/油温缺失写 **NULL，绝不补 0**。
（实测 C2H2 为 NULL 的行 = 0，气体不全的行不入库。）

**双写同步**：`readings` 由 C++ `dga_writer.cpp` 与 Python `storage.py` 各建一份表，
两处 CREATE + INSERT 都改了，且各自加了幂等 ALTER（`ensureColumns()` /
`_ensure_columns()`）——老库升级时补列，已有行电流为 NULL。
> ★这两份 schema 仍是手写副本，改一处必须同步另一处★（已在两处注释里互相点名）。

**消费侧零改动**：`fetch_history` 用 `SELECT *`，电流自动进入 `latest`；
`snapshot_runner` 用 `row.keys()` 兜底读，老库没这列也不炸。

**验收**：真实栈重启 ALTER 补列 → 新行 core=15/clamp=12、老行 NULL；
老 schema 库(10列)打开自动补齐；Python 幂等重开 OK；
purge/dga 测试无回归；真实栈三进程全绿、未来时间戳 0。

**改动**：`dga_writer.{h,cpp}`、`storage.py`、`snapshot_runner.py`。

### ~~cache_ring 列的三階段冻结（配置驱动）~~ ✅ 已完成 2026-07-23

把"哪些点有独立列"从**编译期写死**改成**按階段冻结**，匹配 安装/配置/运行 生命周期：
- **① 核心量**（`cache_schema.h::CORE_POINTS`，含 5 特征气体）：编译期硬编码，恒有列。
- **② 配置测点**：现场配置阶段点表里的点，首次启动（`schema_locked=false`）按
  append-only 追加成列，冻结进 `meta.cache_columns`。
- **③ 后期新增**：正式运行（`schema_locked=true`）后才出现的点 → 落 extra。

加字段发生在**正式运行前的调试期，可暂停采集**（用户确认）——ALTER 只在构造期、
设备线程启动前执行，天然无并发。改列流程：`schema_locked=false` → 停采集 →
启动一次完成 ALTER → 改回 `true` 正式运行。

**★运行期唯一权威是 `meta.cache_columns`，不是 CORE_POINTS★**（advisor 指出）：
冻结清单随数据持久化，任何版本都用"写这行时的同一份顺序"解码，跨版本不错位。
CORE_POINTS 只用于 (a) 首次播种、(b) 加载校验。INSERT/SELECT/回读/位图全部只看
成员 `cols_`（从 meta 载入），**没有一处从 CORE_POINTS 重建运行清单**。

**踩过/避开的坑**
- **播种序**：已部署的 v2 库无 `cache_columns`，首次必须按**核心序**播种（旧行
  mask 正是按此序写的）；若按配置并集序播种，环里未上送行会错位解码=漏报。
  实测已部署库：播种后 C++ 重建 vs 独立 Python 按核心序解码，**逐字节一致**。
- **static 局部量陷阱**（advisor 提醒）：原 `SELECT_COLS`/`buildInsertSql` 的
  `static`、`pointIndex()` 的 static map 全部改成实例状态，否则绑死首个实例的清单。
- **≤63 守卫**：编译期 static_assert 改成运行期检查（冻结时列数超 63 拒绝启动）。
- **extra 撞列名**：回读合并 extra 时跳过与冻结列同名的键，不遮蔽列值。
- 中心侧映射传播**不做**：回读是名字键 JSON，中心看不到 bit 位，无需上报（advisor）。

**验收**：① 播种逐字节一致 ✓ ② 未锁定配置新点 winding_temp→追加 bit16 ✓
③ 锁定后新点→不入列落 extra ✓ ④ 损坏 meta（bit2 错）→拒绝启动并报位 ✓
⑤ 真实栈重启：cache_columns 按核心序播种、北向游标推进、未来时间戳 0。

**改动**：`cache_schema.h`(重写为核心种子+校验)、`data_cache.{h,cpp}`(列权威转
meta、free func 转成员方法)、`config.{h,cpp}`(+`cache.schema_locked`)、
`main.cpp`(采集配置点名并集 → 传入构造)。

### ~~cache_ring 多列化~~ ✅ 已完成 2026-07-23

原 `cache_ring` 是 `(…,topic,payload)` 单 JSON blob，辅助量（电流/油温/微水/CO 等
10 个）只能整条解析、不可按列查；变长 blob 又有页内碎片（实测绕 5 圈文件仍从
868K→1.24M）。改为**已知点各占一 REAL 列 + quality_mask + extra(未知点 JSON)**。

**唯一真相源**：`include/cache_schema.h` 的 `KNOWN_POINTS[]` 列清单，
建表/INSERT/SELECT/回读四处全部由它生成，杜绝改一处漏一处的静默错列。
INSERT 用**具名参数**绑定（`:h2`…），列多了顺序也不会错位。

**★漏报安全设计（advisor 指出）★**：`quality_mask` 的 bit 位 = `KNOWN_POINTS`
下标，**冻结、只增不改**。环跨版本升级留存未上送行，若重排数组，新版会用移位
的 bit 解旧行 —— 可能把不可信的 C2H2 当 GOOD 收（C2H2 是电弧判据），静默漏报。
只在末尾追加则永远安全：旧行 bit 含义不变，新 bit/新列在旧行上是 0/NULL=缺失=偏保守。
- bit=1 ⟺ 存在且 GOOD；缺失=value NULL+bit 0；坏质量=value 有+bit 0。
- 回读重建 JSON 时：**NULL 列绝不补 0**（缺失点直接不出现在 points，中心闸门丢弃）。

**v1→v2 行迁移**：老库 `CREATE IF NOT EXISTS` 是空操作，只 ALTER 补列会让老 blob
行的新列全 NULL → 回读重建成空 points = **北向静默丢未上送数据**。故加一次性迁移：
把 `payload IS NOT NULL` 的老行解析进列、payload 置 NULL。
> 第一版漏了补 `quality_mask`/`extra` 两列（只 ALTER 了 KNOWN_POINTS），
> INSERT 直接 `no such column` 全部失败 —— 实测抓到并修复。

**验收**
- v1→v2 迁移（真实库副本）：1770 行全迁移，未上送的 1766/1767/1768 带列存活，
  quality_mask=65535（16 点全 GOOD），payload 全 NULL。
- 往返重建（harness 直调 querySince→readRows，造两条边界行）：
  c2h2 缺失 → 重建后 points **无 c2h2**（未补 0）✓；
  c2h2 有值坏质量 → `{quality:BAD,value:3.3}` 带出（中心会丢）✓。
- 真实栈重启部署：24 列、payload 全 NULL、schema_version=2，北向游标正常推进，
  真·未来时间戳 0 条。

**待验**：定长列应让文件绕圈后体积封顶（旧的 868K→1.24M 增长是 JSON 碎片）。
但 `extra` 对通用非变压器设备仍变长，“体积恒定”只对纯变压器场景成立 —— 需绕多圈实测。

**砍掉的**：`unit`（每点恒定，边/中心共享隐式 点名→单位 表）、`topic`
（= device_id+"/batch"，回读时重建）。

### ~~清理老 cache 表 + VACUUM 定性订正~~ ✅ 已修 2026-07-22

环形改造只建了 `cache_ring`,没动老的 `cache` 表 —— 它已无人读写,`prune_locked()`
又被改空,会永久占盘。实测一个跑了 27h 的库,老表占 61 MB / 共 99 MB(62%)。

**改动**:`data_cache.cpp::migrateDropLegacyCache()`,构造期跑一次 ——
DROP 老表 + 尽力 VACUUM(磁盘不够两倍 / 拿不到独占锁就跳过,下次启动重试)。
★同时 `DELETE send_cursor`★:老游标是 `cache` 的**行 id**(升级前已几万),
新环 `seq` 从 0 计数,不是一个编号空间;不清它,北向排空 `WHERE seq>cursor`
会**一条不发且不报错**,3 台×5s 实测要 27h 才自然爬过 —— 归零重发(中心去重)。

**验收**:实库 98.9 MB → 21.4 MB(回收 77.6 MB);备份库跑迁移
`删 59308 行 → VACUUM 回收 77 MB`,业务表零损失;重启后北向游标从 0 正常推进。

**★VACUUM 定性订正★**(原先在环形注释和本条里写了"以后再也不用 VACUUM",不准确):

| 表 | 写入方 | 是否需要 VACUUM |
|---|---|---|
| `cache_ring` | C++ | **永不**。行数锁死,`INSERT OR REPLACE` 原地覆写,不 DELETE、无 freelist |
| `readings`/`diagnosis` | Python(带保留期 DELETE) | **日常不用**。DELETE 不缩文件但空闲页被后续 INSERT 复用,稳态封顶在"保留期工作集",不失控 |

唯一还要手动 VACUUM 的情况:**主动调小保留期或环大小时**(如 7 天→3 天、
100 万行→50 万行)。此时高水位卡在旧尺寸,freelist 堆着没人用,只有 VACUUM
能还回磁盘。这是"改参数"的一次性收尾步骤,不是日常运维。
> 环形注释里"永远不需要 VACUUM"这句,只对 cache_ring 成立,对整库不成立。

### ~~时间戳竞态(漏报通道)~~ ✅ 已修 2026-07-22

`nowIso()` 用 `std::gmtime`,它返回**全局共享的静态 `struct tm`**。该函数被
3 个设备线程 + 发布线程 + DgaWriter 并发调用,而 `web_server.h::addLog()` 的
`localtime()` **写的是同一块 tm** —— 跨线程撕裂,产出语法合法但时间错误的时间戳。

**现场证据**(stack.db,59356 条中 5 条,0.008%):

| 真实时刻(按写入进度推算) | 实际写入 | 偏差 |
|---|---|---|
| 07-21T17:20 | 07-22T17:28 | 日期 +1 天,时刻正确 |
| 07-21T22:20 | 07-22T22:18 | 日期 +1 天,时刻正确 |
| 07-21T23:50 | 07-22T23:45 | 日期 +1 天,时刻正确 |
| 07-22T02:50 | 07-22T09:54 | **+7 小时 = 本机时区** |

`+7h` 是 localtime 污染;"日期+1 时刻对"是 `tm_mday` 取自 localtime(UTC 23:xx
的本地时间已进位到次日)而 `tm_hour` 还是 gmtime 的。两种畸形都能对上。

**为什么是漏报而不只是显示错**:`snapshot_runner` 用
`SELECT MAX(reading_ts) FROM diagnosis` 当水位线。`readings.ts` 一旦被写进一个
未来时刻,水位线就被顶到那里,**期间所有真实读数都被当成"已判过"而静默跳过**。
一条坏时间戳 = 一个十几小时的漏报窗口,不报任何错。
本次 `readings` 侥幸没被撕到(倒序检查 0 次),但走的是同一个 `nowIso()`,
只是没轮到而已。

**改动**:`types.h::nowIso()` → `gmtime_r`;`main.cpp:448` → `gmtime_r`;
`web_server.h::addLog()` → `localtime_r`。

**验收**:写了竞态复现程序(4 线程取时间戳 + 2 线程打日志,120 万次)。
修复前撕裂 25789 个(2.15%),修复后 **0**。
> 第一版压测无效 —— 只让 gmtime 和 gmtime 互撞,写进静态 tm 的内容一样,
> 撕了也看不出来。必须让 gmtime 和 **localtime** 互撞才暴露。

### ~~A · 已送达水位线(北向)~~ ✅ 已完成 2026-07-22

**实现与原计划有偏离**:原打算做 token→时间戳映射 + 连续前缀水位线,
实际改成**按块等确认**——发一块(`replay_chunk`,默认 200 条)后逐个等 PUBACK,
全部确认才推进游标;任何一条超时/失败立刻停,整块不算送达。

这样**结构上就是连续前缀**:不存在"跳过缺口"这个动作,所以乱序 PUBACK
天然不构成问题。原方案要维护在途映射再算最低水位,多一层状态多一处能写错的地方。

顺带消掉了原计划的第 4 条隐患:等待发生在**回放线程**,paho 网络线程只管回调,
完全不碰 SQLite,不需要跨线程同步。

**计划外补的一条**:只在"连上时"排空不够。稳态下 broker 一直连着、新数据不断
进缓存,没人触发排空则游标永不推进 —— 表现为"什么都不敢删",磁盘照样涨。
回放线程改成带超时等待,每 `drain_interval_sec` 自查一次积压。

**改动**
- `include/config.h` / `src/config.cpp`:新增 `cache.auto_drain` /
  `drain_interval_sec` / `ack_timeout_ms`
- `mqtt_publisher.{h,cpp}`:`publishTracked()` 留住 delivery token;
  `requestDrain()`;`onConnected()` 触发排空;`replayLoop()` 定时自查;
  `doReplay()` 改为按块等确认后推进游标

**验收(真实 broker 实测)**

| 场景 | 期望 | 实测 |
|---|---|---|
| 正常连接 | 游标推进 | 200 → 400 → 800 ✓ |
| broker 断开 | **卡住** | 878 → 878,冻结 40s ✓ |
| broker 恢复 | **自动**补送,不需中心下命令 | 878 → 1478 ✓ |

**代价**:每行数据走两次北向(实时 best-effort 一次 + 排空带确认一次,不同 topic)。
计量链路可关 `auto_drain` 或调大间隔。这是刻意分工:可靠性全部由排空通道承担。

**边界**:`send_cursor` 证明的是**中心的 broker 收了并持久化**,
不证明中心应用消费入库了。broker→应用那段归中心侧(持久化订阅/消费确认)。


---

## 部署要求(A 的前提)

中心侧 broker 必须开 `persistence true`。否则 broker 一重启,边缘已认为"送达可删"
的消息就没了。**测试环境的 `mosquitto.conf` 是 `persistence false`,别直接拿去中心侧用。**

PUBACK 保证的边界:证明**中心的 broker 收了**,不证明中心应用消费并入库了。
broker → 应用那段由中心侧自己负责(持久化订阅/消费确认)。

---

## 已知缺陷(未修)

> ★2026-07-28 清理★ 本清单原先前三条(IEC104 陈旧数据 / IEC61850 报告模式 / 写入频率
> 180×)**都已经修完了**,却还挂在"未修"下,与文件开头 P0 的 ✅ 自相矛盾——照着这份清单
> 排期会去重做已完成的事。已移除,现状见 P0 各条。

- **`/api/control` 的 `stop` 无鉴权**:全局停进程,任何能访问 Web 端口的人都能调。
  ⏸ 见「待定」一节——★这条的正解可能是把 `stop` 砍掉而不是加鉴权★
  (能从网页停采集,与"采集绝不能停摆"直接冲突)。
- **告警阈值二三级未标定**:五种特征气体一级来自标定过的 `NORMAL_BAND`,
  二三级是机械的 ×2/×4 占位值,**没有标定依据**。须按 DL/T 722 / GB/T 7252 现场标定。
  ⏸ 卡真实数据,见「待定」P2。
- **61850 对象引用是演示命名**:须按厂家 ICD/CID 替换。**现场接入第一件事**,
  不换的话点表对不上 = 采不到数(不是漏报,是完全无数据,会立刻发现)。
- **中心侧算法未接线**:`center_diagnose/` 的四个模型只被自己的 `tests/test_pipeline.py`
  调用,**没有任何服务在生产路径上跑它们**。中心已经有数据(ClickHouse),但没有消费方。
  ⏸ 接线本身不难,但接上去也只是把数据喂给**随机初始化未训练**的模型,输出无意义——
  所以它实际卡在 P2 的标定数据上,见「待定」。

### 乙炔阈值修正 ✅（2026-08-05，用户"宁可误报不可漏报"）

`35/50/80` → **`0/1/5`**。四处同改：`alert_codes.h` 默认、两份 `stack.json`、
`edge_web/dga.js`；`alert_codes_test` 第 2/3 组重写（四个电平各钉一个代表值）。

**为什么原来是错的**：2321 条真实标注数据里，放电类 772 条有 **50.3%** 的乙炔
≤35 → 这一项判"正常"；低能放电中位数 31.1。且 IEEE 已在 **C57.104-2019** 废除
那张 1991 年的关键气体表（新版 C2H2 90 分位 <1 ppm），我们照搬的是撤掉的旧值。
新值 1/5 = DL/T 722-2014 两档注意值；0 = 工程判断（标准原文只对 330kV+ **电抗器**
提"痕量应引起注意"）。

实测效果：放电判"正常" 50.3% → **12.7%**（剩下的 98 条乙炔恰好=0，物理下限）；
正常类误报 0.1% → 7.8%，其中 26/740 到"异常"、12/740 到"危险"。
★"危险"这一级因此不再有区分度★——danger 调回 35 可恢复，且不增加漏报。

**一个操作上的坑**：`adv_edge_web` 每次请求重读 `stack.json`，阈值改完立即生效；
而采集器**启动时读一次**、`dga.js` 是**编进 edge_web 二进制**的。所以改完配置
不重启的话，界面按新阈值上色、掩码还是老的 —— `cross_check` 当场报不一致
（实测 T2 就是这样）。★改阈值必须连带重编 edge_web + 重启采集器和 edge-web★。

**后续（2026-08-06）定稿为 `1/5/35`**，不是上面写的 `0/1/5`：`danger` 调回 35
让"报警"这一级重新有区分度（0/1/5 之下 76% 的放电样本挤在最高档，等于没分），
`warn` 从 0 提到 1 把正常类误报从 7.8% 压回 3.5%。0<c2h2≤1 那一段并没有失明 ——
`bit0 ALERT_C2H2_DETECT` 判 `c2h2 > 0`，照样置注意位，丢的是分级不是可见性。
同批加了铭牌 `voltage_kv`，但★它不参与选阈★：warn 一律取最严那档(1)，
接上电压分档只会让 ≤220kV 的机器放宽到 5，是往漏报方向走。

### ★T2/T3 补铭牌★ ✅（2026-08-13，用户："T2 和 T3 的铭牌和 T1 是一样的"）

两份 `stack.json`（源 `edge_collector/config/` + 运行 `run/`）里 T2/T3 各填 4 项：
`capacity_kva=50000`、`voltage_kv=110`、`oil_mass_kg=18750`、`oil_density_kg_per_l=0.89`。

**★只补物理量，不补身份四项★**（`model` / `manufacturer` / `made_on` /
`commissioned_on` 仍留空）。理由：T1 的这四项是**自己标着"演示厂家（非真实台账，
现场必须替换）"的编造值**。"铭牌和 T1 一样"说的是**同型号的物理设备**，
不可能是"T2 也是演示厂家造的"。照抄等于把编造值复制成三份 ——
而复制之后它们看起来就像三台互相印证的真台账，正是本项目一直在防的那种
"漏填伪装成没有台账"的反向版本。要补身份四项得先有真台账，一句话即可。

物理量四项的出处是硬的：`capacity_kva=50000` 与 `oil_mass_kg=18750` 是
**2026-08-06 用户确认**的（见下面「绝对产气速率」那条：先给的 180 kg 是配电变
量级，与 50 MVA 自相矛盾，用户拍板按 50 MVA 主变走）；110kV 是全网一档的既有决定。

**兑现的是绝对产气速率**：`oil_volume_l` 是这条判据的线性因子，缺了整条不判。
改前 T2/T3 是「铭牌缺总油量或油密度…★这是「没判」不是「合格」★」，
改后三台一致为 21067.4 L，原因变成「没有可比对的基线」——
与 T1 同一状态（月窗基线只到 2026-08-11，还没攒够）。电平仍是 `-1`，不是回归。

★没有重启采集器★：`meta.py` 写明采集器只原样保管 nameplate、自己不用它，
两个真正的消费者（`RB.load_nameplates` / `scope._cfg`）都是**每次请求现读文件**，
所以改完立即生效。重启采集器是有记录会捅出北向静默中断的动作
（见 `mqtt-autoreconnect-silent-outage`），为一次台账编辑去冒那个险不值得。
八个字段在 C++ 侧解析与序列化都在（`config.cpp:356-361 / 501-506`），
`config_roundtrip_test` 51/51 绿，不存在「保存配置时被白名单抹掉」那条通道。

**★耐久性缺口已收口★（2026-08-13，用户选了下面的②）** —— 先记成因：
采集器**只在启动时读一次文件**（`main.cpp:493` 的 `loadConfig`，没有热重载），
`kConfigGet` 明写"读内存那份，不读文件"。而两条写盘路径都是**从内存序列化**：
  · `kConfigSet`（control_server.cpp:138）写的是客户端 PUT 回来的整份 ——
    而客户端那份是从 `kConfigGet` 拿的**内存旧值**，T2/T3 铭牌是空的；
  · `kConfigPatch`（:177）直接 `saveConfig(state_.config, …)`，而且
    `catch (...) {}` **连异常都吞掉**。改一个 poll_interval 就会整份重写。
所以：**任何一次经界面的配置保存，都会把这四个字段无声抹回空**，
表现与「本来就没填」一模一样 —— 与 `config-serializer-whitelist` 记的是
同一种无声抹除，只是成因从"白名单漏字段"换成了"内存副本比磁盘旧"。
两条收口路径：①重启采集器（最直接，但重启是有记录会捅出北向静默中断的动作，
见 `mqtt-autoreconnect-silent-outage`）；②走采集器自己的 `config_set` 把磁盘这份
整份推回去 —— 内存与磁盘一次对齐、不重启、不断北向。**用户选了②，已执行。**

**★推之前先把"内存 vs 磁盘"整份 diff 出来，这一步不能省★**
本来的推理是"磁盘 = 内存 + 本次编辑"，diff 打脸了：内存里**多**出磁盘没有的
`op_state`（每台）和 11 处 `rate_limits.*.trip: null` —— 磁盘那份是**手工维护**的，
从来没被采集器写过，所以缺了后来加进序列化器的键。方向一确认就安全了：
diff 里**没有一行是磁盘独有**（除了那 8 个铭牌值），所以推回去只会补键、不会丢键。
不做这一步就是拿一份"不知道是不是子集"的文件覆盖活配置。

`config_set` 的副作用只有 `mqtt.updateCacheConfig(c.cache)`（main.cpp:612），
而 `cache` 段两边逐字相同 → 等价空操作；**设备线程捕获的是启动时那份 `cfg`，
config_set 完全不碰采集**（main.cpp:620-632）。所以这条路不扰动任何在跑的东西。

落地实测：
  · 推后 `config_get` 与推前只差那 8 个值，`op_state`/`trip` 一个没丢；
  · 落盘文件被序列化器**规范化**（补上 op_state 与 11 处 trip:null），
    排序归一后 diff **只有 `>` 没有 `<`** —— 新文件是旧文件的严格超集，零丢失；
  · ★耐久性验证走的就是原来会抹掉它的那条路★：`config_get` 拿内存副本、
    一个字不改直接 `config_set` 存回（＝界面点"保存"），三台四项全部存活；
  · 两次推送前后 `stack.sh status` 四跳全在涨（北向 center.readings +4/+6），
    没有断流。

**★推完当场被回归抓到一条：两份 stack.json 又不一样了★**
`test_threshold_consistency.py` ① 立刻红：模板与生效的 `rate_limits` 不再逐键相等。
成因就是上面那条"规范化"—— 采集器写盘时补了 11 处 `trip: null`（以及每台
`nameplate.op_state: ""`），而**手工维护的模板没有这些键**。语义完全一样
（`.get("trip")` 两边都是 None），但那条断言是**逐键相等**，而且它就该是逐键相等：
它防的是"只改一份、下次部署把另一份盖回去"。
所以修的是模板，不是断言 —— ★以 C++ 序列化器的输出为准★，它才是这个文件的
规范形状；模板补齐 14 个键后，**`alert_limits` 与 `rate_limits` 这两段**收敛了，
以后配置保存不会再让这两段分叉。
★但"两份文件完全相同"是不成立的，别这么理解★：模板里的 `_comment`
（"全栈演示配置…"）序列化器根本不写，生效文件从来没有这个键 ——
两份文件只在**被断言守着的那两段**上收敛，其余部分永久有差。
★这条值得记：任何一次经采集器写盘，都会把手工模板与生效配置的"隐性差异"变成显性失败★
—— 这次是好事（测试当场抓到），但如果模板里有序列化器**不认识**的键，
规范化就会把它无声丢掉，那一侧没有测试守。

**★顺手挖出：一条测试因为数据变了而停跑，而且全绿★**
`render_check [K]` 原来是 `if (cfg.length && unc.length) { ①底栏跟着作用域走;
②未配置要明说 }`。三台全部 `configured=true` 之后 `unc` 为空 ——
**整块不跑**，连①这条与 configured 毫无关系的断言也一起消失，输出照样是全绿。
失败会喊，停跑不会。已拆成两条各自的前提：①改用"铭牌型号能区分"当素材
（T1 有型号、T2/T3 没有），②没素材时照 [M] 的先例**打印未覆盖说明**。
变异验证：把①的 `!np.includes` 改成 `np.includes`，当场报
「★切到 T2 后底栏还挂着 T1 的型号★」——证明它真的在跑、也真的在判。

★上面这个预判第二天就应验了（2026-08-14，用户"T2 T3 的型号和 T1 一样"）★
三个 model 一样之后 `otherDev` 变 undefined，①又要打印"无素材"停跑。
★两次栽在同一个地方，共同点是：拿"当前数据恰好有差异"的某个**单字段**当支点★，
而台账在同型号机群上**本来就该**长得一样。所以这次不再挑字段，改成两条：

- **ⓐ 逐台核对**（每台都跑，永远有素材）：选中谁，底栏就必须显示**谁自己的**
  每一项非空台账，且★不能出现只属于别台的值★。后半句直接挡"底栏读 devices[0]"。
- **ⓑ 两台底栏文本必须不同**（有区分素材时才判，没有时打印说明）。
  完全同型号同批次的两台没有任何铭牌字段能区分 —— 那是台账的固有性质。

变异验证（这次的关键）：把 `App.vue` 的 `np()` 改成读 `scope.devices[0]`，
ⓐ 当场报「选中 T2，底栏却出现了只属于别台的值 ["演示厂家…","2002-08-01"]」。
★旧的 model 版断言在今天这份数据上已经抓不到这个变异了★（三个型号相同），
换法不是锦上添花。

**★然后用户一句话把这个循环彻底终结了：「底栏应该有变压器名称或者 ID 啊，
这个应该是不一样的」★**（2026-08-14）

对，而且这**首先是个产品缺口**，不是测试问题：底栏原本只有 公司 / 站点，
没有变压器号 —— 一个盒子挂 N 台时，它在描述"当前这一台"却不说是哪一台。
同型号机群上尤其致命：三台的型号/容量/电压/油量逐字相同，
**切没切台在屏幕上没有任何痕迹**。（基础版 `edge_web` 的 `dga-nameplate`
一直是 `company/station/tx`，早就带着 tx；缺的只有高级版。）

已加 `data-testid="np-transformer"`，★放在 `configured` 分支之外★ ——
铭牌没配也必须知道自己在看谁，那正是最需要看清的时候。
样式做成主色标牌，四主题实测对比度 day/bright 10.80、dusk 9.01、night 10.20（≥4.5 门槛）。

于是 [K] 多了永久有效的 ⓒ：**变压器号是唯一保证逐台不同的东西**，
型号/容量/电压/油量都可以逐字相同，只有 identity 不会。
"拿某个恰好有差异的字段当支点"这个循环到此结束。
变异验证：把它改成读 `scope.devices[0]` → 「选中 T2，底栏的变压器号却是 T1」当场红。

### ★新增「诊断」页（/diag，:15681 第 8 个 tab）★ ✅ 已落地（2026-08-12，用户提）

用户："加一个 tab 页，诊断，将诊断需要的放在里面，比如三比值、产气速率等等。"
四块内容：最近一次判别结论 / IEC 60599 三比值 / 四窗口产气速率 / 未关闭复检单。

- ★一行判据都没自己写★ 三比值调 `recall_first_triage._ratios` +
  `iec60599_table.get_fault_code`，速率整份交给
  `rate_baseline.evaluate_device` —— **与真正在跑的流水线是同一份代码**。
  `common/alerts.py` 那份第二报警评估器是没办法（前端要逐点上色而掩码是按类别的），
  ★不是范式★；这里判据是纯函数 + 只读查询，直接调即可。
  在 diag.py 里手算 `r1 = c2h2/c2h4` 就是造第三份口径，分叉时不报错，
  表现是"页面说 T2、复检单说 D1"。
- ★只读，而且必须只读★ `SqliteStore` 是读写连接还会 `makedirs`；web 进程不该
  持有写句柄（与采集器/判别服务共用 stack.db，web 又是最容易被反复刷新的）。
  所以用 `_ReadOnlyStore` 鸭子壳 + `db.connection()`（`mode=ro`）。
  `evaluate_device` 全程只用 `store.conn` 做 SELECT，已逐行确认；
  ★哪天它开始写库会当场抛 readonly，而不是静默污染现场库★。
- ★"没判过"必须与"判过且正常"分开，这一页全是这个问题★
  `get_fault_code` 返回 `None` 的含义是「三个比值落不进表里任何一条规则」
  （低浓度时常见，现网三台此刻就是），**不是"正常"**。页面显式渲染成
  「比值法未给出倾向…这不是"正常"」。速率同理：没有基线 = 不可判，逐点带 reason
  并**逐条显示出来**，不折叠 —— 折叠起来"没算"就伪装成了"没超"。
- 复检单口径 `status != 'CLOSED'`，★与 `/api/home` 逐字一致★。写成
  `= 'OPEN'` 的话，将来多一个中间态会漏掉，表现是"首页角标 3 张、点进去只有 1 张"。
  ★速率结论只在这张表里露头★（不占报警掩码的位，见 rate_baseline.py 顶部），
  页面不列它就等于把速率判据的全部产出藏了。
- 新增 `db.connection()` 与 `scope.identity_of()`（后者返回三级身份三元组；
  ★三项缺一不可★，只给 transformer_id 会在多站点盒子上跨站取到同名变压器）。
- 回归：contract 加 `diag` 端点；`render_check` 新增 **[N]** 组 —— 验的不是
  "有几行"，而是**接口判为不可判的那些点，页面有没有把原因说出来**，
  以及不可判绝不能画成绿。变异验过：抹掉 reason / 把"这不是正常"改成
  "比值参考"，两条各自报错。

### ★GasBars 少一条刻度线 + 刻度线改用颜色区分★ ✅ 已修（2026-08-11，用户报）

`adv_edge_web` 首页柱状条只画了 **warn / alarm 两条**竖线。第 4 级"停运"进来
（2026-08-07）之后满刻度从 `danger` 改成了 `trip`，**`danger` 这一级就再也没有线了** ——
偏偏它是中心侧筛高危依赖的那一档（`bit24`）。现网 `c2h2 / co / total_hc` 三行
都标了 `trip`，也就是这三行各少一条。★少一条不报错★：屏幕上只是看起来"阈值就两档"。

- 区分方式由**宽度**改成**颜色**（用户定）：三条线宽度完全相同，颜色即该级的
  报警语义色（橙 `--orange` / 红 `--red` / 紫 `--purple`），与柱子填充同一套。
  原来是"细线=注意、粗线=异常" —— 粗细只有两档可用，加进第三级就没有第三种粗细，
  何况 1px 与 2px 在壁挂屏一米开外分不出来。★这里用颜色不构成"只靠颜色传信息"★：
  三条线从左到右天然有序，**位置**就是不依赖色觉的第二通道。
  （★不能拿右侧 `.lim` 列当第二通道★：它把未标定的级跳过而不是留空位，
  h2 的 `>100/300/700` 与 ch4 的 `>120/400/1000` 长得一样，而第三个数一个是
  `trip` 一个是 `danger`。**要不要把它改成四格定位、缺的写 `—`，待定**——
  用户这次只提了刻度线，没动它。）
- ★可见性折腾了三轮，最后是**结构解**：填充比轨道矮一截（`--gutter: 4px`）★
  线和填充共用那三个色，值越过某一级、填充变成该色，那条线就融进填充里
  **恰在最要紧时消失**。三轮如下，★后两轮都是用户在现场看出来的、测试全绿★：
  1. 加一圈 `--on-primary` 描边 → 用户否：描边+色芯读成"两条白竖线夹一点颜色"，
     一根刻度看着像两根，而刻度的全部意义就是"阈值在这个位置"，读成两根 = 读错位置。
  2. 同级撞色就把那条线翻成 `--on-primary` → 用户报"warn 时看不到"。量出来
     白压 `--orange` 只有 **2.22:1**（`--on-primary` 是给深蓝 `--primary` 配的，
     浅主题下是纯白，而橙是唯一的**亮**填充）。
  3. 改成 warn 翻黑 → 用户报"danger 时的 tick 看不见"。★这一条推翻了整个思路★：
     前提"电平 L 的填充只与第 L 条线撞色"**是错的** —— 它盖住的是**所有 ≤L 的
     线**。四套主题 × 五种背景（空轨道 + 四级填充）逐格量，**16 个不达标**，
     最刺眼的是「紫填充上的红色告警线 1.53:1」和「day 空轨道上的橙色注意线
     1.95:1」—— ★后者连盖都没被盖就已经看不见，翻色根本救不了★。
  根因：一条 2px 细线要同时压在亮度 .87 的空轨道和 .07 的紫填充上，
  **任何单一平色都不可能同时与两端拉开对比**。是结构问题，不是选色问题。
  终解：填充顶部对齐、底部留 `--gutter` 空槽，刻度线仍是满高 →
  每条线的底端永远压在轨道底色上，背景只剩一种，四级语义色原样保留。
  ★所有 `.lv-* .tick-*` 翻色规则已全部删除★，不再需要。
  剩下的唯一对比问题是"线 : 轨道底色"，只有浅主题的橙不达标，另配一支压暗的
  `--orange-ink`（theme.css；★`--orange` 是色块用的，不能动★ —— 色块面积大、
  它自己就是背景，没有这个问题）。现值 3.03–8.95:1，四套主题全部达标。
- ⚠️ ★撞色墨用 `var(--border)`，12 格里 8 格对比度不达标 —— 已知取舍，等调 --border★
  用户定：被填充盖住的刻度线翻成**轨道边框同色**，让它读成"刻度/框架"而不是
  又一个报警色；不达标的部分"回头调 `--border` 的色值"。实测（线 : 该级填充）：

  | 主题 | `--border` | 橙填充 | 红填充 | 紫填充 |
  |---|---|---|---|---|
  | day | `#DDDDDD` | **1.63** | 3.61 | 5.52 |
  | bright | `#0A0A0A` | 8.92 | 4.28 | **2.16** |
  | dusk | `#535353` | **2.93** | **1.54** | **2.69** |
  | night | `#5D5D5D` | **1.43** | **1.43** | **1.01** |

  ★night 那三格 1.01–1.43 是"几乎完全同亮"★，屏幕上就是没有那条线。
  搜过全灰阶（0–255）能同时对三种填充 ≥3:1 的取值：
  **day 和 bright 无解**（橙 .48 与紫 .07 之间没有一个灰能同时拉开），
  dusk 只有 `#000000`–`#262626`，night 只有 `#000`–`#0C0C0C` 或 `#D1D1D1`–`#FFF`。
  ★所以"调 --border 色值"救不了 day/bright★ —— 那两套要么接受，要么让墨色跟
  填充明暗走（橙填充用黑、红紫用白，可做到 4.55–9.46:1，代码 git 里有）。
  ⚠️ `--border` 还是**全站边框色**，改它会动到所有卡片/表格的框线，不只这里。
  `render_check` [M3] ⑥ 把这 8 格逐条打印成对照表（★不失败★，这是唯一一处
  降级成打印的可见性判据），调色时照着它重量。

- ★右侧阈值列改成四格定位、未标定写 `—`★（用户定）原来是"有值才拼上去"，
  于是 h2 的 `>100/300/700` 与 ch4 的 `>120/400/1000` 长得一样，而第三个数一个是
  `trip` 一个是 `danger`。**槽位是这一列唯一能表达"哪一级"的手段**，一个都不能省。
  这与柱子上"未标定的级不画线"不矛盾：线画在轴上，位置本身就是级。
  列宽 132px + `nowrap`，现网最长 119px（`>2500/4000/10000/—`），
  ★只剩 13px 余量，再多一位数就被 CSS 悄悄裁掉★ —— [M3] 量 `scrollWidth` 守着。
- 顺带修的两处同族坑：① 刻度线改成**遍历 warn/alarm/danger 逐级生成**，不再一级一个
  变量 —— 梯子加一级就得记得加变量+DOM+CSS，漏掉不报错，这次就是这么漏的；
  ② 判 `!= null` 不判真假，`b.warn ?` 会把合法的阈值 `0` 当成"没标定"悄悄丢掉
  （同本文件早先 `else if (b.alarm)` 那条）。两头都加了边界守卫，贴着 0% / 100%
  的线压在边框上读不出刻度，不画。
- 回归：`adv_edge_web/test/render_check.js` 新增 **[M3]** 组 —— 期望条数与阈值列
  文本**都从 `/api/home` 的阈值现算**（阈值现在是生成的，写死下次调阈值就假失败），
  并钉住「宽度只能有一种」「三色两两不同」「颜色就是该级的填充色」「一条都不许有
  描边」「满填充下没有任何一条线与脚下的填充同色（含 `lv-trip`）」「阈值列不被裁」
  「至少有一行画满 3 条」。最后那条防的是前面全绿、而核心场景（danger 那条线）
  根本没被覆盖。★变异测试验过不是空断言★：删掉 danger 项 / 把 alarm 线改成蓝 /
  撤掉一条相消规则 / 把描边加回来 / warn 线改回 `--on-primary`，五种改法都各自
  报出对应信息。
  ★"与填充不同色"这条太弱，已升级成量对比度★ 白压橙"颜色确实不同、人眼确实
  看不见"，旧断言当时是绿的。现在 [M3] ⑥ **四套主题逐一量**「线 : 轨道底色」，
  低于 3:1 即失败；★并且量"空槽还在不在"★ —— 有人把 `.fill` 改回 `height:100%`
  的话，对比度那条依然全绿（轨道底色没变），但线在越限行上又被盖没了。
  ⚠️ 量空槽要用 `clientHeight` 不能用 `getBoundingClientRect()`：后者含 1px
  上下边框，`height:100%` 的填充也会"矮 2px"，这条自己先假绿过一次。
  另留一条"不许透明"：写 `var(--未定义令牌)` 会让 background 整条失效回落到
  `transparent`，线不是变色而是消失，CSS 不报错 —— 2026-08-11 真发生过一次。
  ★判透明别用"以 `, 0)` 结尾"★：`rgb(0, 0, 0)` 正好也以 `, 0)` 结尾，纯黑会被
  误判成透明（这条自己就先假失败了一次）。只有 rgba 的第 4 个分量才是 alpha。

### ★阈值只剩一个编辑入口★ ✅ 已落地（2026-08-11，用户"只改一个地方，编译时就能全部改过去"）

`standards/limit_policy.json` 改名为 **`custom_limit_policy.json`**，新增 `own_limits`
块 —— 全系统阈值的**唯一编辑入口**。`scripts/gen_alert_limits.py`（挂在 CMake 的
`alert_limits_gen` target 上，编译前自动跑）生成三处：
`alert_limits.gen.h` / `config/stack.json` 的 alert_limits 块 / `alert_limits.gen.js`。
用法见 `standards/README.md` 开头那一节。

此前这四份各写各的，靠 `test_threshold_consistency.py` **事后**对账 —— 它确实抓到过
三次漂移（08-06 两次、08-11 一次），但事后意味着中间那段时间现网真在按两套数判。
该测试不删，新增 ⑥ 组跑 `--check`，守的变成"有没有人绕过生成器手改生成物"；
② 组也从"生成物缺哪些点"改成"`dga.js` 用 `G('x')` 引用了哪些点"，更近一层。

**零行为变化已证明**：2333 行夹具的掩码逐行比对，重构前后完全相同。

### ★乙炔改 0.3/1/2/5 + 手册抄录订正★ ✅（2026-08-11 用户定）

★先是订正一处抄录错误★：`source/dga-handbook-v2.json` 的乙炔行 2026-08-07 抄错了 ——
**手册原文三个电压档同为 0.5/1.0/2/5**（乙炔是全表唯一不随电压分档的点位），
而我抄成 ≤220kV 档 `1/2/3/5`、特高压档 `0.5/1.0/3/5`，两处都往**松**的方向错，
并据此生效了 4 天。对着 `raw/dga-threshold-handbook-v2.md` 逐格重核，其余点位全部一致。

生效梯子 `0.3/1/2/5`：上三级来自手册，**`warn=0.3` 手册里没有**，是按实测压的 ——
2321 条标注样本、放电类 772 条：`warn=1` 漏 136 条(17.6%)/误报 3.5%；`0.5` 漏 125/4.3%；
`0.3` 漏 116/5.1%；`0` 漏 98/7.8%。天花板 98 条是乙炔恰好等于 0.0 的样本。
★这是唯一一次动召回的乙炔改动★（此前几次 warn 都留在 1）。

**⚠️ 换阈时刻 `2026-08-11T13:34:50+07:00`**（08-07 那次是 `15:55:05`）。

### ~~⚠️ SOE 抖动升级到 bit24~~ ✅ 已修（2026-08-13，用户选"做在 SOE 派生层"）

见下面「★SOE 复位保持（去抖）★」一节。实测 T2 近 6 小时 **2159 → 2** 条，
全量视图 **135,430 → 33** 条，而 08-11 那几条真事件一条不少。

### ★所有阈值改按《手册 v2》★ ✅ 已落地（2026-08-07，用户"所有阈值，优先按手册 v2 来啊"）

改了 6 个点位的四级梯子，展开机器是新增的 `standards/handbook.py`，
逐级规则写在 `standards/custom_limit_policy.json`（`handbook_adoption` /
`ladder_monotonic` / `never_relax.per_level`）。数值表与依据见
`ALERT_CODES.md` 的「★所有阈值改按《手册 v2》★」一节。

| 点位 | 原 | 现 |
|---|---|---|
| `c2h2` | 1 / 5 / 35 / — | **1 / 2 / 3 / 5** ← 全系统第一个可达的第 4 级 |
| `h2` | 100 / 700 / 1800 / — | **100 / 300 / — / 700** |
| `total_hc` | 150 / 300 / 500 / — | **150 / 300 / 500 / 700** |
| `co` | 350 / 570 / 1400 / — | **350 / 570 / 1200 / 1600** |
| `micro_water` | — / 25 / 35 / — | **— / 25 / 35 / 50** |
| `co_over_co2` | — / 0.10 / 0.33 / — | **— / 0.10 / 0.25 / —** |

**★召回一个数都没动★** 2321 条真实标注样本上，故障行被判 0 级仍是 67 条
(4.2%)、正常行判 ≥1 级仍是 63 条 (8.5%)，与改前逐位相同 —— 因为 `warn`
一格全部保留了既有的更严值。变的只是分级：故障行判 ≥3 级 59.0% → 77.1%，
正常行 0.8% → 2.4%。**零行降级**，零行破坏 `alarm ⊆ warn`。

**★仍未做（这一项没有覆盖到的）★**

- ~~**T2 / T3 的铭牌 `voltage_kv` 是空的**~~ ✅ 2026-08-13 补齐（用户："T2 和 T3
  的铭牌和 T1 是一样的"）。三台现在都是 `voltage_kv=110`，不再靠"缺字段时按
  T1 的梯子判"。★注意这一项目前是**记录**而非生效项★：选阈仍走
  `custom_limit_policy.json` 的 `fleet_voltage_kv`（全网一档），
  `standards/resolver.py` 依旧没有调用方 —— 见下一条。
- ~~**按台分档**~~ ✅ a/b/c 三阶段均已落地（2026-08-14，见下三节）。
  ★但现网三台都是 110kV，实际生效值与全局逐字相同★ —— 改的是结构，
  真正的行为差异要等非 110kV 的机器进来才出现，届时无需改代码、只改台账。
- **`oil_temp` 挂起**：手册按冷却方式分档，铭牌里没有 `cooling_mode`。
- **产气速率没改**：手册是 μL/L·周 + 2h 短时增量，换窗口是结构改动（见下）。

**⚠️ ★换阈值时刻 = `2026-08-07T15:55:05+07:00`（UTC 08:55:05）★**
`industrial-collector` / `edge-web` / `adv-edge-web` 三个服务在这一刻重启。
这个时间戳是**唯一**能把这次换阈引发的 SOE 与真实物理事件区分开的依据 ——
`center.alert_events` 是 diff 出来的，两者在库里长得完全一样。

换阈前预估：归档 93,013 行（11.7%）的乙炔会由第 1 级升到第 2 级。
**实测（重启后 6 分钟）：T2 产生 37 条 SOE，T1/T3 为 0** —— 与预估的
"每台一次"不同，见下面这条新挖出来的缺陷。

### ★换阈后当场挖出：阈值落在信号振荡带里 → SOE 抖动★（2026-08-07，未修）

T2 的乙炔在 **1.66 ~ 2.26** 之间来回摆，而新的 `alarm = 2` 正好落在中位
（50% 的读数在 2 以上）。结果 `event_alarm` 的 bit1 **每 10 秒翻一次**，
`center.alert_events` 每 20 秒吐出一对「置位/复位」，**不会停**。
换阈前当天 T2 的 SOE 是 0 条，换阈后 6 分钟 37 条。

★这不是乙炔特有的，也不是手册 v2 引入的★ —— 是报警链路里**从来没有滞回
（hysteresis / 死区）**这一层：任何量只要稳态值贴着某一级阈值，都会这样抖。
以前没暴露，只是因为没有阈值恰好落在某个量的振荡带里。

后果分两面：
- 现场：告警列表被同一条刷屏，真事件被淹掉 —— ★「天天都在告警」＝「从不告警」★
- 存储：`alert_events` 是随历史增长的那张表，抖动会让它按最坏速率膨胀
  （见本文件「★报警事件 SOE 物化★」一节定的触发线）

**待定**：滞回该做在哪一层。做在采集器（掩码带死区）会让掩码不再是当前值的
纯函数，`evaluateAlerts` 的无状态性没了；做在 SOE 物化那一层（连续 N 拍才算
一次跳变）不动判据，但要给 `alert_events` 加状态。★要用户定★
（2026-08-13：用户选了后者，见下面「★SOE 复位保持（去抖）★」。）

注：T2 是模拟器的正弦数据，真实设备的气体不会这样规律地摆 —— 但机制是真的，
任何稳态贴阈的量都会命中。

### ★SOE 复位保持（去抖）★ ✅ 已落地（2026-08-13，用户"做1吧"）

**做法：diff 的不再是原始掩码，而是「最近 N 拍的按位或」**（`groupBitOr` 开窗）。
置位当拍立即透出，复位要连续 N 拍都不再置位才认账。`SOE_HOLD_SAMPLES = 5`。

**★非对称，而且必须非对称★** 延迟任何一次"进入报警"都是漏报方向，所以 SET 一拍
都不等；只有 CLEAR 要等。这个常数往大调只会让"恢复正常"晚几拍显示（误报方向），
永远不会让报警晚出现 —— 调它是安全的，这一点值得写在脸上。

**★按"拍"不按"秒"，而且这不是将就★**
ClickHouse 21.8 的 `RANGE + INTERVAL` 帧对 `DateTime64` **未实现**（实测直接报错），
只能用 `ROWS`。一开始我把这当成被迫的妥协，其实方向反了：定成"5 分钟"在
**真机色谱一小时一拍**的节奏下等于下一拍就放行、完全不过滤，只在 5 秒一拍的
模拟器上有效；"连续 5 拍正常"在任何采样节奏下都是同一句话，也是仪表行业的通用写法。
N=5 的依据：T2 的"连续未置位"游程实测只有 2 和 3 拍两种（近 2 小时 139+220 段），
N=4 就够跨过去，取 5 留一拍余量。

**★两处实现必须一起改★** SOE 派生逻辑写了两遍：`schema.sql` 的
`center.alert_events` 视图（人工排查）+ `api/alerts.py` 的内联 SQL（页面，
视图挡谓词下推所以不能直接用）。只改一处的表现是"页面清爽了、人工排查还在刷屏"，
两边都不报错。新增 `center_web/test/soe_debounce_check.py` 守这条：
在**一次性数据库** `center_soe_test` 上灌人工波形，两段 SQL 都**从源文件抠出来跑**
（不在测试里另抄），期望值由一份独立的 Python 参考实现给出 ——
只对比"两段 SQL 彼此相等"是不够的，两边一起写错时它照样绿。
波形四段各钉一条性质：抖动段只出 1 条 SET／真复位段 CLEAR 必须出现／持续报警的
SET 必须在第一拍／相邻两拍换位时两个位都要在（★`groupBitOr` 不是 `max`★，
`max(2, 16777216)` 会把 bit1 悄悄吞掉）。
变异验证：alerts.py 的常数改 6 而 schema.sql 不动 → 3 条断言红；
视图把 `groupBitOr` 换成 `max` → 2 条红。

**★其实是三处，第三处最容易忘：线上部署态★**
`schema.sql` 写的是 `CREATE VIEW IF NOT EXISTS` —— 对**已存在**的视图它是
**静默空操作**。重跑整份 schema.sql 不报错、不生效，线上留着旧的无去抖版本，
而文件里明明是新的。（同 `clickhouse-mv-frozen-select` 那条"物化视图冻结 SELECT"
的普通视图版；视图是派生的，`DROP` 不丢数据。）
所以测试加了 ①′：拿 `SHOW CREATE VIEW` 与 schema.sql 对账（保持窗的 N 与
`groupBitOr` 都要在）。变异验证：把线上视图退回旧版 → 2 条红。

**实测效果**（都不是估算）：
| | 去抖前 | 去抖后 |
|---|---|---|
| T2 近 6 小时 | 2159 | **2** |
| `center.alert_events` 全量 | 135,430 | **33** |
| 页面 24 小时窗 | 满屏 | **0（空态）** |
| 页面 72 小时窗 | 满屏 | **9 条真事件**（08-11 的 T1/T2/T3 跳变，一条不少） |

**★纠正一处我自己说错的★**：一开始我把存储也算进理由（"一个月 26 万条"）——
错的。`alert_events` 是**视图，不落表**（schema.sql 与 alerts.py 的注释都写着），
去抖省不了任何字节。理由只有一条，但这一条足够：
★同一条事件把真事件刷没了 —— "天天都在告警" ＝ "从不告警"★。
（TODO 里那条"物化成 center.alert_soe"的触发线说的是**将来**的表，现在还不存在。）

**顺带被迫做对的一件事：空态**
去抖生效后 24 小时里**没有事件才是常态**，于是两条老断言当场红了：
`contract_check` 要至少一行才能核字段名、`render_check [E]` 直接断言"必须有行"。
后者本质上是在要求"现场必须一直有报警"，改法不是放宽而是换靶子：
★空态与故障态必须分得开★ —— 报警页加了显式空态（`data-testid="alert-empty"`），
把去抖规则写在脸上（"置位当拍即报，复位要连续 5 拍"），
否则一次被压掉的抖动会被值班员当成系统漏了事件。
`contract_check` 则改为下钻单台 + 720h 窗（`hi` 允许），★没有把"数组为空"降级成通过★
—— 那等于把契约校验关掉。

### ★四份阈值对账★ ✅ 测试已加，但当场抓到 5 项待决（2026-08-07）

`alert_limits` 有四份消费者：① `alert_codes.h` 默认 ② `config/stack.json` 模板
③ `run/stack.json` 生效 ④ `edge_web/www/assets/dga.js`。
★④ 编进 edge_web 二进制、不读配置★，漂了的表现是同一个值 :15680 与 :15681
画两种颜色 —— 不报错，只是颜色乱跳，然后没人再看颜色。

2026-08-06 一天内**手工**撞见两次（`total_hc` 500/600、`gas_content` 5/8），
说明不是偶发。既有的 `cross_check` 只对账 C++ 掩码与 adv_edge_web，
★dga.js 那份不在任何对账范围内★。

新增 `edge_diagnose/tests/test_threshold_consistency.py` +
`edge_collector/test/alert_limits_dump.cpp`（C++ 侧的值由它吐，
★不在 Python 里重写"配置覆盖默认"的合并语义★）。它分两类报差异：
**值矛盾**（两边都有值却不等，一定是错）与**缺级**（一边有第三级、一边未标定）。

**⚠️ 首次运行抓到 5 项「缺级」，方向待定**：

| 点位 | 生效配置 / 编译期默认 | dga.js |
|---|---|---|
| micro_water | >=25/35/**未标定** | >=25/35/**50** |
| oil_temp | >=85/95/**未标定** | >=85/95/**105** |
| oil_level | <=10/5/**未标定** | <=10/5/**2** |
| core_current | >=100/300/**未标定** | >=100/300/**1000** |
| clamp_current | >=100/300/**未标定** | >=100/300/**1000** |

两边都是**有意**的决定，只是没对上：`ALERT_CODES.md` 明写"未标定第三级的量
danger 写 null"；`dga.js` 明写那些三级是"按一级 2 倍/4 倍机械外推的占位值"。

★这是显示口径之争，不是召回之争★：第三级与第二级同在 alarm 掩码里，
`alarm ⊆ warn` 不受影响，bit24 只承载关键气体 —— 两个方向都不影响漏报。
争的是"占位的第三级到处都有"还是"哪儿都没有"。**要用户定**，
在定下来之前 `stack.sh test` 会是 19/1/1。

### 相对产气速率（DL/T 722-2014 总烃 >10%/月）✅（2026-08-06）

导则"注意值 + 产气速率"两条腿的后一条，补上了一半。

| 改动 | 位置 |
|---|---|
| 判据（纯函数） | `shared/rate_rules.py::evaluate_point_relative` + `TOTAL_HC_PARTS` |
| 绝对产气速率 | 同文件 `oil_volume_l` + `evaluate_point_absolute_gas`（见下一节） |
| 第三个窗口接进定时任务 | `rate_baseline.py`：`evaluate_device` / `_reason_text` / `run_once` |
| 阈值 | 两份 `stack.json` 的 `rate_limits.relative_monthly` + `relative_min_delta_ppm` |
| C++ 原样往返 | `config.h::RateLimits`、`config.cpp` 解析**与**序列化成对 |
| 回归 | `test_gas_levels_and_rate.py` ⑤（+⑥ 里的整链路），`config_roundtrip_test` ③‴ |

**三个整合点，漏掉任何一个都是"算得对、什么也不发生"**（不报错、日志也正常）：
`run_once` 的 `hit` 列表、`_reason_text` 的窗口清单、`load_rate_limits` 的
"三段全空才算无可判之项"。⑥ 组专门造了第二台设备 T8 走完整条链路钉这三个点。

**导则免责条款没有按字面落地**："对总烃起始含量很低的设备不宜采用相对产气速率"
→ 若做成"基线低于 X 就不判"，总烃 5→20 ppm/月 的机器会在绝对值、绝对速率、
相对速率三条判据下**同时失明**。噪声在增量里不在基线里，所以改判增量
（`relative_min_delta_ppm=2.0`）。作用域可算：只在总烃基线 <20 μL/L 时才起作用。

### 绝对产气速率（DL/T 722-2014，mL/天）✅（2026-08-06，用户提供铭牌值）

用户给出铭牌上的 **油重 180 kg、油密度 0.89 kg/L**，导则"注意值 + 产气速率"两条腿
至此补齐。铭牌加 `oil_mass_kg` / `oil_density_kg_per_l` 两个字段，走了与 `voltage_kv`
同一条九层链路（结构体+`empty()` → 解析**与**序列化 → 往返断言 → 两份 stack.json →
`scope.py` → `contract.py` → `types.gen.ts` → `App.vue`）。

★单位写进字段名★：导则的公式用 t 与 t/m³，铭牌标的是 kg 与 kg/L。
`0.89 kg/L = 0.89 t/m³` 是恒等式而 `180 kg = 0.18 t` 不是 —— 两个数一个要换一个不换，
叫 `oil_mass` 迟早有人"顺手都换了"。改写成 `V[L] = m_kg/ρ_kg·L⁻¹`，除法只做一次。

★这是全系统唯一按台算的判据★，油体积是线性因子：同样月涨 406.5 ppm 总烃，
202 L 的机器 γa=2.74 判正常、33708 L 的机器 γa=457 判命中，**差 167 倍**。
所以铭牌把 180 kg 填成 180 t 不会报错，只会让这条判据永不触发 ——
回归里专门钉了"γa 对油量严格线性"和"缺油量必须 -1 不表态"两条。

**★台账一度自相矛盾，已订正★**：用户先给的 180 kg 是**配电变压器**的量级
（约 50~100 kVA），而 T1 的 `capacity_kva=50000`（= 50 MVA，型号 SFZ9-**50000**/110
与 `voltage_kv=110` 都在印证同一件事）。两者不可能是同一台设备。
用户确认按 50 MVA 主变走，油重定为 **18750 kg**（体积 21067 L ≈ 21.1 m³）。

订正前后这条判据的灵敏度差 100 倍：

| 油重 | 体积 | 总烃 6 mL/天 等效 | 对比 IEEE 30 ppm/天 |
|---|---|---|---|
| 180 kg | 202 L | 29.7 ppm/天 | 基本等价，形同虚设 |
| **18750 kg** | **21067 L** | **0.285 ppm/天** | **严 105 倍** |

★所以回归里不写死油量★：`V` 从 stack.json 读、断言只验"体积=质量/密度"这条算术；
"γa 对油量线性"那条对比用**显式**的 202L / 33708L，不用 T1 当下填的数。
台账改一次就得改一次断言的话，改断言的人未必知道它原本在防什么。

T1 剩下的型号/厂家/投运日期仍是我编的演示值，现场必须替换。

**还差的**：`min_days_monthly` 现在是 7 天，而导则的 Δt 指例行色谱周期（通常一季度）。
在线监测每 15 分钟一个点，用 30 天窗是合理的近似，但若现场改成人工季度取样，
`monthly_window_days` 要跟着调。

---

## ★手册 v2 落地：四项结构性改造（2026-08-07 开工）★

来源 `standards/source/dga-handbook-v2.json`（`kind: handbook`，**verified: false**，
自称依据 DL/T 1498.2-2025 等，原文未见）。它比手上两份国标原文全面，但与现有结构
有四处对不上。★按 1→2→3→4 的顺序做★——后面每一项都踩在前一项的结构上。

**贯穿四项的一条纪律**：手册的**数值**未经原文核对，所以每一步先只改**结构**
（多一级、多一个状态、多一个窗口），数值一律留"未标定"，等 `standards/` 那条
解析链路统一供值。★结构改动必须可用"对同一批夹具掩码不变"来证明零行为变化★，
数值改动才允许改变行为。混在一起做，出问题时分不清是结构错了还是阈值错了。

### ~~1 · 四级（注意值1 / 注意值2 / 告警值 / 停运值）vs 现有三级~~ ✅ 已落地（2026-08-07）

**结构先行、零行为变化，而且是「证明」出来的**：动第一行代码**之前**，先把
`alert_fixture_dump` 去掉「补充-」过滤编成全量版，对 `dga_2321.csv` 全部 **2333 行**
导出掩码存档；改完再导一次，**逐行 diff 一致**（两份 stack.json 各跑一遍）。
★这个仓库不是 git 仓库，改完就无从重建改前的掩码★ —— 基线只能事先存。
现网复核：重启后 T1=0/0、T2=3/0、T3=266/0 与改造前一致；`cache_ring` 里
bit25 出现 **0 行**、破坏 `alarm ⊆ warn` 的 **0 行**。

落地清单：
- `alert_codes.h`：`AlertRule` **尾部**加 `trip_v`（★必须加在最后★ —— `AlertLimits`
  里 16 行是**位置化聚合初始化**，往中间插会让每行实参整体错位一格：编译干净通过、
  阈值全错）；`alertLevel` 返回 0..4；新位 **bit25 `ALERT_KEYGAS_TRIP`**；
  新增 `alertLadderMonotonic()` 梯子单调性检查（写反 = 静默降级）。
- `config.{h,cpp}`：`trip` 的解析与序列化**三处成对**（全局 `alert_limits`、按台
  `devices[].alert_limits`、`rate_limits` 的规则），解析时对不单调的梯子出声告警。
- 两个 `display.ts`：`tagText` 加「停运」档并**从最高级往下判**（顺序反了 = 显示层
  漏报）；`BIT_NAMES` 加 25（顺手补了 adv 侧一直缺的 5/6/7/24）。
- `GasBars.vue` 加 `lv-trip`；`dga.js` 的 `SEV_NAME` 加第 5 个词；`dga.css` 加 `lv4`。
- 回归：`alert_codes_test` 第 14 组（4 小组）、`config_roundtrip_test` 47→**49**、
  `test_threshold_consistency.py` 对账元组扩到五元、`render_check [M2]` 扩到 `lv-trip`。

★三个真实的漏报陷阱，都已堵上★

1. **`alertSet` 必须是两个独立的 `if`，不能写成 `else if`。** 第 4 级同时也是"到达了
   第 3 级"，两位都要置。写成 `else if`，**最严重的那一档反而丢掉 bit24**，中心按
   bit24 筛高危时会恰好漏掉最该看的行。★负向验证做过★：改成 `else if` →
   `alert_codes_test` 当场 2 项失败。
2. **`GasBars.vue` 的 `LEVEL_CLASS[lvl] ?? 'lv-none'`。** 表里只有 -1..3 时这个兜底
   永远碰不到；一多出第 4 级，**最严重的档会被渲染成灰色斜纹的"无数据"** ——
   屏幕上"最危险"和"这台没接"长得一模一样，而且不报错（同 `warn_only`/`warn` 那次
   静默显示成 `—` 是一族）。改成按方向兜底：认不出的**正数**电平一律按已知最高一级
   画，只有负数/缺失才落到"不表态"。
3. **`SEV_NAME[4]` 是 `undefined`。** 边缘 HMI 会写出"undefined｜阈值 > …"。
   `severityOf` 本来就按 `r.v.length` 算电平，只要有人给某条规则填第 4 个数就中招。

★色相是暂借的，等用户拍板★ OpenBridge 报警语义色只有四档，紫已经是 `theme.css` 里
唯一手调的第 5 色，没有第 6 个。第 4 级现与第 3 级共用紫，靠 ①斜纹 ②3px 描边
③★「停运」两个字★ 区分 —— ③ 才是可靠的那个：紫与紫只差纹理，壁挂屏一米开外分不开
（第 3 级当初正是因为"只加 2px 内描边在一米开外与告警一样"被否掉过一次配色方案）。

★「停运」那个文字标签暂无测试覆盖★：它只在 `bar.level === 4` 时渲染，而现网所有点位
的 `trip` 都未标定，页面上出不来这一档；克隆一个 `.trip-tag` 出来"验"等于自己造证据。
**第一台设备标定停运值时必须回来补**（同 `[M2]` 当初补 2/3 级的理由）。

#### ★同日追加：梯子从上往下填、null 留给低档★（用户定：danger > alarm > warn）

四级到位之后浮出一个此前看不见的问题：**只有两个标定数的量永远到不了第 3 级**。
油温 200℃、油位见底、铁芯电流 3000 mA 在屏幕上最高只能是"告警"，`bit24` 对它们
形同不存在 —— ★严重度天花板被静默封死★。用户定的填法是数不够时先保 `danger`，
再 `alarm`，最后 `warn`，于是 `oil_temp` 从 `{85, 95, null}` 改成 `{null, 85, 95}`。

★这是本轮唯一改变行为的改动★，方向是**判重**不是判轻：同一次越限两种写法都报得
出来，漏不掉，差的只是分级；而"判重"和"判不出最高级"的代价完全不对等。

搬了六项（`micro_water` / `oil_temp` / `oil_level` / `core_current` /
`clamp_current` / `co_over_co2`），四份口径同时改（`alert_codes.h` 默认、
两份 `stack.json`、`dga.js`）。

**实测**：`dga_2321.csv` 2333 行里只有 **2 行**掩码变化（都是 CO/CO₂ 比值 ——
那份 CSV 没有油温/油位/微水的列），★丢失 warn 位 0 行、破坏 `alarm ⊆ warn` 0 行★。
现网重启后 T3 的油温如期由 `warn=266/alarm=0` 变成 `warn=266/alarm=256`。

★三处"四级都可能是 null"的取值陷阱，都已堵上★

1. **C++**：`alertLevel` 四级各判一次 `isnan`（原来只判 danger/trip）。
2. **Python**：新增 `alerts._lv(rule, key)`，替掉 8 处 `float(rule["warn"])` ——
   那个写法在只标了高两档的点位上抛 `TypeError`，而它跑在渲染路径上，
   表现是**整块柱状图不显示**。
3. **`dga.js`**：`severityOf` 必须 `continue` 掉 `null`。★`v >= null` 在 JS 里
   等价于 `v >= 0`，恒成立★ —— 不跳的话每一项都会被染成"注意"，静默且全局。
   `test_threshold_consistency.py` 的 dga.js 解析器也补了 `null → None`
   （读成 0 会让两边"都是 0"而恰好对上账）。

#### ★遗留：`standards/resolver.py` 的两个数该落在哪两格，还没定★

resolver 产出的仍叫 `(warn, alarm)`，含义是「我们定的更严一级」与「国标注意值」。
按新填法，只有两个数时它们应落在 `alarm`+`danger` —— 但**不能简单整体上移一格**：
乙炔现有 1/5/35 三级，resolver 的 `alarm`（国标注意值 5）若照搬到 `danger`，
会顶掉现有的第 3 级 35。所以这不是改两个键名的事，是"标准给的两个数 + 我们已有的
第三个数该如何合并成一把四级梯子"。

★今天不会出错，因为 resolver 没有任何调用方★；但它一接线，填错格就是**静默的错级**
（分级不对，不报错，且掩码仍自洽）。`test_standards.py` ⑩ 组把这个冲突钉成了断言。

<details><summary>（原始条目，供对照）</summary>

现有 `AlertRule` 是 `warn / alarm / danger` 三级，双掩码承载前两级、`bit24` 承载第三级。
手册是四级，最高一级是**停运值（紧急告警）**。

- `AlertRule` 加第 4 个阈值（停运），★默认 NaN = 未标定★，同 `danger_v` 的先例：
  不能用"很大的数"当哨兵，`oil_level` 是 LE 方向会永远停运。
- 新位 **bit25 `ALERT_KEYGAS_TRIP`**，与 bit24 同一模式：**同时置入 warn 与 alarm**，
  保住 `alarm ⊆ warn` 不变量。★只增不改，不动 bit24 的含义★。
- 手册 §9 明确要求**告警遥信不要合并**（一级/二级/三级/紧急/装置故障/微水专项/
  油温越限），所以不能拿 bit24 兼职表达停运。
- 波及面（`grep danger` 23 个文件）：`alert_codes.h`、`config.{h,cpp}` 解析**与**序列化
  成对（白名单，漏一处 = 保存配置抹掉）、`alert_codes_test`、`config_roundtrip_test`、
  `ALERT_CODES.md`、两份 `display.ts` 的 `BIT_NAMES`、`adv_edge_web/common/alerts.py`
  （第二份评估器）、`contract.py` + `types.gen.ts`、`GasBars.vue`（要第 5 个颜色）、
  `dga.js`、`test_gas_levels_and_rate.py` 的 `cross_check`、`test_threshold_consistency.py`。

### 2 · `op_state` 从 2 值扩到 3 值 + 试验观察期系数

★最容易搞错的一项★：「投运前/交接试验」在**投运之前**、值最严；
「试验观察期」在**投运之后**头四周、绝对值反而**放宽**（新绝缘本体脱气）。
当成同一个状态 = 新投设备被最严的交接值判，天天报。

| 状态 | 时机 | 相对基准 |
|---|---|---|
| `acceptance` 投运前/交接 | 投运**之前** | ★最严★ 乙炔<0.1、总烃<20（DL/T 722 表2） |
| `trial` 试验观察期 | 投运后 0-28d | ★放宽★ H₂/总烃/CO ×1.5、微水 ×1.3 |
| `in_service` 正常运行 | 之后 | 基准 |

- 三条**硬性不放宽**：乙炔（且检出 >0.2 直接升二级）、RS%、**停运值不豁免**。
- 观察期时长有规则（默认 28d / 特高压 42d / 仅滤油 7-14d / 人工最多延 14d）
  → ★可由 `commissioned_on` 自动推导并自动到期★，不必人工维护状态字段。
  自动到期比手工切更硬：忘记切回去 = 一台老设备长期按放宽值判 = 静默漏报。

### 3 · 产气速率按周（+ 2h 短时增量）

- 手册给的是**周增量**（μL/L·周）与**相对速率 %/周**；★已定：月窗相对速率删掉，只留周窗★
  （用户 2026-08-07 决定；两个窗口并存只会让界面上两行数对不上而没人解释得清）。
- 另有**2h 短时增量**（乙炔 ≥1.5 直接停运级），这是现有四个窗口都没有的量级 ——
  在线监测 15 分钟一个点才有意义，离线色谱根本取不到。
- 波及：`shared/rate_rules.py`、`rate_baseline.py`（★三个整合点：`run_once` 的 hit 列表、
  `_reason_text` 的窗口清单、`load_rate_limits` 的"全空才算无可判之项"★）、
  两份 `stack.json` 的 `rate_limits`、C++ 原样往返。

### 4 · 油温按冷却方式 + 装置硬件故障闸门

- 铭牌加 `cooling_mode`（ONAN 自冷/风冷 → 80/85/95℃；ONAF·ODAF 强油循环 → 70/75/85℃）。
  现在 `oil_temp` 是一条写死的 85/95，对强油循环机器**偏松 10℃**。
  ★缺字段不能成为放宽的理由★（同 `voltage_kv` 不参与选乙炔阈的先例）→ 缺省取更严那档。
- **装置硬件故障闸门**：油路异常/脱气单元/载气/微水传感器/PT100/通讯 任一故障时，
  ★气体、微水、油温的全部衍生判据无效★，不能拿来判变压器状态。
  这一条是**双向**的：既要防"拿坏数据报警"（误报），更要防
  "装置坏了但页面一片正常"（★这才是漏报，而且是最隐蔽的一种★）——
  所以闸门触发时界面必须显式变成"不可判"，不能退回绿色。
- RS%（相对水饱和度）★用户已定暂不做★，但手册明确禁止在油温剧烈波动时
  只凭 mg/kg 绝对值推故障告警 —— 这条禁忌先记着，做微水告警时必须回来看。

### 待用户确认的一个数（不阻塞 1-4）

手册 CO/CO₂ 比值 **>0.25 警惕 / <0.03 正常老化**；DL/T 722-2014 10.2.3.1 原文说的是
倒数 CO₂/CO（**<3 涉及固体绝缘 / >7 正常老化**），折成 CO/CO₂ 是 **>0.333 / <0.143**。
- 上沿：手册 0.25 比原文 0.333 **更早报**，同向更严，可直接采。
- 下沿：手册 0.03 比原文 0.143 严近 5 倍，两者对"正常老化"的划线差很远，**建议不采**
  （它只影响那句说明文字，收得过严会让几乎没有设备被判为正常老化，这句话就失去意义）。

现值 `co_over_co2 = 0.10 / 0.33` **未动**，手册 JSON 里记为 `待定`。
