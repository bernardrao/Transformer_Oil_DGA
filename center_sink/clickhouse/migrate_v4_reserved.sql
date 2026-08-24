-- migrate_v4_reserved.sql — 给已部署的库补上 v4 预留列
--
-- ★为什么需要这个文件★
-- schema.sql / schema_current.sql 里的建表语句都是 `CREATE TABLE IF NOT EXISTS`，
-- 对**已存在**的表是空操作 —— 光跑那两个文件，线上库一列都不会多。
-- 全新部署跑 schema.sql + schema_current.sql 即可，不需要本文件。
--
-- 用法（21.8 的 HTTP 不收多语句，必须走 clickhouse-client）：
--   clickhouse-client --password "$CH_PW" --multiquery < migrate_v4_reserved.sql
--
-- 幂等：ADD COLUMN IF NOT EXISTS + DROP/CREATE VIEW，重复跑无害。

SET allow_experimental_window_functions = 1;

-- ── ① 归档表补列 ─────────────────────────────────────────────────────────────
ALTER TABLE center.readings
    ADD COLUMN IF NOT EXISTS oil_temp_top      Nullable(Float64) AFTER clamp_current,
    ADD COLUMN IF NOT EXISTS oil_temp_bottom   Nullable(Float64) AFTER oil_temp_top,
    ADD COLUMN IF NOT EXISTS winding_temp      Nullable(Float64) AFTER oil_temp_bottom,
    ADD COLUMN IF NOT EXISTS ambient_temp      Nullable(Float64) AFTER winding_temp,
    ADD COLUMN IF NOT EXISTS ambient_humidity  Nullable(Float64) AFTER ambient_temp,
    ADD COLUMN IF NOT EXISTS load_current_a    Nullable(Float64) AFTER ambient_humidity,
    ADD COLUMN IF NOT EXISTS load_current_b    Nullable(Float64) AFTER load_current_a,
    ADD COLUMN IF NOT EXISTS load_current_c    Nullable(Float64) AFTER load_current_b,
    ADD COLUMN IF NOT EXISTS load_active_power Nullable(Float64) AFTER load_current_c,
    ADD COLUMN IF NOT EXISTS load_rate         Nullable(Float64) AFTER load_active_power;

-- ── ② 当前状态表补列 ─────────────────────────────────────────────────────────
ALTER TABLE center.current_state
    ADD COLUMN IF NOT EXISTS oil_temp_top      Nullable(Float64) AFTER clamp_current,
    ADD COLUMN IF NOT EXISTS oil_temp_bottom   Nullable(Float64) AFTER oil_temp_top,
    ADD COLUMN IF NOT EXISTS winding_temp      Nullable(Float64) AFTER oil_temp_bottom,
    ADD COLUMN IF NOT EXISTS ambient_temp      Nullable(Float64) AFTER winding_temp,
    ADD COLUMN IF NOT EXISTS ambient_humidity  Nullable(Float64) AFTER ambient_temp,
    ADD COLUMN IF NOT EXISTS load_current_a    Nullable(Float64) AFTER ambient_humidity,
    ADD COLUMN IF NOT EXISTS load_current_b    Nullable(Float64) AFTER load_current_a,
    ADD COLUMN IF NOT EXISTS load_current_c    Nullable(Float64) AFTER load_current_b,
    ADD COLUMN IF NOT EXISTS load_active_power Nullable(Float64) AFTER load_current_c,
    ADD COLUMN IF NOT EXISTS load_rate         Nullable(Float64) AFTER load_active_power;

-- ── ③ ★重建物化视图★ 这一步漏了 = 新列永远 NULL 且无任何报错 ────────────────
-- 物化视图的 SELECT 在建视图时固定，ALTER 源表和目标表都不会改它。
-- 本机 21.8 实测：两边都加了列、源表有值，目标表照样 NULL，全程零报错。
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

-- ── ④ 回填（补上 DROP..CREATE 之间那一小段）─────────────────────────────────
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

OPTIMIZE TABLE center.current_state FINAL;
