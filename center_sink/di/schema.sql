-- center_sink DI 库 schema — 北向 history 归档 + 报警 SOE 事件派生
--
-- 应用：bash scripts/install.sh db_schema
--   ★别整个文件 POST 过去★（曾经这里写的是 `--data-binary @schema.sql`）：
--   HTTP 接口一个请求只收一条语句，整文件发过去只会执行到第一个分号。
--   db_schema 会逐条拆开发，并全程共用一个 session_id —— 否则下面那条
--   SET allow_experimental_window_functions 传不到建视图的语句上。
--
-- 设计要点（见根 ALERT_CODES.md、TODO P1、collector_bridge 的召回注释）：
--   · 这是**归档**表，不是诊断输入：保留所有上送样本、按点标质量，闸门交给中心诊断。
--     （不照搬 collector_bridge 的"五气缺一即丢"——那是喂诊断的规则，不该丢档案。）
--   · ★去重按业务键 (company,station,transformer,ts)★：MQTT QoS1 是至少一次，重投会
--     产生重复行；cursor 是**传输序**（环重建会归零），不是身份。DedupSkStore(ingest_ts)
--     在后台合并期按 ORDER BY 键折叠重复，保留 ingest_ts 最大的一版。
--   · ★缺失/坏质量的数值列 = NULL，绝不补 0★（低值看起来"正常"=漏报）。细粒度 per-point
--     质量与未知点，原样存 points_raw。

-- ★方言：本文件是 Skd 4.x 写法★（依据 SKD_USAGE_GUIDE，2026-12-09 在 4.20.03 上逐条验过）
--   · 建表排序键写 `SORT BY (…)`，★写 ORDER BY 是语法错误★（SELECT 里的 ORDER BY 照常）
--   · 去重引擎 DedupSkStore(ver)，等价于上游的"按键留版本最大"
--   · 字符串 VARCHAR、可空 Null(T)、亚秒时间 datetimep(p,'UTC')
--   · 系统库叫 sk_info，没有 system
--   旧版（21.8 那代）要用老写法，本文件在那上面会语法错误。
--
-- ★窗口函数：alert_events 视图用了 lagInFrame / groupBitOr，建视图与查询视图都要它。★
--   21.8 上它是实验特性，必须带 allow_experimental_window_functions=1；
--   4.20 上已不需要，该设置名仍被接受（当空操作），所以这一行留着：新旧版都不报错。
SET allow_experimental_window_functions = 1;

CREATE DATABASE IF NOT EXISTS center;

