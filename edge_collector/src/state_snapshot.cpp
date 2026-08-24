// state_snapshot.cpp — 把 SharedState 原子写成快照文件，供 Web 进程读

#include "state_snapshot.h"
#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include <cerrno>
#include <cstring>

using json = nlohmann::json;

namespace industrial {

namespace {
json logsToJsonArr(const std::deque<LogEntry>& logs) {
    json arr = json::array();
    for (const auto& e : logs)
        arr.push_back({{"ts", e.timestamp}, {"level", e.level}, {"msg", e.message}});
    return arr;
}

// AlertLimits → JSON。★键序与 alertRuleNames() 同一份★（加点位只改 alert_codes.h
// 那张表，这里自动跟上）。未标定的级是 NaN，必须写成 null 而不是 0 ——
// 0 在 GT 方向恒成立，前端会把每一项都染成最高级。
json alertLimitsToJson(const AlertLimits& a) {
    auto nn = [](double v) { return std::isnan(v) ? json(nullptr) : json(v); };
    json out = json::object();
    for (const auto& n : alertRuleNames()) {
        const AlertRule* r = alertRuleByName(a, n);
        if (!r) continue;
        out[n] = {{"warn", nn(r->warn_v)}, {"alarm", nn(r->alarm_v)},
                  {"danger", nn(r->danger_v)}, {"trip", nn(r->trip_v)},
                  {"op", alertOpStr(r->op)}};
    }
    out["c2h2_detect"] = a.c2h2_detect;
    return out;
}
}  // namespace

// ── 序列化（原 WebServer::buildAllJson，整体搬来）─────────────────────────────
std::string stateToJson(SharedState& state, int n) {
    json j;
    {
        json& s = j["status"];
        s["running"]        = state.running.load();
        s["paused"]         = state.paused.load();
        s["total_polls"]    = state.totalPolls();
        s["total_errors"]   = state.totalErrors();
        s["mqtt_published"] = state.totalPublished();
        std::lock_guard<std::mutex> lk(state.stats_mutex);
        json devArr = json::object();
        for (auto& kv : state.device_stats)
            devArr[kv.first] = {
                {"protocol",       kv.second.protocol},
                {"status",         kv.second.status},
                {"start_time",     kv.second.start_time},
                {"total_polls",    kv.second.total_polls},
                {"good_polls",     kv.second.good_polls},
                {"errors",         kv.second.errors},
                {"mqtt_published", kv.second.mqtt_published}};
        s["devices"] = devArr;
    }
    {
        // broker 串在 config 锁下取，不与 stats 锁嵌套（避免锁序问题）
        std::lock_guard<std::mutex> lk(state.config_mutex);
        if (!state.config.mqtt.broker.empty())
            j["status"]["broker"] = state.config.mqtt.broker + ":" +
                                    std::to_string(state.config.mqtt.port);

        // ★每台的生效阈值随快照一起出★（2026-08-14，按台分档 c 阶段）
        // 基础版 HMI 的 dga.js 此前把梯子写死在 JS 里（alert_limits.gen.js 是
        // **全网一份**），一台按 220kV 分档收紧过的机器，采集器判了告警而屏幕
        // 是绿的 —— 漏报，且四份对账也看不见（那四份对的都是全局那一份）。
        //
        // ★为什么放进快照而不是让前端另外去问一次配置★
        //   · 前端多一次请求就多一条失败路径，而失败时它只能退回全局值 ——
        //     对高电压等级的机器**方向是放宽**，正是漏报；
        //   · 快照是前端本来就在拉的东西，随数据一起到，天然同源、天然新鲜：
        //     判级用的阈值与显示用的阈值来自同一次 e.alerts，不可能漂移。
        // e.alerts 已是"全局 ∘ 本台覆盖"的成品（loadConfig 末尾算好），
        // 这里原样吐出去，前端不做任何合并 —— 合并逻辑只有一份实现。
        json lim = json::object();
        for (const auto& e : state.config.devices)
            lim[e.id] = alertLimitsToJson(e.alerts);
        j["alert_limits"] = lim;
    }
    {
        json result = json::object();
        std::lock_guard<std::mutex> lk(state.points_mutex);
        for (auto& kv : state.device_points) {
            result[kv.first] = json::array();
            for (auto& p : kv.second) {
                json item;
                item["name"]        = p.name;
                item["quality"]     = qualityStr(p.quality);
                item["timestamp"]   = p.timestamp;
                item["unit"]        = p.unit;
                item["description"] = p.description;
                auto v = p.toDouble();
                item["value"] = v.has_value() ? json(*v) : json(nullptr);
                result[kv.first].push_back(std::move(item));
            }
        }
        j["points"] = result;
    }
    {
        std::deque<LogEntry> logs;
        std::lock_guard<std::mutex> lk(state.log_mutex);
        auto& ring = state.log_ring;
        auto  beg  = ring.size() > size_t(n) ? ring.end() - n : ring.begin();
        logs = std::deque<LogEntry>(beg, ring.end());
        j["logs"] = logsToJsonArr(logs);
    }
    return j.dump();
}

// ── SnapshotWriter ───────────────────────────────────────────────────────────
SnapshotWriter::SnapshotWriter(SharedState& state, const RuntimeConfig& rt)
    : state_(state), rt_(rt) {}

SnapshotWriter::~SnapshotWriter() { stop(); }

bool SnapshotWriter::start() {
    // systemd 的 RuntimeDirectory= 一般已经建好；手工跑时兜底建一次。
    if (::mkdir(rt_.dir.c_str(), 0750) != 0 && errno != EEXIST) {
        spdlog::error("[snapshot] 运行时目录不可建 {}：{} —— Web 进程将拿不到数据",
                      rt_.dir, strerror(errno));
        return false;
    }
    if (!writeOnce()) return false;      // 先写一版：Web 早于第一轮采集起来也有东西看
    thread_ = std::thread([this] { loop(); });
    spdlog::info("[snapshot] 快照通道: {}（限流 {}ms）",
                 snapshotPath(rt_.dir), rt_.min_interval_ms);
    return true;
}

void SnapshotWriter::stop() {
    if (stop_.exchange(true)) return;
    state_.push_cv_.notify_all();
    if (thread_.joinable()) thread_.join();
    // ★退出时删掉快照★：留着的话 Web 会拿着一份"永远新鲜不了"的旧数据。
    // 删掉 → 文件不存在 → collectorAlive() 判 false → 界面如实显示"采集器未运行"。
    ::unlink(snapshotPath(rt_.dir).c_str());
}

bool SnapshotWriter::writeOnce() {
    const std::string body = stateToJson(state_, (int)SharedState::LOG_RING_MAX);
    const std::string tmp  = snapshotTmpPath(rt_.dir);
    const std::string dst  = snapshotPath(rt_.dir);

    // ★原子替换：写临时文件 → fsync 到位 → rename★
    // 直接覆写 dst 的话，读侧有概率读到写了一半的 JSON（每 5s 一次，早晚撞上）。
    {
        std::ofstream f(tmp, std::ios::binary | std::ios::trunc);
        if (!f) {
            spdlog::error("[snapshot] 打不开临时文件 {}：{}", tmp, strerror(errno));
            return false;
        }
        f.write(body.data(), (std::streamsize)body.size());
        f.flush();
        if (!f) {
            spdlog::error("[snapshot] 写入失败 {}（磁盘满？）", tmp);
            return false;
        }
    }
    if (::rename(tmp.c_str(), dst.c_str()) != 0) {
        spdlog::error("[snapshot] rename 失败 {} → {}：{}", tmp, dst, strerror(errno));
        ::unlink(tmp.c_str());
        return false;
    }
    return true;
}

void SnapshotWriter::loop() {
    using namespace std::chrono;
    uint64_t lastSeq  = state_.push_seq_.load(std::memory_order_relaxed);
    auto     lastWrite = steady_clock::now();

    // ★心跳写★ 设备全挂时 push_seq_ 不再跳，若只在跳变时写，快照 mtime 会冻住，
    // Web 会误判"采集器死了"——而实际上采集器活着、是设备断了（device.status=错误，
    // 这恰恰是必须显示出来的信息）。所以无论有没有更新都定期重写一版。
    const auto heartbeat = seconds(5);

    while (!stop_.load()) {
        {
            std::unique_lock<std::mutex> lk(state_.push_mtx_);
            state_.push_cv_.wait_for(lk, heartbeat, [&] {
                return stop_.load() ||
                       state_.push_seq_.load(std::memory_order_relaxed) != lastSeq;
            });
        }
        if (stop_.load()) break;

        // 合并限流：设备多的时候不让快照写变成新的热点
        auto since = duration_cast<milliseconds>(steady_clock::now() - lastWrite).count();
        if (since < rt_.min_interval_ms) {
            std::this_thread::sleep_for(milliseconds(rt_.min_interval_ms - since));
            if (stop_.load()) break;
        }

        lastSeq = state_.push_seq_.load(std::memory_order_relaxed);
        if (!writeOnce()) {
            // 写不出去别刷屏：退避 1s 再试（磁盘满/目录被删这类问题不会瞬间好）
            std::this_thread::sleep_for(seconds(1));
        }
        lastWrite = steady_clock::now();
    }
}

} // namespace industrial
