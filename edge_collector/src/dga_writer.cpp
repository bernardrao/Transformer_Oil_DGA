#include "dga_writer.h"

#include <sqlite3.h>
#include <spdlog/spdlog.h>

#include <algorithm>
#include <cctype>
#include <map>
#include <set>
#include <string>

namespace industrial {

namespace {

// 与 Python 侧 pipeline/storage.py 的 readings 表结构保持完全一致
// ★双写同步★ 本 CREATE 与 storage.py::SCHEMA 是**两份手写副本**，改一处必须改
// 另一处。谁先启动谁建表；若两份分叉，就看启动顺序静默出不同 schema。
constexpr const char* kSchema =
    "CREATE TABLE IF NOT EXISTS readings ("
    "  company_id     TEXT NOT NULL,"
    "  station_id     TEXT NOT NULL,"
    "  transformer_id TEXT NOT NULL,"
    "  ts             TEXT NOT NULL,"
    "  h2 REAL, ch4 REAL, c2h6 REAL, c2h4 REAL, c2h2 REAL,"
    // ★co/co2 可空，不进"五气缺一整条丢弃"那条规则★（2026-08-03 追加）
    // 固体绝缘（纸）的指示气体，也是 TDCG 的第六个组分。若把它们加进硬性要求，
    // CO 传感器一坏就会把整台的气体行全丢掉 —— 凭空多一条漏数通道，而那五种
    // 气体明明是好的。缺失写 NULL，用它们的判据各自"组分不全则不判"。
    "  co REAL, co2 REAL,"
    "  oil_temp       REAL,"
    "  core_current   REAL,"                 // 铁芯接地电流（同时刻，缺则 NULL）
    "  clamp_current  REAL,"                 // 夹件接地电流（同时刻，缺则 NULL）
    "  PRIMARY KEY (company_id, station_id, transformer_id, ts)"
    ");";
constexpr const char* kIndex =
    "CREATE INDEX IF NOT EXISTS idx_readings_dev_ts"
    " ON readings(company_id, station_id, transformer_id, ts);";

std::string lower(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(),
                   [](unsigned char c) { return (char)std::tolower(c); });
    return s;
}

// 采集点名 -> 规范名。与 Python 侧 collector_bridge.py 的 CANON 表保持一致。
// 表外的点名（微水/氧气/氮气…）会被忽略——它们照常上 MQTT 与 Web 展示，
// 只是不参与 IEC60599 三比值诊断，不进 readings。
// ★2026-08-03：CO/CO2 从"表外"移进来★ 此前诊断流水线根本看不到它们，
// 于是结论永远说不出"涉及固体绝缘"，而报警侧（bit5/6/7）早就在判了 ——
// 同一台设备，屏幕上报纤维素降解、诊断结论只字不提。三比值不用它们，
// 但 TDCG 速率判据要（TDCG 含 CO），纸绝缘的趋势也要。
const std::map<std::string, std::string>& canonMap() {
    static const std::map<std::string, std::string> m = {
        {"h2", "h2"},           {"hydrogen", "h2"},
        {"ch4", "ch4"},         {"methane", "ch4"},
        {"c2h6", "c2h6"},       {"ethane", "c2h6"},
        {"c2h4", "c2h4"},       {"ethylene", "c2h4"},
        {"c2h2", "c2h2"},       {"acetylene", "c2h2"},
        {"oil_temp", "oil_temp"}, {"oiltemp", "oil_temp"},
        {"temp", "oil_temp"},   {"temperature", "oil_temp"},
        {"core_current", "core_current"},   {"iron_core_current", "core_current"},
        {"clamp_current", "clamp_current"},
        {"co", "co"},           {"carbon_monoxide", "co"},
        {"co2", "co2"},         {"carbon_dioxide", "co2"},
    };
    return m;
}

// 五种特征气体：缺一不可（召回安全）
const char* kGases[5] = {"h2", "ch4", "c2h6", "c2h4", "c2h2"};

} // namespace