CREATE TABLE IF NOT EXISTS center.readings
(
    company_id      LowCardinality(VARCHAR),
    station_id      LowCardinality(VARCHAR),
    transformer_id  LowCardinality(VARCHAR),
    ts              datetimep(3, 'UTC'),            -- 边缘上送 UTC（...Z），显式声明避免时区偏移
    device_id       LowCardinality(VARCHAR),          -- 采集器 device_id（含 prefix），排查用
    cursor          Int64,                            -- 传输序（仅排序/排查，★非身份★）
    -- 特征气体 + 常用电气量：仅 quality=GOOD 才有值，缺失/坏质量为 NULL
    h2            Null(Float64),
    ch4           Null(Float64),
    c2h6          Null(Float64),
    c2h4          Null(Float64),
    c2h2          Null(Float64),
    oil_temp      Null(Float64),
    oil_level     Null(Float64),
    micro_water   Null(Float64),
    gas_content   Null(Float64),
    core_current  Null(Float64),
    clamp_current Null(Float64),
    -- ── 预留位（cache_schema.h v4）★现场没接传感器时恒为 NULL，这是刻意的★ ──
    -- 参考界面（南网在线监测屏，见 adv_edge_web/UI_REFERENCE.md）首页底栏与
    -- 「油温油位」「负荷」两页需要这些量。先把位置留出来，采到即可入库，
    -- 不必再动 schema —— ★改 schema 要停采集、要重建物化视图，代价远大于留几个空列★
    oil_temp_top      Null(Float64),   -- 顶层油温 ℃
    oil_temp_bottom   Null(Float64),   -- 底层油温 ℃
    winding_temp      Null(Float64),   -- 绕组温度 ℃
    ambient_temp      Null(Float64),   -- 环境温度 ℃
    ambient_humidity  Null(Float64),   -- 环境湿度 %RH
    load_current_a    Null(Float64),   -- 负荷电流 A（★下面五个是推定量★，见 cache_schema.h）
    load_current_b    Null(Float64),
    load_current_c    Null(Float64),
    load_active_power Null(Float64),   -- 有功功率 kW
    load_rate         Null(Float64),   -- 负载率 %
    -- 装置级报警双掩码（Phase 2，位定义见 alert_codes.h / ALERT_CODES.md）
    event_warn    UInt32,
    event_alarm   UInt32,
    -- 全量点原样存档（含每点 value+quality、未知点），保真不丢
    points_raw    VARCHAR,
    ingest_ts     datetimep(3, 'UTC') DEFAULT now64(3)  -- DedupSkStore 版本列
)
ENGINE = DedupSkStore(ingest_ts)
SORT BY (company_id, station_id, transformer_id, ts)
-- ★保留期 3 年★ 依据不是省磁盘（实测 17.2 B/行，3 台 3 年≈1 GB、100 台≈33 GB），
-- 而是**算法需求**：history_discriminator 是按"每 15 分钟 × 多年 气+温历史"设计的，
-- 中心归档就是那条趋势兜底路径的原料；删太早等于砍掉一层漏报防线。
-- 改保留期只改这一行（ALTER TABLE center.readings MODIFY TTL ...）。
TTL toDateTime(ts) + INTERVAL 3 YEAR;

-- ── 诊断结论（边缘 edge_diagnose 上送，见 result_uploader.py）─────────────────
-- ★去重按 edge_id★：边缘 diagnosis.id 是 AUTOINCREMENT 单调序，(公司,站,变压器,edge_id)
-- 唯一标识一条结论；QoS1 重投时同键折叠。不要用 run_ts 当键——同一秒可能多条。
-- ★注意★ 边缘保留期只有几天，删除前必须已上送（purge 规则4 的水位线保证）；
-- 中心是结论的**长期归档**，TTL 与 readings 对齐 3 年。
CREATE TABLE IF NOT EXISTS center.diagnosis
(
    company_id      LowCardinality(VARCHAR),
    station_id      LowCardinality(VARCHAR),
    transformer_id  LowCardinality(VARCHAR),
    edge_id         Int64,                            -- 边缘 diagnosis.id（断点游标/去重键）
    run_ts          VARCHAR,                           -- ★本地时间字符串，非 UTC★（见下）
    reading_ts      Null(datetimep(3, 'UTC')),   -- 依据的采样时刻（C++ 写的 UTC）
    job_type        LowCardinality(VARCHAR),           -- snapshot | daily
    decision        LowCardinality(VARCHAR),           -- NORMAL | REVIEW
    route           LowCardinality(VARCHAR),
    gate_stage      LowCardinality(VARCHAR),
    suspected_type  VARCHAR,
    reason          VARCHAR,
    h2_rate         Null(Float64),
    h2_dev_sigma    Null(Float64),
    temp_rate       Null(Float64),
    ingest_ts       datetimep(3, 'UTC') DEFAULT now64(3)
)
ENGINE = DedupSkStore(ingest_ts)
SORT BY (company_id, station_id, transformer_id, edge_id)
TTL toDateTime(ingest_ts) + INTERVAL 3 YEAR;
-- ★时区坑（storage.py::purge 注释里点过名）★：reading_ts 是 C++ 写的 UTC 带 Z，
-- 而 run_ts / event_ts 是 Python 写的**本地时间**，两者差一个时区偏移。故 run_ts 按
-- 原样字符串存档，不强转 DateTime，免得把本地时间当 UTC 用、整体偏一个时区。

