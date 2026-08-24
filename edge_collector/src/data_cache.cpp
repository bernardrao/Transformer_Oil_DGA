// src/data_cache.cpp — SQLite 时序缓存实现
#include "data_cache.h"
#include "cache_schema.h"          // cache_ring 列清单的唯一真相源
#include <sqlite3.h>
#include <spdlog/spdlog.h>
#include <nlohmann/json.hpp>       // store 时把 batch JSON 铺进列
#include <ctime>
#include <set>
#include <string>
#include <unordered_map>
#include <sys/statvfs.h>   // migrateDropLegacyCache() 判空闲磁盘

namespace industrial {

using json = nlohmann::json;

// 每多少次写入触发一次清理
static constexpr int64_t PRUNE_EVERY = 200;

// 把 batch JSON payload 铺成列值：已知点入 vals/present + quality_mask，
// 未知点落 extra。解析失败/无 points 时整条落 extra、各列缺失（不补 0）。
// ★flushPending 与 v1 行迁移共用同一套逻辑，保证两条路径永远一致★
// ★只看 colIdx_（运行期权威），不看 CORE_POINTS★
DataCache::ParsedRow DataCache::parsePayload(const std::string& payload) const {
    ParsedRow pr;
    pr.vals.assign(cols_.size(), 0.0);
    pr.present.assign(cols_.size(), false);
    json extra = json::object();
    try {
        json j = json::parse(payload);
        auto pts = j.find("points");
        if (pts != j.end() && pts->is_object()) {
            for (auto it = pts->begin(); it != pts->end(); ++it) {
                const std::string& name = it.key();
                const json& pv = it.value();
                bool hasVal = pv.contains("value") && !pv["value"].is_null();
                bool good   = pv.value("quality", std::string()) == "GOOD";
                auto found = colIdx_.find(name);
                if (found != colIdx_.end()) {
                    int idx = found->second;
                    if (hasVal) { pr.vals[idx] = pv["value"].get<double>(); pr.present[idx] = true; }
                    if (hasVal && good) pr.mask |= qualityBit(idx);  // bit=1 仅当 存在且 GOOD
                } else {
                    extra[name] = pv;   // 未在冻结清单里 → 落 extra，不丢
                }
            }
        } else {
            extra["_raw"] = payload;
        }
    } catch (const std::exception& e) {
        extra["_unparsed"] = payload;
        spdlog::warn("[cache] payload 非 JSON，整体存入 extra: {}", e.what());
    }
    pr.extra = extra.empty() ? std::string() : extra.dump();
    return pr;
}

// cols_ 变化后重算派生：colIdx_ / selectCols_ / insertSql_
void DataCache::rebuildDerived_locked() {
    colIdx_.clear();
    for (size_t i = 0; i < cols_.size(); ++i) colIdx_[cols_[i]] = (int)i;

    // ★event_warn/event_alarm 放在 cols_ **之后**★：readRows 用固定偏移 5+idx 解 cols_，
    // 把报警两列排在尾部就不会顶掉那套偏移（否则解码全部错位）。
    selectCols_ = "seq,device_id,ts,quality_mask,extra";
    for (const auto& c : cols_) { selectCols_ += ','; selectCols_ += c; }
    selectCols_ += ",event_warn,event_alarm";

    std::string incols = "slot,seq,device_id,ts,quality_mask,extra";
    std::string invals = ":slot,:seq,:device_id,:ts,:quality_mask,:extra";
    for (const auto& c : cols_) { incols += ',' + c; invals += ",:" + c; }
    incols += ",event_warn,event_alarm";
    invals += ",:event_warn,:event_alarm";
    insertSql_ = "INSERT OR REPLACE INTO cache_ring(" + incols + ") VALUES(" + invals + ");";
}

DataCache::DataCache(const std::string& db_path, int retention_hours, int64_t max_rows,
                     const std::vector<std::string>& configured_points, bool schema_locked)
    : retention_hours_(retention_hours), max_rows_(max_rows),
      configuredPoints_(configured_points), schemaLocked_(schema_locked),
      last_flush_(std::chrono::steady_clock::now())
{
    if (sqlite3_open(db_path.c_str(), &db_) != SQLITE_OK) {
        spdlog::error("缓存数据库打开失败 {}: {}", db_path,
                      db_ ? sqlite3_errmsg(db_) : "?");
        if (db_) { sqlite3_close(db_); db_ = nullptr; }
        return;
    }
    exec("PRAGMA journal_mode=WAL;");
    // FULL：每提交 fsync WAL → 掉电零丢尾。cache_ring 批量提交(~1次/2s)，开销 ~0.15%。
    exec("PRAGMA synchronous=FULL;");
    // 与诊断流水线(Python)共用同一个 SQLite 文件时必需：并发写等待而不是直接
    // 报 SQLITE_BUSY("database is locked")。WAL 下写是串行的，等一会儿即可拿到锁。
    // 本侧只建/写 cache_ring、meta 两张表，与流水线的 readings/diagnosis/review_event
    // 不冲突。
    // ★例外★ migrateDropLegacyCache() 会 DROP 老的 cache 表并尝试 VACUUM，
    // 而 VACUUM 重建的是**整个库**，包括对方的表。它只在启动时跑一次、且拿不到
    // 独占锁就放弃（见该函数说明），不会在运行期干扰对方。
    exec("PRAGMA busy_timeout=5000;");
    // ── 环形缓存 ────────────────────────────────────────────────────────
    // slot 固定 0..N-1，写满一圈就地覆写最老的一条。
    //
    // ★为什么是环形而不是 INSERT+DELETE★ SQLite 的 DELETE **不会让文件变小**，
    // 只把页面放回 freelist 供复用。所以旧方案下文件会涨到"历史最大工作集"
    // 然后永远停在那儿；要真正归还磁盘只能 VACUUM（需要约两倍空间 + 独占锁，
    // 边缘端两样都不好安排）。环形让**行数恒定**：写满即到顶，不再增长。
    //
    // ★"永不 VACUUM" 只对 cache_ring 成立，不对整库★ 本库还与诊断流水线共用，
    // readings/diagnosis 走保留期 DELETE —— 那部分靠 freelist 复用封顶在"保留期
    // 工作集"，稳态不失控，日常也不用 VACUUM。唯一需要手动 VACUUM 的是**主动调小
    // 保留期或环大小**时（高水位卡在旧尺寸）。详见 TODO「VACUUM 定性订正」。
    // 注：变长 payload 的 INSERT OR REPLACE 有页内碎片，文件会略大于行数×均值，
    //     多列定长化后可消除（见 TODO 多列改造）。
    //
    // seq 是单调递增序号，兼作断点游标 —— 这样 querySince()/sendCursor() 的
    // 语义与改造前完全一致，北向排空那套逻辑一行都不用动。
    exec("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);");
    {
        std::lock_guard<std::mutex> lk(mtx_);
        ensureRingSchema_locked();     // 建表 / 老库补齐缺列（列清单见 cache_schema.h）
    }
    migrateDropLegacyCache(db_path);
    {
        std::lock_guard<std::mutex> lk(mtx_);
        loadRingSeq_locked();
    }
    spdlog::info("本地缓存就绪: {} (保留 {}h, 上限 {} 行)",
                 db_path, retention_hours_, (long long)max_rows_);
}

DataCache::~DataCache() {
    if (db_) {
        flush();           // 确保缓冲区数据在关闭前全部入库
        sqlite3_close(db_);
    }
}

// meta 读一个字符串键
static std::string metaGet(sqlite3* db, const char* key) {
    sqlite3_stmt* st = nullptr; std::string v;
    if (sqlite3_prepare_v2(db, "SELECT value FROM meta WHERE key=?;", -1, &st, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(st, 1, key, -1, SQLITE_TRANSIENT);
        if (sqlite3_step(st) == SQLITE_ROW) {
            const unsigned char* p = sqlite3_column_text(st, 0);
            if (p) v = reinterpret_cast<const char*>(p);
        }
        sqlite3_finalize(st);
    }
    return v;
}

// ── 建表 / 列冻结 / schema 演进 ──────────────────────────────────────────────
// 列权威是 meta.cache_columns（有序 JSON 数组，下标=bit 位）。本函数确定 cols_、
// 建/补齐列、把冻结清单落 meta，最后跑 v1→v2 行迁移。全部在构造期、设备线程
// 启动前完成 —— 天然满足“加字段时采集暂停”。
void DataCache::ensureRingSchema_locked() {
    if (!db_) return;

    // 1) 表已有哪些列
    std::set<std::string> have;
    bool tableExists = false;
    sqlite3_stmt* st = nullptr;
    if (sqlite3_prepare_v2(db_, "PRAGMA table_info(cache_ring);", -1, &st, nullptr) == SQLITE_OK) {
        while (sqlite3_step(st) == SQLITE_ROW) {
            tableExists = true;
            const unsigned char* n = sqlite3_column_text(st, 1);   // 1 = name
            if (n) have.insert(reinterpret_cast<const char*>(n));
        }
        sqlite3_finalize(st);
    }

    // 2) 载入冻结清单（唯一权威）；不存在则播种
    std::string frozen = metaGet(db_, "cache_columns");
    if (!frozen.empty()) {
        try {
            json arr = json::parse(frozen);
            cols_.clear();
            for (auto& e : arr) cols_.push_back(e.get<std::string>());
        } catch (const std::exception& e) {
            spdlog::error("[cache] meta.cache_columns 解析失败({})，拒绝启动缓存以免错位解码", e.what());
            sqlite3_close(db_); db_ = nullptr; return;
        }
    } else {
        // ★首次播种必须按核心序★ 已部署的 v2 库列序 == CORE_POINTS 序，
        // 旧行的 quality_mask 正是按这个序写的。若改按配置并集序播种，环里未上送
        // 的行会被错位解码（漏报通道）。所以一律 = coreColumns()。
        cols_ = coreColumns();
        spdlog::info("[cache] 首次冻结列清单：以 {} 个核心量播种", (int)cols_.size());
    }

    // 3) 校验（召回守卫）：bit 0..4 必须正好是五种特征气体
    for (int i = 0; i < RECALL_GASES_N; ++i) {
        if (i >= (int)cols_.size() || cols_[i] != RECALL_GASES[i]) {
            spdlog::error("[cache] 冻结清单 bit{} 应为 {}，实为 {} —— 召回判据依赖它，拒绝启动",
                          i, RECALL_GASES[i], i < (int)cols_.size() ? cols_[i].c_str() : "(缺)");
            sqlite3_close(db_); db_ = nullptr; return;
        }
    }
    // 核心量必须全在（未来若核心追加了新点，老冻结清单在此补齐；append-only 安全）
    auto inCols = [&](const std::string& n){ for (auto& c : cols_) if (c == n) return true; return false; };
    for (int i = 0; i < CORE_N; ++i)
        if (!inCols(CORE_POINTS[i])) cols_.push_back(CORE_POINTS[i]);

    // 4) 配置阶段测点：未锁定时按 append-only 追加成列；锁定则留给 extra
    if (!schemaLocked_) {
        for (const auto& p : configuredPoints_) {
            if (!inCols(p)) {
                cols_.push_back(p);
                spdlog::info("[cache] 配置阶段新增列：{}（append-only）", p);
            }
        }
    } else {
        int drop = 0;
        for (const auto& p : configuredPoints_) if (!inCols(p)) ++drop;
        if (drop)
            spdlog::info("[cache] schema 已锁定：{} 个配置点不在冻结清单内，将落 extra", drop);
    }

    // 5) 运行期上限守卫（quality_mask 是 63 位）
    if ((int)cols_.size() > CACHE_MAX_COLS) {
        spdlog::error("[cache] 冻结列数 {} 超过上限 {}（quality_mask 位数），拒绝启动",
                      (int)cols_.size(), CACHE_MAX_COLS);
        sqlite3_close(db_); db_ = nullptr; return;
    }

    // 6) 建表 / 补列
    std::string create =
        "CREATE TABLE IF NOT EXISTS cache_ring("
        "slot INTEGER PRIMARY KEY,"
        "seq INTEGER, device_id TEXT, ts TEXT,"
        "quality_mask INTEGER, extra TEXT";
    for (const auto& c : cols_) { create += ','; create += c; create += " REAL"; }
    create += ",event_warn INTEGER, event_alarm INTEGER";   // v3 装置级报警双掩码
    create += ");";
    exec(create.c_str());
    exec("CREATE INDEX IF NOT EXISTS idx_ring_seq ON cache_ring(seq);");
    // 已存在的表：CREATE IF NOT EXISTS 是空操作，缺列靠 ALTER 补（老 v1 表尤其）
    if (tableExists) {
        if (!have.count("quality_mask")) exec("ALTER TABLE cache_ring ADD COLUMN quality_mask INTEGER;");
        if (!have.count("extra"))        exec("ALTER TABLE cache_ring ADD COLUMN extra TEXT;");
        // v2→v3：报警双掩码。老行补 NULL（升级前无报警可漏），中心读 NULL 作 0。
        if (!have.count("event_warn"))   exec("ALTER TABLE cache_ring ADD COLUMN event_warn INTEGER;");
        if (!have.count("event_alarm"))  exec("ALTER TABLE cache_ring ADD COLUMN event_alarm INTEGER;");
        for (const auto& c : cols_) {
            if (!have.count(c)) {
                exec((std::string("ALTER TABLE cache_ring ADD COLUMN ") + c + " REAL;").c_str());
                spdlog::info("[cache] schema 演进：新增列 {}", c);
            }
        }
    }

    // 7) 落冻结清单 + 版本
    exec(("INSERT INTO meta(key,value) VALUES('cache_columns','"
          + json(cols_).dump() + "') ON CONFLICT(key) DO UPDATE SET value=excluded.value;").c_str());
    exec(("INSERT INTO meta(key,value) VALUES('cache_schema_version','"
          + std::to_string(CACHE_SCHEMA_VERSION)
          + "') ON CONFLICT(key) DO UPDATE SET value=excluded.value;").c_str());

    // 8) 派生量必须在解析/迁移之前算好（parsePayload 依赖 colIdx_）
    rebuildDerived_locked();

    // ── v1(JSON blob) → v2(多列) 行迁移 ─────────────────────────────────
    // 老版 cache_ring 是 (…,topic,payload)，数据在 payload blob 里。加了新列后
    // 老行的 REAL 列全 NULL —— 若不迁移，回读会把这些**未上送**的老行重建成空
    // points，等于北向静默丢数据。这里把每条 payload 解析进新列，payload 置 NULL。
    if (have.count("payload")) {
        sqlite3_stmt* q = nullptr;
        std::vector<std::pair<int64_t,std::string>> old;
        if (sqlite3_prepare_v2(db_,
                "SELECT seq,payload FROM cache_ring WHERE payload IS NOT NULL;",
                -1, &q, nullptr) == SQLITE_OK) {
            while (sqlite3_step(q) == SQLITE_ROW) {
                const unsigned char* p = sqlite3_column_text(q, 1);
                old.emplace_back(sqlite3_column_int64(q, 0),
                                 p ? reinterpret_cast<const char*>(p) : "");
            }
            sqlite3_finalize(q);
        }
        if (!old.empty()) {
            std::string set = "quality_mask=:quality_mask, extra=:extra, payload=NULL";
            for (const auto& c : cols_) { set += ", " + c + "=:" + c; }
            const std::string USQL = "UPDATE cache_ring SET " + set + " WHERE seq=:seq;";
            sqlite3_stmt* u = nullptr;
            if (sqlite3_prepare_v2(db_, USQL.c_str(), -1, &u, nullptr) == SQLITE_OK) {
                exec("BEGIN;");
                for (auto& [seq, payload] : old) {
                    ParsedRow pr = parsePayload(payload);
                    sqlite3_reset(u); sqlite3_clear_bindings(u);
                    sqlite3_bind_int64(u, sqlite3_bind_parameter_index(u, ":seq"), seq);
                    bindParsed(u, pr);
                }
                sqlite3_finalize(u);
                exec("COMMIT;");
            }
            spdlog::warn("[cache] v1→v2 迁移：{} 条 JSON blob 行已铺进多列（保留未上送数据）", old.size());
        }
    }
}

// 把 ParsedRow 的 mask/extra/各列绑定到已 reset 的语句（INSERT 与迁移 UPDATE 共用）
void DataCache::bindParsed(sqlite3_stmt* st, const ParsedRow& pr) const {
    sqlite3_bind_int64(st, sqlite3_bind_parameter_index(st, ":quality_mask"), pr.mask);
    int ei = sqlite3_bind_parameter_index(st, ":extra");
    if (pr.extra.empty()) sqlite3_bind_null(st, ei);
    else                  sqlite3_bind_text(st, ei, pr.extra.c_str(), -1, SQLITE_TRANSIENT);
    for (size_t idx = 0; idx < cols_.size(); ++idx) {
        std::string pn = std::string(":") + cols_[idx];
        int pi = sqlite3_bind_parameter_index(st, pn.c_str());
        if (pr.present[idx]) sqlite3_bind_double(st, pi, pr.vals[idx]);
        else                 sqlite3_bind_null(st, pi);   // ★缺失存 NULL，绝不补 0★
    }
    sqlite3_step(st);
}

// ── 一次性迁移：清掉环形改造前的老 cache 表 ─────────────────────────────────
// 环形改造把读写全部转到了 cache_ring，老的 cache 表就此没人读、没人写，
// 而原先的清理逻辑（prune）也已随之取消 —— 它会以"升级那一刻的体积"永久占盘。
// 实测一个跑了 27 小时的库里，老表占了 61 MB / 共 99 MB（62%）。
//
// ★这里会丢数据，是刻意的★ 老表里可能还有没上送的行。但升级后已经没有任何
// 代码路径会去读它、更不会去发它 —— 那些行在**升级的瞬间**就已经事实上作废了，
// DROP 只是把磁盘还回来。所以下面按"未上送"的口径把条数打进日志，
// 让运维知道这次丢了多少，而不是悄悄抹掉。
//
// VACUUM 是尽力而为：需要约两倍空闲磁盘 + 独占锁，任一不满足就跳过。
// 跳过也不要紧 —— DROP 之后那些页进了 freelist，环形写入会直接复用，
// 文件只是不缩小，**不会继续增长**。
void DataCache::migrateDropLegacyCache(const std::string& db_path) {
    if (!db_) return;

    sqlite3_stmt* st = nullptr;
    bool hasLegacy = false;
    if (sqlite3_prepare_v2(db_,
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cache';",
            -1, &st, nullptr) == SQLITE_OK) {
        hasLegacy = (sqlite3_step(st) == SQLITE_ROW);
    }
    sqlite3_finalize(st);
    if (!hasLegacy) return;                 // 全新部署，没有历史包袱

    long long rows = 0;
    st = nullptr;
    if (sqlite3_prepare_v2(db_, "SELECT COUNT(*) FROM cache;", -1, &st, nullptr) == SQLITE_OK
        && sqlite3_step(st) == SQLITE_ROW) {
        rows = sqlite3_column_int64(st, 0);
    }
    sqlite3_finalize(st);

    spdlog::warn("迁移：删除环形改造前的老 cache 表，共 {} 行。"
                 "★这些行不会再被上送★（升级后已无代码路径读取它们）", rows);

    exec("DROP TABLE IF EXISTS cache;");

    // ★必须一并清掉 send_cursor★ 老游标是 cache 表的**行 id**（升级前已涨到几万），
    // 新环的 seq 从 0 重新计数 —— 两者不是同一个编号空间。留着它，排空的
    // `WHERE seq > cursor` 会永远取不到行：北向**一条都不发，且不报任何错**，
    // 直到 seq 慢慢涨过那个旧值（3 台 ×5 秒实测要 27 小时）。
    // 同时 flushPending_locked() 的覆写告警 `victim > sendCursorCached_` 也不成立，
    // 两道保险一起失效。
    // 归零而不是设成当前 seq：宁可把环里已有的重发一遍（中心去重），也不留缺口。
    exec("DELETE FROM meta WHERE key='send_cursor';");
    spdlog::warn("迁移：已重置北向送达游标（老游标是 cache 行号，与环形 seq 不同源）");

    // 空闲页够不够、磁盘够不够，都不够就别 VACUUM
    long long pageCount = 0, pageSize = 0;
    auto pragmaInt = [&](const char* sql) -> long long {
        sqlite3_stmt* s = nullptr; long long v = 0;
        if (sqlite3_prepare_v2(db_, sql, -1, &s, nullptr) == SQLITE_OK
            && sqlite3_step(s) == SQLITE_ROW) v = sqlite3_column_int64(s, 0);
        sqlite3_finalize(s);
        return v;
    };
    pageCount = pragmaInt("PRAGMA page_count;");
    pageSize  = pragmaInt("PRAGMA page_size;");
    const long long dbBytes = pageCount * pageSize;

    struct statvfs vfs {};
    if (statvfs(db_path.c_str(), &vfs) == 0) {
        const long long freeBytes = (long long)vfs.f_bavail * (long long)vfs.f_frsize;
        if (freeBytes < dbBytes * 2) {
            spdlog::warn("迁移：跳过 VACUUM（需 ~{} MB 空闲，实有 {} MB）。"
                         "文件不会缩小，但空闲页会被环形复用，也不会继续增长。",
                         dbBytes * 2 / (1024 * 1024), freeBytes / (1024 * 1024));
            return;
        }
    }

    char* err = nullptr;
    if (sqlite3_exec(db_, "VACUUM;", nullptr, nullptr, &err) != SQLITE_OK) {
        // 多半是诊断流水线正开着这个库，拿不到独占锁。不是错误，下次启动再试。
        spdlog::warn("迁移：VACUUM 未执行（{}）。多为其他进程正在使用本库；"
                     "磁盘不会因此增长，下次启动会重试。", err ? err : "?");
        sqlite3_free(err);
        return;
    }
    spdlog::info("迁移完成：老 cache 表已删除，VACUUM 回收 {} MB",
                 (dbBytes - pragmaInt("PRAGMA page_count;") * pageSize) / (1024 * 1024));
}

void DataCache::exec(const char* sql) {
    if (!db_) return;
    char* err = nullptr;
    if (sqlite3_exec(db_, sql, nullptr, nullptr, &err) != SQLITE_OK) {
        spdlog::warn("缓存 SQL 失败: {} ({})", err ? err : "?", sql);
        sqlite3_free(err);
    }
}

void DataCache::store(const std::string& device_id, const std::string& ts,
                      const std::string& topic, const std::string& payload,
                      int64_t event_warn, int64_t event_alarm) {
    if (!db_) return;
    std::lock_guard<std::mutex> lk(mtx_);
    pending_.push_back({device_id, ts, topic, payload, event_warn, event_alarm});

    auto now     = std::chrono::steady_clock::now();
    auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
                       now - last_flush_).count();
    if (pending_.size() >= BATCH_FLUSH_SIZE || elapsed >= BATCH_FLUSH_MS) {
        flushPending_locked();
    }
}

void DataCache::flush() {
    if (!db_) return;
    std::lock_guard<std::mutex> lk(mtx_);
    flushPending_locked();
}

void DataCache::flushPending_locked() {
    if (pending_.empty()) return;
    const int64_t N = max_rows_ > 0 ? max_rows_ : 1000000;

    sqlite3_stmt* st = nullptr;
    if (sqlite3_prepare_v2(db_, insertSql_.c_str(), -1, &st, nullptr) != SQLITE_OK) {
        spdlog::error("[cache] INSERT 预编译失败: {}", sqlite3_errmsg(db_));
        return;
    }

    exec("BEGIN;");
    for (auto& row : pending_) {
        const int64_t seq  = ++ring_seq_;
        const int64_t slot = seq % N;

        // ★覆写未上送数据要出声★ 环转回来时，被盖掉的是 seq-N 那条。它若还在
        // 送达水位线之后，说明这条数据从没送到中心 —— 悄悄盖掉和有记录地盖掉，
        // 运维上完全是两回事。按整圈只报一次，避免刷屏。
        const int64_t victim = seq - N;
        if (victim > 0 && victim > sendCursorCached_ && victim > lastOverwriteWarn_) {
            spdlog::warn("缓存环已绕回：正在覆写**未上送**的数据(seq={}，水位线={})。"
                         "北向断连过久或环太小；数据将永久丢失",
                         (long long)victim, (long long)sendCursorCached_);
            lastOverwriteWarn_ = victim + N;   // 下一圈再报
        }

        // 已知点入各自 REAL 列 + quality_mask；未知点落 extra，不丢数据。
        ParsedRow pr = parsePayload(row.payload);

        sqlite3_reset(st);
        sqlite3_clear_bindings(st);
        sqlite3_bind_int64(st, sqlite3_bind_parameter_index(st, ":slot"), slot);
        sqlite3_bind_int64(st, sqlite3_bind_parameter_index(st, ":seq"), seq);
        sqlite3_bind_text (st, sqlite3_bind_parameter_index(st, ":device_id"), row.device_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text (st, sqlite3_bind_parameter_index(st, ":ts"), row.ts.c_str(), -1, SQLITE_TRANSIENT);
        // 报警双掩码：来自 PendRow（采集侧算好），非从 payload 解析 —— 故在此直接绑，
        // 不进 bindParsed（那条路径 v1 迁移也走，迁移行无报警、留 NULL 即可）。
        sqlite3_bind_int64(st, sqlite3_bind_parameter_index(st, ":event_warn"),  row.event_warn);
        sqlite3_bind_int64(st, sqlite3_bind_parameter_index(st, ":event_alarm"), row.event_alarm);
        bindParsed(st, pr);   // mask/extra/各列 + step
    }
    sqlite3_finalize(st);
    // 序号必须持久化：重启后接着数，否则 slot 会从头覆写、seq 会倒退，
    // 断点游标就全乱了。
    saveRingSeq_locked();
    exec("COMMIT;");
    pending_.clear();
    last_flush_ = std::chrono::steady_clock::now();
}

void DataCache::loadRingSeq_locked() {
    if (!db_) return;
    sqlite3_stmt* st = nullptr;
    // 以库里实际最大 seq 为准兜底：meta 若因异常掉电没落盘，也不会倒退。
    if (sqlite3_prepare_v2(db_,
            "SELECT MAX(IFNULL((SELECT CAST(value AS INTEGER) FROM meta"
            " WHERE key='ring_seq'),0), IFNULL((SELECT MAX(seq) FROM cache_ring),0));",
            -1, &st, nullptr) == SQLITE_OK) {
        if (sqlite3_step(st) == SQLITE_ROW) ring_seq_ = sqlite3_column_int64(st, 0);
        sqlite3_finalize(st);
    }
    if (sqlite3_prepare_v2(db_, "SELECT value FROM meta WHERE key='send_cursor';",
                           -1, &st, nullptr) == SQLITE_OK) {
        if (sqlite3_step(st) == SQLITE_ROW)
            sendCursorCached_ = sqlite3_column_int64(st, 0);
        sqlite3_finalize(st);
    }
    spdlog::info("[cache] 环形缓存就绪：容量 {} 行，续接 seq={}",
                 (long long)max_rows_, (long long)ring_seq_);
}

void DataCache::saveRingSeq_locked() {
    if (!db_) return;
    std::string sql = "INSERT INTO meta(key,value) VALUES('ring_seq','" +
                      std::to_string(ring_seq_) +
                      "') ON CONFLICT(key) DO UPDATE SET value=excluded.value;";
    exec(sql.c_str());
}

void DataCache::prune_locked() {
    // ★环形缓存不需要清理★ 写满一圈就地覆写最老的一条，文件大小恒定。
    // 保留这个空函数是为了不动调用点；旧的 DELETE + 保留期逻辑已删除 ——
    // 那套只会把页面放回 freelist，文件永远不缩，正是改环形要解决的问题。
}

// 从多列重建 batch JSON（与旧 blob 同形，doReplay 无感）。
// 列顺序 = selectCols_ = seq,device_id,ts,quality_mask,extra, <cols_...>。
// ★只按 cols_ 解码★ 与写入同源，跨版本也不会错位。
std::vector<CacheRow> DataCache::readRows(sqlite3_stmt* st) const {
    std::vector<CacheRow> out;
    while (sqlite3_step(st) == SQLITE_ROW) {
        CacheRow r;
        r.id        = sqlite3_column_int64(st, 0);
        auto txt = [&](int i){ const unsigned char* p = sqlite3_column_text(st,i);
                               return p ? std::string((const char*)p) : std::string(); };
        r.device_id = txt(1);
        r.ts        = txt(2);
        const int64_t mask = sqlite3_column_int64(st, 3);
        const std::string extraStr = txt(4);

        // topic 不再入库：所有 store 调用都是 device_id + "/batch"，直接重建。
        r.topic = r.device_id + "/batch";

        // ── 从列重建 batch JSON ─────────────────────────────────────────
        // ★重建纪律：NULL 列绝不补 0★ 缺失的点直接不出现在 points 里 ——
        // 中心的召回闸门看到特征气体缺失会丢弃该记录（偏保守，不漏）。
        // 有值但非 GOOD 的点照常带上其 quality，让中心自己判。
        json j;
        j["timestamp"] = r.ts;
        json points = json::object();
        for (size_t idx = 0; idx < cols_.size(); ++idx) {
            int col = 5 + (int)idx;   // 前 5 列是 seq,device_id,ts,quality_mask,extra
            if (sqlite3_column_type(st, col) == SQLITE_NULL) continue;   // 缺失 → 跳过
            json pv;
            pv["value"]   = sqlite3_column_double(st, col);
            pv["quality"] = (mask & qualityBit((int)idx)) ? "GOOD" : "BAD";
            points[cols_[idx]] = pv;
        }
        // extra 里的未知点合并回 points，保持通用设备数据完整。
        // ★防撞列★ extra 里若有与冻结列同名的键（理论上不该有），不能覆盖列值。
        if (!extraStr.empty()) {
            try {
                json ex = json::parse(extraStr);
                for (auto it = ex.begin(); it != ex.end(); ++it) {
                    if (colIdx_.count(it.key())) {
                        spdlog::warn("[cache] extra 键 {} 与冻结列同名，忽略以免遮蔽列值", it.key());
                        continue;
                    }
                    points[it.key()] = it.value();
                }
            } catch (...) { j["extra_raw"] = extraStr; }
        }
        j["points"] = std::move(points);
        // ── 装置级报警双掩码（v3）───────────────────────────────────────────
        // ★每行都带（含 0），这是「电平」语义的前提★：中心靠相邻行 diff 还原事件，
        // 缺了某行就断了 diff。列在 selectCols_ 尾部，偏移 = 5 + cols_.size()。
        // 老库(v2)行这两列为 NULL → 输出 0（升级前无报警，中心按无报警处理）。
        const int ewCol = 5 + (int)cols_.size();
        const int eaCol = ewCol + 1;
        j["event_warn"]  = (sqlite3_column_type(st, ewCol) == SQLITE_NULL)
                               ? 0 : sqlite3_column_int64(st, ewCol);
        j["event_alarm"] = (sqlite3_column_type(st, eaCol) == SQLITE_NULL)
                               ? 0 : sqlite3_column_int64(st, eaCol);
        r.payload = j.dump();
        out.push_back(std::move(r));
    }
    return out;
}

std::vector<CacheRow> DataCache::querySince(int64_t cursor, int limit) {
    std::lock_guard<std::mutex> lk(mtx_);
    if (!db_) return {};
    const std::string SQL =
        "SELECT " + selectCols_ + " FROM cache_ring "
        "WHERE seq>? ORDER BY seq ASC LIMIT ?;";
    sqlite3_stmt* st = nullptr;
    if (sqlite3_prepare_v2(db_, SQL.c_str(), -1, &st, nullptr) != SQLITE_OK) return {};
    sqlite3_bind_int64(st, 1, cursor);
    sqlite3_bind_int(st, 2, limit);
    auto rows = readRows(st);
    sqlite3_finalize(st);
    return rows;
}

std::vector<CacheRow> DataCache::queryRange(const std::string& start_ts,
                                            const std::string& end_ts,
                                            int64_t after_id, int limit) {
    std::lock_guard<std::mutex> lk(mtx_);
    if (!db_) return {};
    const std::string SQL =
        "SELECT " + selectCols_ + " FROM cache_ring "
        "WHERE ts>=? AND ts<=? AND seq>? ORDER BY seq ASC LIMIT ?;";
    sqlite3_stmt* st = nullptr;
    if (sqlite3_prepare_v2(db_, SQL.c_str(), -1, &st, nullptr) != SQLITE_OK) return {};
    sqlite3_bind_text(st, 1, start_ts.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(st, 2, end_ts.c_str(),   -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(st, 3, after_id);
    sqlite3_bind_int(st, 4, limit);
    auto rows = readRows(st);
    sqlite3_finalize(st);
    return rows;
}

int64_t DataCache::sendCursor() {
    std::lock_guard<std::mutex> lk(mtx_);
    if (!db_) return 0;
    sqlite3_stmt* st = nullptr;
    int64_t v = 0;
    if (sqlite3_prepare_v2(db_, "SELECT value FROM meta WHERE key='send_cursor';",
                           -1, &st, nullptr) == SQLITE_OK) {
        if (sqlite3_step(st) == SQLITE_ROW)
            v = sqlite3_column_int64(st, 0);
        sqlite3_finalize(st);
    }
    return v;
}

void DataCache::setSendCursor(int64_t cursor) {
    std::lock_guard<std::mutex> lk(mtx_);
    if (!db_) return;
    sendCursorCached_ = cursor;   // 覆写告警要用，别每行去查库
    std::string sql =
        "INSERT INTO meta(key,value) VALUES('send_cursor','" +
        std::to_string(cursor) +
        "') ON CONFLICT(key) DO UPDATE SET value=excluded.value;";
    exec(sql.c_str());
}

int64_t DataCache::maxId() {
    std::lock_guard<std::mutex> lk(mtx_);
    if (!db_) return 0;
    sqlite3_stmt* st = nullptr;
    int64_t v = 0;
    if (sqlite3_prepare_v2(db_, "SELECT IFNULL(MAX(seq),0) FROM cache_ring;",
                           -1, &st, nullptr) == SQLITE_OK) {
        if (sqlite3_step(st) == SQLITE_ROW) v = sqlite3_column_int64(st, 0);
        sqlite3_finalize(st);
    }
    return v;
}

int64_t DataCache::rowCount() {
    std::lock_guard<std::mutex> lk(mtx_);
    if (!db_) return 0;
    sqlite3_stmt* st = nullptr;
    int64_t v = 0;
    if (sqlite3_prepare_v2(db_, "SELECT COUNT(*) FROM cache_ring;",
                           -1, &st, nullptr) == SQLITE_OK) {
        if (sqlite3_step(st) == SQLITE_ROW) v = sqlite3_column_int64(st, 0);
        sqlite3_finalize(st);
    }
    return v;
}

} // namespace industrial
