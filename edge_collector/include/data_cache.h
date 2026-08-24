#pragma once
/**
 * data_cache.h — 本地 SQLite 时序缓存（store-and-forward / 断点续传）
 *
 * 无论 MQTT 是否在线，每个设备每轮采集都缓存一行（batch JSON）。
 * 断点续传以 SQLite rowid 作为单调游标，跨设备不冲突。
 *
 * 表 cache_ring(slot PK, seq, device_id, ts, quality_mask, extra, <KNOWN_POINTS...>)
 *   环形：slot = seq % max_rows，写满一圈就地覆写最老一条，文件大小恒定。
 *   多列：已知点（见 cache_schema.h）各占一 REAL 列，未知点落 extra(JSON)。
 * 表 meta(key PRIMARY KEY, value)   —— 持久化 send_cursor / ring_seq / schema_version
 *
 * 线程安全：单 sqlite3* + 内部 mutex，N 个采集线程写 + 1 个回放线程读，全部串行化。
 */
#include <chrono>
#include <cstdint>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

struct sqlite3;
struct sqlite3_stmt;

namespace industrial {

struct CacheRow {
    int64_t     id;        // seq，断点游标
    std::string device_id;
    std::string ts;        // ISO8601
    std::string topic;     // 原实时主题（回读时由 device_id 重建）
    std::string payload;   // batch JSON（回读时由多列 + quality_mask 重建，
                           // 保持与旧 blob 相同形状，doReplay 无需改动）
};

class DataCache {
public:
    // configured_points: 现场配置阶段的测点名（各设备点表的并集）。未锁定时，
    //   其中不在冻结清单里的点会被 append 成独立列（append-only）。
    // schema_locked: true=正式运行，配置里新出现的点只落 extra，不再加列。
    //   加字段应在“正式运行前的调试期”做，那时可暂停采集（ALTER 只在构造期、
    //   设备线程启动前执行，天然无并发）。
    DataCache(const std::string& db_path,
              int retention_hours,
              int64_t max_rows,
              const std::vector<std::string>& configured_points = {},
              bool schema_locked = false);
    ~DataCache();

    bool ok() const { return db_ != nullptr; }

    // 写入一行（设备一轮）。在内部缓冲区积攒，满 BATCH_FLUSH_SIZE 条或
    // 距上次刷盘超过 BATCH_FLUSH_MS 毫秒时自动批量提交（一次 fsync）。
    // event_warn/event_alarm：本行的装置级报警双掩码（当前电平，见 alert_codes.h）。
    //   由采集侧（main.cpp）算好传入；DataCache 不含阈值、不自行判定。默认 0=无报警，
    //   使非报警调用方（如通用设备）无需改动。★存储模型=每行带当前电平，非边沿脉冲★
    void store(const std::string& device_id, const std::string& ts,
               const std::string& topic, const std::string& payload,
               int64_t event_warn = 0, int64_t event_alarm = 0);

    // 强制刷盘；析构时自动调用，保证关闭前数据入库。
    void flush();

    // 游标续传：返回 id > cursor 的行，最多 limit 条（按 id 升序）。
    std::vector<CacheRow> querySince(int64_t cursor, int limit);

    // 时间段续传：[start_ts, end_ts] 内、id > after_id 的行，最多 limit 条。
    std::vector<CacheRow> queryRange(const std::string& start_ts,
                                     const std::string& end_ts,
                                     int64_t after_id, int limit);

    // 普通续传断点（持久化在 meta 表）
    int64_t sendCursor();
    void    setSendCursor(int64_t cursor);

    int64_t maxId();
    int64_t rowCount();

private:
    static constexpr size_t  BATCH_FLUSH_SIZE = 16;    // 满 16 条立即提交
    static constexpr int64_t BATCH_FLUSH_MS   = 2000;  // 或距上次 >2s 提交

    struct PendRow { std::string device_id, ts, topic, payload;
                     int64_t event_warn = 0, event_alarm = 0; };

    sqlite3*           db_ = nullptr;
    mutable std::mutex mtx_;
    int                retention_hours_;
    int64_t            max_rows_;
    int64_t            inserts_since_prune_ = 0;

    // ── 列权威（运行期唯一真相源，来自 meta.cache_columns）─────────────────
    // ★所有 INSERT/SELECT/回读/位图都只看这份，不看 CORE_POINTS★
    std::vector<std::string>                cols_;        // bit i = cols_[i]
    std::unordered_map<std::string,int>     colIdx_;      // 点名 → bit 位
    std::string                             selectCols_;  // "seq,device_id,ts,quality_mask,extra,<cols_...>"
    std::string                             insertSql_;   // 具名参数 INSERT
    std::vector<std::string>                configuredPoints_;
    bool                                    schemaLocked_ = false;

    // payload 铺列的中间结果（flushPending 与 v1 迁移共用）
    struct ParsedRow {
        int64_t mask = 0;
        std::vector<double> vals;
        std::vector<bool>   present;
        std::string extra;                 // 已 dump 的 JSON；空串=无 extra
    };
    ParsedRow parsePayload(const std::string& payload) const;
    void      bindParsed(sqlite3_stmt* st, const ParsedRow& pr) const;  // 绑定 mask/extra/各列
    std::vector<CacheRow> readRows(sqlite3_stmt* st) const;             // 从列重建 payload JSON
    void      rebuildDerived_locked();     // cols_ 变了之后重算 colIdx_/selectCols_/insertSql_

    std::vector<PendRow>                  pending_;
    std::chrono::steady_clock::time_point last_flush_;

    void exec(const char* sql);
    void prune_locked();          // 调用方已持锁
    void flushPending_locked();   // 调用方已持锁

    // ── 环形缓存状态 ────────────────────────────────────────────────────
    // seq 单调递增，兼作断点游标；slot = seq % max_rows_。
    // ★必须持久化★ 重启后不接着数的话 slot 会从头覆写、seq 会倒退，
    // 北向的断点游标就全乱了（会把老数据当新数据重发，或漏发）。
    int64_t ring_seq_          = 0;
    int64_t sendCursorCached_  = 0;   // 覆写告警用，避免每行查库
    int64_t lastOverwriteWarn_ = 0;
    // 一次性迁移：删除环形改造前的老 cache 表（构造期调用，早于任何线程启动）
    void    migrateDropLegacyCache(const std::string& db_path);
    // 建表 + 按 KNOWN_POINTS 补齐缺列（老库升级时 ALTER ADD COLUMN，只增不改）
    void    ensureRingSchema_locked();
    void    loadRingSeq_locked();
    void    saveRingSeq_locked();
};

} // namespace industrial
