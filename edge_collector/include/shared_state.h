#pragma once
/**
 * shared_state.h — 采集器进程内的线程安全共享状态
 *
 * ★P3·D 拆进程前，这一段住在 edge_web/include/web_server.h 里★——那时 Web 编在
 * 采集器进程内，直接读这块内存。拆开后它是**采集器自己的状态**，Web 进程看不到，
 * 只能通过 state_snapshot.h 写出的快照文件间接看到。所以搬到采集器侧。
 */

#include "types.h"
#include "config.h"
#include <atomic>
#include <condition_variable>
#include <deque>
#include <mutex>
#include <string>
#include <unordered_map>
#include <ctime>

namespace industrial {

struct LogEntry {
    std::string timestamp;
    std::string level;
    std::string message;
};

// 每个设备（或总线上的单块表）的运行统计
struct DeviceStats {
    uint64_t    total_polls    = 0;
    uint64_t    good_polls     = 0;
    uint64_t    errors         = 0;
    uint64_t    mqtt_published = 0;
    std::string protocol;
    std::string start_time;
    std::string status = "连接中";   // 连接中 / 运行中 / 错误 / 已停止
};

// ── 线程安全共享状态 ─────────────────────────────────────────────────────────
struct SharedState {
    // key = 有效设备ID（单设备: entry.id; 总线表: entry.id/meter.id）
    mutable std::mutex points_mutex;
    std::unordered_map<std::string, DataPoints> device_points;

    mutable std::mutex stats_mutex;
    std::unordered_map<std::string, DeviceStats> device_stats;

    mutable std::mutex   log_mutex;
    std::deque<LogEntry> log_ring;
    static constexpr size_t LOG_RING_MAX = 500;

    std::atomic<bool>     running{true};
    std::atomic<bool>     paused{false};

    // 数据更新通知：设备数据更新时 notify_all。
    // 拆进程前唤醒的是 SSE 线程；现在唤醒的是快照写线程（SnapshotWriter），
    // 由它落盘 → inotify → Web 进程的 SSE。链路多一跳，实时性没变。
    mutable std::mutex      push_mtx_;
    std::condition_variable push_cv_;
    std::atomic<uint64_t>   push_seq_{0};

    mutable std::mutex config_mutex;
    AppConfig          config;
    std::string        config_path;

    // ── 更新方法 ────────────────────────────────────────────────────────────
    void updatePoints(const std::string& id, const DataPoints& pts) {
        { std::lock_guard<std::mutex> lk(points_mutex); device_points[id] = pts; }
        push_seq_.fetch_add(1, std::memory_order_relaxed);
        push_cv_.notify_all();
    }

    void addLog(const std::string& lvl, const std::string& msg) {
        time_t t = time(nullptr);
        char buf[16];
        // localtime 与 gmtime 共用同一块静态 tm，且 addLog 由所有线程调用。
        std::tm tmbuf{};
        localtime_r(&t, &tmbuf);
        strftime(buf, sizeof(buf), "%H:%M:%S", &tmbuf);
        { std::lock_guard<std::mutex> lk(log_mutex);
          log_ring.push_back({buf, lvl, msg});
          if (log_ring.size() > LOG_RING_MAX) log_ring.pop_front(); }
    }

    void incPoll(const std::string& id, int good, int total) {
        std::lock_guard<std::mutex> lk(stats_mutex);
        auto& s = device_stats[id];
        ++s.total_polls;
        if (good == total) ++s.good_polls;
        else               ++s.errors;
    }

    void incPublished(const std::string& id) {
        std::lock_guard<std::mutex> lk(stats_mutex);
        ++device_stats[id].mqtt_published;
    }

    void setStatus(const std::string& id, const std::string& status) {
        std::lock_guard<std::mutex> lk(stats_mutex);
        device_stats[id].status = status;
    }

    // 全局聚合统计（用于 Web 顶栏显示）
    uint64_t totalPolls() const {
        std::lock_guard<std::mutex> lk(stats_mutex);
        uint64_t n = 0;
        for (auto& kv : device_stats) n += kv.second.total_polls;
        return n;
    }
    uint64_t totalErrors() const {
        std::lock_guard<std::mutex> lk(stats_mutex);
        uint64_t n = 0;
        for (auto& kv : device_stats) n += kv.second.errors;
        return n;
    }
    uint64_t totalPublished() const {
        std::lock_guard<std::mutex> lk(stats_mutex);
        uint64_t n = 0;
        for (auto& kv : device_stats) n += kv.second.mqtt_published;
        return n;
    }
};

} // namespace industrial
