-- schema_current.sql — 「当前状态」表（center_web 总览页的地基）
--
-- ★为什么必须有这两张表★
-- 总览页的核心查询是"每台变压器取最新一行"。直接对历史表做 `LIMIT 1 BY` 是**全表扫**：
--   实测 3 台 / 6 天 = 读取 273,005 行（= 表总行数）/ 9.63 MiB / 164 ms。
--   外推 3000 台 / 3 年 TTL（15min 节奏 3.2 亿行）≈ 189 秒 / 10.9 GiB —— 页面直接死，
--   而且是每个用户每次刷新都死一遍。
-- 用物化视图维护一张"每台恰好一行"的表之后：3000 台实测 3000 行 / 88 KiB / 8 ms，
-- ★与历史表多大无关★。
--
-- ★这必须是 center_web 的第一次提交★：之后写的每个端点，要么查这里、要么查历史表；
-- 查历史表的那些在 3 台上**看起来完全正常**，等到了现场才暴露。
--
-- 用法（21.8 的 HTTP 不收多语句，必须走 clickhouse-client）：
--   clickhouse-client --password "$CH_PW" --multiquery < schema_current.sql

-- ── ① 采集当前值 ─────────────────────────────────────────────────────────────
-- ★ORDER BY 只到 transformer、**不含 ts**★ —— 这正是与 center.readings 的区别所在：
-- 每台变压器坍缩成一行，表大小恒等于变压器台数。
CREATE TABLE IF NOT EXISTS center.current_state
(
    company_id     LowCardinality(String),
    station_id     LowCardinality(String),
    transformer_id LowCardinality(String),
    ts             DateTime64(3, 'UTC'),
    device_id      LowCardinality(String),
    h2             Nullable(Float64),
    ch4            Nullable(Float64),
    c2h6           Nullable(Float64),
    c2h4           Nullable(Float64),
    c2h2           Nullable(Float64),
    oil_temp       Nullable(Float64),
    oil_level      Nullable(Float64),
    micro_water    Nullable(Float64),
    gas_content    Nullable(Float64),
    core_current   Nullable(Float64),
    clamp_current  Nullable(Float64),
    -- 预留位，与 center.readings 一一对应（cache_schema.h v4）
    oil_temp_top      Nullable(Float64),
    oil_temp_bottom   Nullable(Float64),
    winding_temp      Nullable(Float64),
    ambient_temp      Nullable(Float64),
    ambient_humidity  Nullable(Float64),
    load_current_a    Nullable(Float64),
    load_current_b    Nullable(Float64),
    load_current_c    Nullable(Float64),
    load_active_power Nullable(Float64),
    load_rate         Nullable(Float64),
    event_warn     UInt32,
    event_alarm    UInt32
)
ENGINE = ReplacingMergeTree(ts)          -- 版本列 = ts：留时间最新的那行
ORDER BY (company_id, station_id, transformer_id);

-- ── ② 当前诊断结论 ───────────────────────────────────────────────────────────
-- ★不能与 ① 合成一张表★：ClickHouse 的物化视图是**绑定单一源表**的，
-- readings 与 diagnosis 是两个源，必须两张 MV、两张目标表。
--
-- ★版本列用 edge_id 而不是 run_ts★：run_ts 是 Python 写的**本地时间字符串**
-- （reading_ts 才是 C++ 的 UTC），跨时区/夏令时不可靠；edge_id 是边缘 SQLite 的
-- AUTOINCREMENT，单调可靠。同 center.open_reviews 用 argMax(...,edge_id) 的理由。
CREATE TABLE IF NOT EXISTS center.current_diagnosis
(
    company_id     LowCardinality(String),
    station_id     LowCardinality(String),
    transformer_id LowCardinality(String),
    edge_id        Int64,
    run_ts         String,
    reading_ts     Nullable(DateTime64(3, 'UTC')),
    job_type       LowCardinality(String),
    decision       LowCardinality(String),
    route          LowCardinality(String),
    gate_stage     LowCardinality(String),
    suspected_type String,
    reason         String
)
ENGINE = ReplacingMergeTree(edge_id)
ORDER BY (company_id, station_id, transformer_id);

-- ── ③ 物化视图（先建 MV，再回填）─────────────────────────────────────────────
-- ★顺序不能反★：MV 只看得见**它建好之后**插入的行。先回填再建 MV，中间那段时间
-- 插进来的行两边都没有 = 缺口。反过来（先 MV 后回填）最多产生重复行，
-- 而重复对 ReplacingMergeTree 无害。宁可重，不可缺。
-- ★★★ 加列时必须 DROP 再 CREATE，`IF NOT EXISTS` 救不了你 ★★★
-- 物化视图的 SELECT 在**建视图那一刻**就固定了，之后给源表和目标表各 ALTER 一个
-- 新列，视图**依然按老 SELECT 搬运** —— 新列在 current_state 里永远是 NULL。
-- 本机 21.8 实测（scratch 库）：src 和 dst 都 ALTER 加了列 b，INSERT (k1,1.0,99.0)，
--   dst 读回 → k1 | a=1 | b=\N
-- 源表有值、目标表有列、没有任何报错 —— 总览页显示"—"，所有检查全绿。
-- 这正是本项目最忌讳的那类"看起来正常"。所以下面先 DROP。
--
-- DROP 到 CREATE 之间插进来的行不会进 current_state，但第 ④ 步回填会补上
-- （回填取的是每台最新一行，与 MV 缺的那一小段重叠）。宁可重，不可缺。
DROP VIEW IF EXISTS center.current_state_mv;
CREATE MATERIALIZED VIEW center.current_state_mv
TO center.current_state AS
SELECT company_id, station_id, transformer_id, ts, device_id,
       h2, ch4, c2h6, c2h4, c2h2, oil_temp, oil_level,
       micro_water, gas_content, core_current, clamp_current,
       oil_temp_top, oil_temp_bottom, winding_temp, ambient_temp, ambient_humidity,
       load_current_a, load_current_b, load_current_c, load_active_power, load_rate,
       event_warn, event_alarm
FROM center.readings;

CREATE MATERIALIZED VIEW IF NOT EXISTS center.current_diagnosis_mv
TO center.current_diagnosis AS
SELECT company_id, station_id, transformer_id, edge_id, run_ts, reading_ts,
       job_type, decision, route, gate_stage, suspected_type, reason
FROM center.diagnosis;

-- ── ④ 回填历史（只需在建 MV 后跑一次；重复跑无害）────────────────────────────
INSERT INTO center.current_state
SELECT company_id, station_id, transformer_id, ts, device_id,
       h2, ch4, c2h6, c2h4, c2h2, oil_temp, oil_level,
       micro_water, gas_content, core_current, clamp_current,
       oil_temp_top, oil_temp_bottom, winding_temp, ambient_temp, ambient_humidity,
       load_current_a, load_current_b, load_current_c, load_active_power, load_rate,
       event_warn, event_alarm
FROM center.readings
ORDER BY company_id, station_id, transformer_id, ts DESC
LIMIT 1 BY company_id, station_id, transformer_id;

INSERT INTO center.current_diagnosis
SELECT company_id, station_id, transformer_id, edge_id, run_ts, reading_ts,
       job_type, decision, route, gate_stage, suspected_type, reason
FROM center.diagnosis
ORDER BY company_id, station_id, transformer_id, edge_id DESC
LIMIT 1 BY company_id, station_id, transformer_id;

OPTIMIZE TABLE center.current_state FINAL;
OPTIMIZE TABLE center.current_diagnosis FINAL;