-- ── 复检单事件流（追加式审计：OPEN / ACK 各一行）──────────────────────────────
CREATE TABLE IF NOT EXISTS center.review_event
(
    company_id      LowCardinality(VARCHAR),
    station_id      LowCardinality(VARCHAR),
    transformer_id  LowCardinality(VARCHAR),
    edge_id         Int64,                    -- 边缘 review_event.id（去重键）
    item_id         VARCHAR,                   -- 复检项生命周期标识（一项多行事件）
    event_ts        VARCHAR,                   -- ★本地时间字符串，同上★
    status          LowCardinality(VARCHAR),   -- OPEN | ACK
    diagnosis_id    Null(Int64),          -- 关联的边缘 diagnosis.id
    operator        VARCHAR,
    note            VARCHAR,
    ingest_ts       datetimep(3, 'UTC') DEFAULT now64(3)
)
ENGINE = DedupSkStore(ingest_ts)
SORT BY (company_id, station_id, transformer_id, edge_id)
TTL toDateTime(ingest_ts) + INTERVAL 3 YEAR;

-- 未关闭的复检单：每个 item_id 取最新一条事件，保留仍是 OPEN 的
-- （与边缘 storage.open_review_queue 同语义；★argMax 按 edge_id 取最新，不用 event_ts★，
--  因为 event_ts 是本地时间字符串，跨时区/夏令时排序不可靠，而 edge_id 单调可靠。）
CREATE VIEW IF NOT EXISTS center.open_reviews AS
SELECT company_id, station_id, transformer_id, item_id,
       argMax(status, edge_id)       AS status,
       argMax(event_ts, edge_id)     AS last_event_ts,
       argMax(diagnosis_id, edge_id) AS diagnosis_id,
       max(edge_id)                  AS last_edge_id
FROM center.review_event
GROUP BY company_id, station_id, transformer_id, item_id
HAVING status = 'OPEN';

