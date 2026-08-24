#pragma once
/**
 * dga_writer.h — 变压器 DGA 原始数据落库（采集器侧直写 readings 表）
 *
 * 架构分工（写入方按表分离，天生无并发冲突）：
 *      C++ 采集器  ——写——>  readings              （原始数据，本文件）
 *      Python 诊断 ——读——>  readings
 *                  ——写——>  diagnosis / review_event
 *      Web         ——读——>  以上全部
 *
 * 与 Python 侧 pipeline/storage.py 的 readings 表结构**必须完全一致**：
 *      (company_id, station_id, transformer_id, ts) 为主键，天然幂等去重。
 *
 * ★召回安全（务必保持，与 Python 侧同一条规则）★
 *      五种特征气体只要有一个缺失或质量非 GOOD，**整条丢弃**，绝不写库。
 *      理由：把缺失当 0 会让"低气体"看起来正常，直接制造漏报——这与整个系统
 *      "漏报清零"的目标相悖。油温/油位缺失可为 NULL（诊断侧支持无油温）。
 */
#include "types.h"
#include "dga_throttle.h"
#include <string>
#include <cstdint>
#include <chrono>
#include <unordered_map>

struct sqlite3;

namespace industrial {

// writeReading 结果：Written=已落库；Throttled=有意节流跳过（正常，不告警）；
// Dropped=按召回安全丢弃（气体不全/质量非GOOD，需告警排查）。
enum class DgaWrite { Written, Throttled, Dropped };

// 一台变压器的三级身份（与诊断流水线一致：公司 + 站点 + 变压器）
struct TransformerId {
    std::string company_id;
    std::string station_id;
    std::string transformer_id;
    bool valid() const {
        return !company_id.empty() && !station_id.empty() && !transformer_id.empty();
    }
};

class DgaWriter {
public:
    DgaWriter() = default;
    ~DgaWriter();
    DgaWriter(const DgaWriter&) = delete;
    DgaWriter& operator=(const DgaWriter&) = delete;

    /// 打开（或创建）数据库并建表。db_path 建议用**绝对路径**——采集器与诊断
    /// 进程工作目录不同，相对路径会各自指向不同文件。
    bool open(const std::string& db_path);
    bool isOpen() const { return db_ != nullptr; }

    /// 把一轮采集到的点位长表，转成 readings 的一行宽表写入（含事件感知节流）。
    /// 返回 DgaWrite：Written/Throttled/Dropped，见枚举说明。
    /// dropped_reason 可选，回填丢弃原因便于日志排查（仅 Dropped 时有意义）。
    DgaWrite writeReading(const TransformerId& id, const DataPoints& points,
                          std::string* dropped_reason = nullptr);

    int64_t written()   const { return written_; }
    int64_t dropped()   const { return dropped_; }
    int64_t throttled() const { return throttled_; }

private:
    bool exec(const char* sql);
    void ensureColumns();       // 老库补齐 core_current/clamp_current

    sqlite3* db_      = nullptr;
    int64_t  written_   = 0;
    int64_t  dropped_   = 0;
    int64_t  throttled_ = 0;

    // 每台变压器「上次已写入」的气体快照 + 时刻 —— deadband/心跳的参照（advisor #3：
    // 比的是上次**写入**行，不是上次样本，故累积漂移也能触发）。
    struct LastWritten {
        DgaGasSnapshot gas;
        std::chrono::steady_clock::time_point t;
    };
    std::unordered_map<std::string, LastWritten> last_;   // key = company/station/transformer
};

} // namespace industrial