DgaWriter::~DgaWriter() {
    if (db_) {
        sqlite3_close(db_);
        db_ = nullptr;
    }
}

bool DgaWriter::exec(const char* sql) {
    char* err = nullptr;
    if (sqlite3_exec(db_, sql, nullptr, nullptr, &err) != SQLITE_OK) {
        spdlog::error("[dga_writer] SQL 失败: {}", err ? err : "?");
        if (err) sqlite3_free(err);
        return false;
    }
    return true;
}

bool DgaWriter::open(const std::string& db_path) {
    if (sqlite3_open(db_path.c_str(), &db_) != SQLITE_OK) {
        spdlog::error("[dga_writer] 打开数据库失败 {}: {}", db_path,
                      db_ ? sqlite3_errmsg(db_) : "?");
        if (db_) { sqlite3_close(db_); db_ = nullptr; }
        return false;
    }
    // WAL + busy_timeout：与诊断流水线(Python)共用同一文件时的并发前提。
    // 本侧只写 readings；Python 侧只写 diagnosis/review_event —— 写入方按表
    // 分离，正常情况下不会争锁，busy_timeout 只是廉价保险。
    exec("PRAGMA journal_mode=WAL;");
    // FULL：每次提交都 fsync WAL → 掉电零丢尾（NORMAL 已不损坏，只可能丢尾部几条）。
    // 代价实测每提交 +~3ms；readings 节流后提交稀疏，开销 <0.5%，可忽略。
    exec("PRAGMA synchronous=FULL;");
    exec("PRAGMA busy_timeout=5000;");
    if (!exec(kSchema) || !exec(kIndex)) return false;
    ensureColumns();          // 老库补齐 core_current/clamp_current（CREATE 不会补列）
    spdlog::info("[dga_writer] DGA 原始数据库就绪: {}", db_path);
    return true;
}

// 老 readings 表（无电流列）在此 ALTER 补齐。CREATE TABLE IF NOT EXISTS 对已存在
// 的表是空操作，不会加列 —— 与 cache_ring 的升级路径同理。已有行的新列为 NULL
// （当时没这数据，NULL=缺失，绝不补 0）。
void DgaWriter::ensureColumns() {
    std::set<std::string> have;
    sqlite3_stmt* st = nullptr;
    if (sqlite3_prepare_v2(db_, "PRAGMA table_info(readings);", -1, &st, nullptr) == SQLITE_OK) {
        while (sqlite3_step(st) == SQLITE_ROW) {
            const unsigned char* n = sqlite3_column_text(st, 1);
            if (n) have.insert(reinterpret_cast<const char*>(n));
        }
        sqlite3_finalize(st);
    }
    if (!have.count("core_current"))  exec("ALTER TABLE readings ADD COLUMN core_current REAL;");
    if (!have.count("clamp_current")) exec("ALTER TABLE readings ADD COLUMN clamp_current REAL;");
    if (!have.count("co"))            exec("ALTER TABLE readings ADD COLUMN co REAL;");
    if (!have.count("co2"))           exec("ALTER TABLE readings ADD COLUMN co2 REAL;");
}

