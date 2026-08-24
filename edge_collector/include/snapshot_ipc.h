#pragma once
/**
 * snapshot_ipc.h — 采集器 ↔ Web 进程的**契约**（P3·D 拆进程）
 *
 * ★这个头文件放在 edge_collector 侧，由 edge_web 反向 include —— 依赖方向必须是
 *  "Web 依赖采集器"，绝不能反过来。★ 见 edge_web/README.md「依赖方向」。
 *
 * 两条通道：
 *   出向（高频）采集器 → 快照文件 → Web   ：原子写(tmp+rename)，读侧永不见半截 JSON
 *   入向（低频）Web → Unix 套接字 → 采集器 ：一次连接一个请求，三个动词
 *
 * 本文件里全是**纯函数**（路径拼接、协议编解码、存活判据），不碰 I/O，
 * 可离线回归 —— 同 iec104_quality.h / dga_throttle.h / alert_codes.h 的一贯做法。
 */

#include <string>
#include <nlohmann/json.hpp>

namespace industrial {

// ── 运行时目录 ───────────────────────────────────────────────────────────────
// ★必须是 tmpfs★（默认 /run/... 由 systemd RuntimeDirectory= 建）。放 SD/eMMC 上
// 每 5s 一次写、一天 1.7 万次，边缘盘会被写穿。
struct RuntimeConfig {
    std::string dir              = "/run/industrial_collector";
    // 快照写入合并限流：push_seq_ 跳得再快，两次落盘也至少隔这么久。
    int         min_interval_ms  = 200;
    // 快照比这个还旧 → Web 认为采集器不在了（降级显示，不伪造数据）。
    // 取值要 > 最慢设备的轮询周期 + 快照限流，否则平稳工况会误判"挂了"。
    int         stale_after_s    = 30;
};

inline std::string snapshotPath(const std::string& dir) {
    return dir + "/snapshot.json";
}
inline std::string snapshotTmpPath(const std::string& dir) {
    // 与目标同目录 —— rename() 只有同文件系统内才是原子的。
    return dir + "/.snapshot.json.tmp";
}
inline std::string controlSockPath(const std::string& dir) {
    return dir + "/control.sock";
}

// ── 存活判据（纯函数）─────────────────────────────────────────────────────────
// age_s < 0 表示快照文件不存在。
// ★不存在 / 太旧都判为"不在"，绝不当作"正常"★ —— 与 alert_codes.h 里
// "缺失或坏质量绝不当正常置位" 同一条铁律：没有数据不等于数据正常。
inline bool collectorAlive(double age_s, int stale_after_s) {
    if (age_s < 0) return false;
    return age_s <= (double)stale_after_s;
}

// ── 控制协议（纯函数编解码）──────────────────────────────────────────────────
// 一次连接 = 一行请求 JSON + '\n'，一行响应 JSON + '\n'，然后关闭。
// 不做长连接、不做流水线 —— 这条通道只承载低频写操作（配置保存、启停），
// 简单到不可能出并发 bug 比省几个 syscall 重要得多。
namespace ctrl {

constexpr const char* kConfigGet   = "config_get";     // 取采集器**内存里**的活配置
constexpr const char* kConfigSet   = "config_set";     // 整份替换 + saveConfig() 落盘
constexpr const char* kConfigPatch = "config_patch";   // 局部热改（topic_prefix/qos/poll_interval）
constexpr const char* kControl     = "control";        // pause / resume / stop

inline std::string encodeRequest(const std::string& verb,
                                 const nlohmann::json& args = nlohmann::json::object()) {
    nlohmann::json j;
    j["verb"] = verb;
    j["args"] = args;
    return j.dump() + "\n";
}

struct Request {
    bool           valid = false;
    std::string    verb;
    nlohmann::json args = nlohmann::json::object();
    std::string    error;
};

inline Request decodeRequest(const std::string& line) {
    Request r;
    try {
        auto j = nlohmann::json::parse(line);
        if (!j.contains("verb") || !j["verb"].is_string()) {
            r.error = "缺少 verb";
            return r;
        }
        r.verb = j["verb"].get<std::string>();
        if (j.contains("args") && j["args"].is_object()) r.args = j["args"];
        r.valid = true;
    } catch (const std::exception& e) {
        r.error = std::string("请求非 JSON: ") + e.what();
    }
    return r;
}

inline std::string encodeOk(const nlohmann::json& data = nlohmann::json::object()) {
    nlohmann::json j;
    j["ok"]   = true;
    j["data"] = data;
    return j.dump() + "\n";
}

inline std::string encodeErr(const std::string& msg) {
    nlohmann::json j;
    j["ok"]    = false;
    j["error"] = msg;
    return j.dump() + "\n";
}

struct Reply {
    bool           ok = false;
    nlohmann::json data = nlohmann::json::object();
    std::string    error;
};

inline Reply decodeReply(const std::string& line) {
    Reply r;
    if (line.empty()) { r.error = "采集器无响应（套接字已关闭？）"; return r; }
    try {
        auto j = nlohmann::json::parse(line);
        r.ok = j.value("ok", false);
        if (j.contains("data") && j["data"].is_object()) r.data = j["data"];
        if (!r.ok) r.error = j.value("error", std::string("采集器返回失败但未给原因"));
    } catch (const std::exception& e) {
        r.error = std::string("响应非 JSON: ") + e.what();
    }
    return r;
}

}  // namespace ctrl
}  // namespace industrial
