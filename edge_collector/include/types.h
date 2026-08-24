#pragma once
/**
 * types.h — 公共数据结构
 * 支持协议: Modbus / IEC104 / IEC61850 / OPC-UA
 */
#include <string>
#include <variant>
#include <vector>
#include <optional>
#include <cstdint>
#include <cstring>
#include <chrono>
#include <sstream>
#include <iomanip>

namespace industrial {

// ── 质量标志 ───────────────────────────────────────────────────────────────────
enum class Quality : uint8_t { GOOD = 0, BAD = 1, UNCERTAIN = 2 };
inline const char* qualityStr(Quality q) {
    switch (q) {
        case Quality::GOOD:      return "GOOD";
        case Quality::BAD:       return "BAD";
        case Quality::UNCERTAIN: return "UNCERTAIN";
    }
    return "UNKNOWN";
}

// ── 点值 ───────────────────────────────────────────────────────────────────────
using PointValue = std::variant<std::monostate, bool, int32_t, uint32_t, float, double>;

// ── 单个采集点 ──────────────────────────────────────────────────────────────────
struct DataPoint {
    std::string name;
    PointValue  value;
    Quality     quality     = Quality::BAD;
    std::string timestamp;
    std::string unit;
    std::string description;
    PointValue  raw_value;

    std::optional<double> toDouble() const {
        return std::visit([](auto&& v) -> std::optional<double> {
            using T = std::decay_t<decltype(v)>;
            if constexpr (std::is_same_v<T, std::monostate>) return std::nullopt;
            else return static_cast<double>(v);
        }, value);
    }
};
using DataPoints = std::vector<DataPoint>;

// ── 协议选择 ───────────────────────────────────────────────────────────────────
enum class Protocol { MODBUS, IEC104, IEC61850, OPCUA, DLT645, DLT698 };

inline const char* protocolStr(Protocol p) {
    switch (p) {
        case Protocol::MODBUS:   return "MODBUS";
        case Protocol::IEC104:   return "IEC104";
        case Protocol::IEC61850: return "IEC61850";
        case Protocol::OPCUA:    return "OPCUA";
        case Protocol::DLT645:   return "DLT645";
        case Protocol::DLT698:   return "DLT698";
    }
    return "UNKNOWN";
}

// ── Modbus 配置 ─────────────────────────────────────────────────────────────────
enum class ModbusDataType { BOOL, INT16, UINT16, INT32, UINT32, FLOAT32 };
struct ModbusPoint {
    std::string    name;
    int            address   = 0;
    int            func_code = 3;
    ModbusDataType data_type = ModbusDataType::UINT16;
    float          scale     = 1.0f;
    float          offset    = 0.0f;
    std::string    unit;
    std::string    description;
};

// ── IEC104 配置 ─────────────────────────────────────────────────────────────────
struct IEC104Point {
    std::string name;
    int         ioa     = 0;
    int         type_id = 13;
    float       scale   = 1.0f;
    float       offset  = 0.0f;
    std::string unit;
    std::string description;
};

// ── IEC61850 配置 ───────────────────────────────────────────────────────────────
// IEC61850 以逻辑节点/数据属性路径寻址，格式: LD/LN$FC$DO$DA
// 例如: MEAS/MMXU1$MX$PhV$phsA$cVal$mag$f
struct IEC61850Point {
    std::string name;
    std::string object_ref;   // 完整对象引用: LDName/LNName.DOName.DAName
    std::string fc;           // 功能约束: MX(测量) ST(状态) CO(控制) CF(配置)等
    float       scale         = 1.0f;
    float       offset        = 0.0f;
    std::string unit;
    std::string description;
};

// ── OPC-UA 配置 ─────────────────────────────────────────────────────────────────
// OPC-UA 节点以 NodeId 寻址，支持数字/字符串/GUID 三种形式
// 例如: ns=2;i=1001  或  ns=2;s=Temperature
struct OpcUaPoint {
    std::string name;
    std::string node_id;      // 节点ID字符串，如 "ns=2;i=1001" 或 "ns=2;s=Temp"
    float       scale         = 1.0f;
    float       offset        = 0.0f;
    std::string unit;
    std::string description;
};

// ── DL/T 645-2007 ───────────────────────────────────────────────────────────────
struct Dlt645Point {
    std::string name;
    std::string data_id;   // 8位十六进制数据标识，MSB在前，如 "02010100"
    float       scale   = 1.0f;
    float       offset  = 0.0f;
    std::string unit;
    std::string description;
};

// 总线上单块表的配置（地址 + 点表）
struct MeterConfig645 {
    std::string id;
    std::string meter_address  = "000000000001";  // 12位十进制BCD
    std::vector<Dlt645Point> points;
};

// ── DL/T 698.45 ─────────────────────────────────────────────────────────────────
struct Dlt698Point {
    std::string name;
    std::string oad;       // 8位十六进制OAD，如 "02010100"
    float       scale   = 1.0f;
    float       offset  = 0.0f;
    std::string unit;
    std::string description;
};

struct MeterConfig698 {
    std::string id;
    std::string meter_address  = "000000000001";
    std::vector<Dlt698Point> points;
};

// ── 公共时间戳工具 ──────────────────────────────────────────────────────────────
inline std::string nowIso() {
    auto now = std::chrono::system_clock::now();
    auto t   = std::chrono::system_clock::to_time_t(now);
    auto ms  = std::chrono::duration_cast<std::chrono::milliseconds>(
                   now.time_since_epoch()) % 1000;
    // ★必须用 gmtime_r★ std::gmtime 返回的是**全局共享的静态 struct tm**。
    // 本函数被每个设备线程 + 发布线程 + DgaWriter 并发调用：A 线程正在 put_time
    // 读那块 tm，B 线程的 gmtime 就把它覆写了 —— 读到撕裂的时分秒，产出一个
    // 语法完全合法、但时间是错的时间戳。实测 59356 条里出了 5 条（0.008%），
    // 最离谱的一条超前 17 小时。
    //
    // ★为什么这不是"概率低可以忍"★ readings.ts 一旦被写进一个未来时刻，
    // snapshot_runner 的水位线 MAX(reading_ts) 就被顶到那个未来值，
    // 期间所有真实读数都会被当成"已判过"而**静默跳过** —— 一条坏时间戳
    // 换来一个长达十几小时的漏报窗口，且不报任何错。
    std::tm tmbuf{};
    gmtime_r(&t, &tmbuf);
    std::ostringstream oss;
    oss << std::put_time(&tmbuf, "%Y-%m-%dT%H:%M:%S")
        << '.' << std::setfill('0') << std::setw(3) << ms.count() << 'Z';
    return oss.str();
}

} // namespace industrial