-- ── 报警 SOE 事件（派生视图，不落表）──────────────────────────────────────────
-- 与边缘"每行带当前报警电平"模型对偶：中心侧按变压器 ORDER BY ts，相邻行掩码变化
-- = 一次事件。SET（进入报警）与 CLEAR（回到更低电平/正常）都会出现。
-- ★幂等、可重算、对重投/乱序免疫★ —— 优于有状态的消费循环。
--   · FINAL 先按业务键折叠重复行，避免 QoS1 重投造成"假跳变"。
--   · lagInFrame 在每个变压器分区内取上一行掩码；分区首行上一值默认 0：
--     若首行即处于报警，会产出一条 0→X 的 SET 事件（保守，不隐藏既存报警）。
--
-- ★★ 规模警告：这个视图只适合人工排查，★不要拿去做页面查询★ ★★
-- 它把 lagInFrame 算在**全表**上，外层再按 ts 过滤 —— 窗口函数挡住谓词下推，
-- 于是"只看最近 24 小时"也要读完整张 readings（实测 275,819 行 / 140 ms @ 仅 3 台）。
-- 3 台看不出来，3000 台就是这一条查询拖垮页面。
-- 页面侧正确写法见 `center_web/api/alerts.py`：把窗口内联、**先切时间再开窗**，
-- 多扫 1 小时"引子"再收回真实窗口（否则正在报警的台会在窗口边缘伪造一条 SET）。
-- 两者语义已实测完全一致（同 24h 窗口：8,639 条，min/max ts 与整行指纹逐位相同）。
-- ★这两处必须一起改★ 页面走 alerts.py、人工排查走本视图；只改一处的表现是
--   "页面清爽了、排查时还在刷屏"（或反过来），而且没有任何报错。
--   等价性由 `center_web/test/soe_debounce_check.py` 在临时表上逐行对账。
--
-- ★★ 改了本视图要重新部署，必须先 DROP —— `IF NOT EXISTS` 救不了你 ★★
--   对**已存在**的视图，`CREATE VIEW IF NOT EXISTS` 是**静默空操作**：
--   重跑整份 schema.sql 不报错、不生效，线上留着旧版本，而文件里明明是新的。
--   （同 `DI 库-mv-frozen-select` 那条"物化视图冻结 SELECT"的普通视图版。）
--       DROP VIEW IF EXISTS center.alert_events;   -- 视图是派生的，删了不丢数据
--       -- 然后再执行下面这段
--   soe_debounce_check.py 的 ①′ 会拿 SHOW CREATE VIEW 与本文件对账，忘了就当场红。
--
-- ── ★复位保持（去抖）SOE_HOLD_SAMPLES = 5★ ──────────────────────────────────
-- 报警链路里从来没有滞回/死区这一层：任何量只要**稳态值贴着某一级阈值**，
-- 掩码就会每一拍翻一次。实测 T2 的乙炔在 1.58~2.18 之间摆而 danger=2 正落在中间，
-- 6 小时吐出 2158 条 SOE（T1/T3 都是 0）。后果不是存储（本视图不落表），是
-- ★同一条事件把真事件刷没了 —— "天天都在告警" ＝ "从不告警"★。
--
-- 做法：diff 的不是原始掩码，而是**最近 N 拍的按位或**（groupBitOr 开窗）：
--   · 置位（SET）当拍立即透出 —— ★绝不延迟任何一次进入报警，那是漏报方向★；
--   · 复位（CLEAR）要连续 N 拍都不再置位才认账。
-- 于是抖动只在第一次置位时产生一条 SET，此后一直"保持"，不再吐 CLEAR/SET 对。
--
-- ★按"拍"不按"秒"是有意的★ DI 库 21.8 的 RANGE+INTERVAL 帧对 DateTime64
-- 未实现（实测报错），只能用 ROWS —— 而这恰好是对的：真机色谱可能一小时一拍，
-- 定成"5 分钟"在那种节奏下等于一拍就放行、完全不过滤；定成"连续 5 拍正常"
-- 在任何节奏下都是同一句话，也是仪表行业的通用写法。
-- N=5 的依据：T2 的"连续未置位"游程实测只有 2 和 3 拍两种（近 2 小时 139+220 段），
-- N=4 就够跨过去，取 5 留一拍余量。★方向安全★：N 偏大只会让"恢复正常"晚几拍
-- 显示（误报方向），不会让任何一次报警晚出现。
CREATE VIEW IF NOT EXISTS center.alert_events AS
SELECT
    company_id, station_id, transformer_id, ts, device_id,
    prev_warn, prev_alarm,           -- before（上一跳变行的**保持后**电平）
    event_warn, event_alarm          -- after （当前的**保持后**电平）
FROM
(
    SELECT
        company_id, station_id, transformer_id, ts, device_id,
        event_warn, event_alarm,
        lagInFrame(event_warn)  OVER w AS prev_warn,
        lagInFrame(event_alarm) OVER w AS prev_alarm
    FROM
    (
        SELECT
            company_id, station_id, transformer_id, ts, device_id,
            -- ★必须是 groupBitOr，不能用 max★：max(2, 16777216)=16777216 会把
            -- bit1 悄悄丢掉 —— 掩码是位集合，取最大值不是"合并"。
            groupBitOr(event_warn)  OVER h AS event_warn,
            groupBitOr(event_alarm) OVER h AS event_alarm
        FROM center.readings FINAL
        WINDOW h AS (
            PARTITION BY company_id, station_id, transformer_id
            ORDER BY ts ASC
            ROWS BETWEEN 4 PRECEDING AND CURRENT ROW   -- SOE_HOLD_SAMPLES=5 → 4 PRECEDING
        )
    )
    WINDOW w AS (
        PARTITION BY company_id, station_id, transformer_id
        ORDER BY ts ASC
        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
    )
)
WHERE (event_warn != prev_warn) OR (event_alarm != prev_alarm)
ORDER BY company_id, station_id, transformer_id, ts;