DgaWrite DgaWriter::writeReading(const TransformerId& id, const DataPoints& points,
                                 std::string* dropped_reason) {
    auto fail = [&](const std::string& why) {
        if (dropped_reason) *dropped_reason = why;
        ++dropped_;
        return DgaWrite::Dropped;
    };

    if (!db_)      return fail("数据库未打开");
    if (!id.valid()) return fail("变压器身份不完整(需 company/station/transformer)");

    // 长表 -> 规范名取值；只收质量 GOOD 的点
    std::map<std::string, double> vals;
    std::string ts;
    for (const auto& p : points) {
        if (ts.empty() && !p.timestamp.empty()) ts = p.timestamp;
        auto it = canonMap().find(lower(p.name));
        if (it == canonMap().end()) continue;          // 非 DGA 点，忽略
        if (p.quality != Quality::GOOD) continue;      // 质量不合格 -> 视为缺失
        auto v = p.toDouble();
        if (!v.has_value()) continue;
        vals[it->second] = *v;
    }
    if (ts.empty()) ts = nowIso();

    // ★召回安全★ 五种气体缺一即整条丢弃，绝不用 0 顶替缺失值
    for (const char* g : kGases) {
        if (vals.find(g) == vals.end())
            return fail(std::string("气体缺失或质量非GOOD: ") + g);
    }

    // ── 事件感知节流 ──────────────────────────────────────────────────────────
    // 已过召回检查（五气齐全且 GOOD）。平稳期 15min 心跳一行；乙炔出现 / 气体越 deadband
    // 当拍即写。首条与心跳由 dgaShouldWrite 在事件判定之前保证（fail-open，见 dga_throttle.h）。
    const DgaGasSnapshot cur{ vals["h2"], vals["ch4"], vals["c2h6"], vals["c2h4"], vals["c2h2"] };
    const std::string key = id.company_id + "/" + id.station_id + "/" + id.transformer_id;
    const auto now = std::chrono::steady_clock::now();
    auto lit = last_.find(key);
    const bool has_last = (lit != last_.end());
    const double secs = has_last
        ? std::chrono::duration<double>(now - lit->second.t).count() : 0.0;
    if (!dgaShouldWrite(has_last, secs, DGA_HEARTBEAT_SEC, cur,
                        has_last ? lit->second.gas : DgaGasSnapshot{})) {
        ++throttled_;
        return DgaWrite::Throttled;   // 无变化、心跳未到 → 正常跳过（不告警）
    }

    static const char* kSql =
        "INSERT OR REPLACE INTO readings"
        "(company_id,station_id,transformer_id,ts,h2,ch4,c2h6,c2h4,c2h2,"
        "co,co2,oil_temp,core_current,clamp_current)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?);";
    sqlite3_stmt* st = nullptr;
    if (sqlite3_prepare_v2(db_, kSql, -1, &st, nullptr) != SQLITE_OK)
        return fail(std::string("prepare 失败: ") + sqlite3_errmsg(db_));

    sqlite3_bind_text(st, 1, id.company_id.c_str(),     -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(st, 2, id.station_id.c_str(),     -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(st, 3, id.transformer_id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(st, 4, ts.c_str(),                -1, SQLITE_TRANSIENT);
    sqlite3_bind_double(st, 5, vals["h2"]);
    sqlite3_bind_double(st, 6, vals["ch4"]);
    sqlite3_bind_double(st, 7, vals["c2h6"]);
    sqlite3_bind_double(st, 8, vals["c2h4"]);
    sqlite3_bind_double(st, 9, vals["c2h2"]);
    // CO/CO2/油温/电流缺失一律写 NULL（诊断侧可空；绝不用 0 冒充缺失值）。
    // 这些是**同一采样时刻**的量，与五种气体凑成一行，供趋势/证据比对。
    auto bindOpt = [&](int col, const char* key){
        auto it = vals.find(key);
        if (it == vals.end()) sqlite3_bind_null(st, col);
        else                  sqlite3_bind_double(st, col, it->second);
    };
    bindOpt(10, "co");
    bindOpt(11, "co2");
    bindOpt(12, "oil_temp");
    bindOpt(13, "core_current");
    bindOpt(14, "clamp_current");

    int rc = sqlite3_step(st);
    sqlite3_finalize(st);
    if (rc != SQLITE_DONE)
        return fail(std::string("写入失败: ") + sqlite3_errmsg(db_));

    last_[key] = { cur, now };   // 仅写入成功才更新参照（失败则下轮仍以旧行为准，自会重试）
    ++written_;
    return DgaWrite::Written;
}

} // namespace industrial
