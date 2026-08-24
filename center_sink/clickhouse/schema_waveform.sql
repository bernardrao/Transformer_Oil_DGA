-- schema_waveform.sql — 局放（含噪声）与振动的**特征值**表
--
-- 用法：clickhouse-client --password "$CH_PW" --multiquery < schema_waveform.sql
--
-- ═══════════════════════════════════════════════════════════════════════════
--  ★中心只收特征值，不收原始图谱/波形★
-- ═══════════════════════════════════════════════════════════════════════════
-- 用户定的分工（2026-07-31）：
--   · 局放（含噪声）与振动，各自单独建表、单独存放；
--   · 原始图谱/波形**存成文件留在边缘**，定期删除；
--   · 上送中心的一般只是计算值 —— 也就是本文件这两张表。
--
-- 为什么不能把波形塞进 center.readings：
--   readings 是"一个点位一个 REAL 列、15 分钟一拍"的标量表。而 PRPS 是相位-幅值-
--   周次三维谱、振动是 0.1638 s 的连续加速度序列 × 6 通道，量级差几个数量级
--   （单次采集百 KB 级；按分钟级采就是每台每天上百 MB）。混进 readings 会同时
--   毁掉标量查询的性能和北向带宽。
--
-- ═══════════════════════════════════════════════════════════════════════════
--  ★SLA 边界：≥1 个月可追回，指的是**特征值**，不含原始波形文件★
-- ═══════════════════════════════════════════════════════════════════════════
-- 北向可追回 ≥1 个月是不可谈判的生产 SLA，但它的对象是 readings / diagnosis /
-- 本文件这两张特征表。原始波形按"边缘留存、定期删除"处理，**不在该 SLA 内**。
-- 谁要改这条，先改这段注释 —— 否则下一个人会理所当然地以为波形也追得回来。
--
-- ═══════════════════════════════════════════════════════════════════════════
--  ★为什么是长表（每通道一行），不是每通道一列★
-- ═══════════════════════════════════════════════════════════════════════════
-- 通道数各子系统不同且会变：超声波 8、特高频 4、高频 4、振动 6。
-- 摊成列意味着每加一路通道就要改 schema + 重建物化视图（见 migrate_v4_reserved.sql
-- 里那个物化视图的坑）。而参考界面本来就是按通道逐个渲染的，长表正好对上。

CREATE DATABASE IF NOT EXISTS center;

-- ── ① 局放（含噪声）特征值 ───────────────────────────────────────────────────
-- subsystem 取值与参考界面「局放」页的三个来源一一对应，外加噪声：
--   'ultrasonic' 超声波（通道 1..8）   'uhf' 特高频（通道 9..12）
--   'hf'         高频  （通道 13..16） 'noise' 噪声（单通道，首页底栏那个 dB 值）
-- ★通道号沿用界面上的全局编号★（通道一..通道十六），不要按子系统各自从 1 开始 ——
-- 运维口头说"通道十三报警了"，查询就得能直接对上。
CREATE TABLE IF NOT EXISTS center.pd_features
(
    company_id      LowCardinality(String),
    station_id      LowCardinality(String),
    transformer_id  LowCardinality(String),
    ts              DateTime64(3, 'UTC'),
    subsystem       LowCardinality(String),
    channel_no      UInt8,
    -- 参考界面「局放 → 特征值」面板的五个量
    peak_mv         Nullable(Float64),   -- 峰值 mV
    mean_mv         Nullable(Float64),   -- 均值 mV
    pulse_rate      Nullable(Float64),   -- 频次 次/s
    ratio_50hz      Nullable(Float64),   -- 50Hz 相关度 %
    ratio_100hz     Nullable(Float64),   -- 100Hz 相关度 %
    noise_db        Nullable(Float64),   -- 噪声 dB（subsystem='noise' 时用）
    -- 采集侧状态：参考界面把"通信正常/告警：干扰"直接标在通道上
    comm_ok         UInt8,               -- 1=通信正常
    disturbed       UInt8,               -- 1=判为干扰（★干扰不等于无故障，别拿它当"正常"★）
    -- 通道配置快照，特征值离开现场后仍能解释（滤波/增益/工频）
    filter_db       Nullable(Float64),
    gain_db         Nullable(Float64),
    power_freq_hz   Nullable(Float64),
    -- ★原始图谱文件在边缘的相对路径，可能已被清理★
    -- 只是线索，不是保证。取不到文件要显示"原始图谱已过保留期"，
    -- 绝不能因为文件没了就把这条特征记录当作不存在。
    waveform_ref    String,
    ingest_ts       DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(ingest_ts)
ORDER BY (company_id, station_id, transformer_id, subsystem, channel_no, ts)
TTL toDateTime(ts) + INTERVAL 3 YEAR;

-- ── ② 振动特征值 ─────────────────────────────────────────────────────────────
-- 参考界面「振动」页：6 通道加速度，首页显示标量 g 值，内页显示波形与图谱。
CREATE TABLE IF NOT EXISTS center.vib_features
(
    company_id      LowCardinality(String),
    station_id      LowCardinality(String),
    transformer_id  LowCardinality(String),
    ts              DateTime64(3, 'UTC'),
    channel_no      UInt8,               -- 1..6
    accel_g         Nullable(Float64),   -- 加速度 g（首页那个数）
    accel_rms       Nullable(Float64),   -- 有效值 mm/s²
    accel_peak      Nullable(Float64),   -- 峰值 mm/s²
    dominant_hz     Nullable(Float64),   -- 主频 Hz
    -- 绕组/铁芯松动的常规判据是 100Hz 及其谐波占比，先留位置
    ratio_100hz     Nullable(Float64),
    ratio_harmonic  Nullable(Float64),
    comm_ok         UInt8,
    waveform_ref    String,              -- 同上：线索而非保证
    ingest_ts       DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(ingest_ts)
ORDER BY (company_id, station_id, transformer_id, channel_no, ts)
TTL toDateTime(ts) + INTERVAL 3 YEAR;

-- ═══════════════════════════════════════════════════════════════════════════
--  ★还没做：current_* 物化视图★
-- ═══════════════════════════════════════════════════════════════════════════
-- center.readings 有 current_state 兜底，是因为总览页要"每台取最新一行"而直接查
-- 历史表是全表扫（实测 273,005 行 / 164 ms，3000 台外推 189 秒）。
-- 这两张表**暂时不需要**：首页的局放/振动当前值现在只在**边缘**页面显示
-- （adv_edge_web，单台，直接查本地 SQLite）。
-- ★触发线★：中心侧一旦出现"跨站点/跨台的局放或振动总览页"，
-- 立刻按 schema_current.sql 的模式补 current_pd / current_vib + 物化视图。
-- 别等页面变慢才补 —— 3 台上看不出来，现场才暴露。
