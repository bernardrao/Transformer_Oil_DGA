// snapshot_reader.cpp — 读采集器快照 + inotify 等更新

#include "snapshot_reader.h"
#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>
#include <fstream>
#include <sstream>
#include <chrono>
#include <cstring>
#include <cerrno>
#include <ctime>
#include <poll.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#include <unistd.h>

using json = nlohmann::json;

namespace industrial {

SnapshotReader::SnapshotReader(const RuntimeConfig& rt) : rt_(rt) {
    inotify_fd_ = ::inotify_init1(IN_NONBLOCK);
    if (inotify_fd_ < 0) {
        spdlog::warn("[snapshot] inotify 不可用（{}），SSE 退化为定时轮询",
                     strerror(errno));
        return;
    }
    // ★监听目录而不是文件★：写侧是 rename 替换，inode 每次都换 ——
    // 盯着文件的 watch 在第一次 rename 后就永远收不到事件了（静默失效）。
    // 盯目录的 IN_MOVED_TO 才能一直有效，顺带也覆盖了"采集器重启后重建目录内容"。
    watch_fd_ = ::inotify_add_watch(inotify_fd_, rt_.dir.c_str(),
                                    IN_MOVED_TO | IN_CREATE | IN_DELETE);
    if (watch_fd_ < 0) {
        // 采集器还没起来时目录可能不存在 —— 不是错误，轮询兜底即可
        spdlog::info("[snapshot] 暂时监听不了 {}（{}），先用轮询",
                     rt_.dir, strerror(errno));
    }
}

SnapshotReader::~SnapshotReader() {
    if (watch_fd_ >= 0 && inotify_fd_ >= 0) ::inotify_rm_watch(inotify_fd_, watch_fd_);
    if (inotify_fd_ >= 0) ::close(inotify_fd_);
}

SnapshotView SnapshotReader::read() const {
    SnapshotView v;
    const std::string path = snapshotPath(rt_.dir);

    struct stat st{};
    if (::stat(path.c_str(), &st) != 0) return v;    // age_s 保持 -1 = 不存在

    v.age_s = difftime(::time(nullptr), st.st_mtime);
    if (v.age_s < 0) v.age_s = 0;                    // 时钟微跳，别算成"未来"

    std::ifstream f(path, std::ios::binary);
    if (!f) return v;
    std::ostringstream ss;
    ss << f.rdbuf();
    v.body = ss.str();
    if (v.body.empty()) return v;

    v.ok    = true;
    v.alive = collectorAlive(v.age_s, rt_.stale_after_s);
    return v;
}

bool SnapshotReader::waitForChange(int timeout_ms) {
    if (inotify_fd_ < 0) {
        // 没有 inotify：让调用方按超时走心跳分支
        struct timespec ts{timeout_ms / 1000, (long)(timeout_ms % 1000) * 1000000L};
        ::nanosleep(&ts, nullptr);
        return false;
    }
    // 采集器晚于 Web 启动时目录才出现，这里补挂一次
    if (watch_fd_ < 0) {
        watch_fd_ = ::inotify_add_watch(inotify_fd_, rt_.dir.c_str(),
                                        IN_MOVED_TO | IN_CREATE | IN_DELETE);
    }

    pollfd pfd{inotify_fd_, POLLIN, 0};
    int pr = ::poll(&pfd, 1, timeout_ms);
    if (pr <= 0) return false;

    // 排空事件队列（一次 poll 可能对应多次写）。不关心具体文件名——这个目录里
    // 只有快照和套接字，任何事件都值得重读一次快照。但 ★IN_IGNORED 必须认★：
    // 目录被删（采集器 unit 带 RuntimeDirectory=、或人工清理）时 watch 会失效，
    // 不把 watch_fd_ 归位就再也收不到事件了 —— SSE **静默**退化成 3 秒心跳，
    // 页面看着"在更新"其实一直是超时兜底。
    alignas(alignof(struct inotify_event)) char buf[4096];
    ssize_t len;
    while ((len = ::read(inotify_fd_, buf, sizeof(buf))) > 0) {
        for (ssize_t off = 0; off + (ssize_t)sizeof(inotify_event) <= len; ) {
            auto* ev = reinterpret_cast<inotify_event*>(buf + off);
            if (ev->mask & (IN_IGNORED | IN_UNMOUNT)) watch_fd_ = -1;
            off += (ssize_t)sizeof(inotify_event) + (ssize_t)ev->len;
        }
    }
    return true;
}

std::string SnapshotReader::degradedJson(const std::string& reason) const {
    json j;
    j["status"] = {
        {"running",         false},
        {"paused",          false},
        {"total_polls",     0},
        {"total_errors",    0},
        {"mqtt_published",  0},
        {"devices",         json::object()},
        {"collector_alive", false},
        {"snapshot_age_s",  nullptr}
    };
    j["points"] = json::object();     // ★空，不是编造的零值★
    j["logs"]   = json::array({ json{
        {"ts",    ""},
        {"level", "ERROR"},
        {"msg",   "采集器未运行或快照不可用：" + reason}
    }});
    return j.dump();
}

std::string SnapshotReader::withLiveness(const std::string& snapshotBody,
                                         bool alive, double age_s) {
    try {
        json j = json::parse(snapshotBody);
        j["status"]["collector_alive"] = alive;
        j["status"]["snapshot_age_s"]  = age_s;
        if (!alive) {
            // 快照存在但过期：采集器可能被 kill -9（来不及删快照）。
            // ★不能照原样吐出去★ —— 那是一份陈旧数据，界面会显示成"当前值"。
            j["points"] = json::object();
            j["status"]["running"] = false;
        }
        return j.dump();
    } catch (const std::exception&) {
        // 快照是坏 JSON（理论上不该发生：写侧是原子替换）。宁可降级也不吐半截。
        json j;
        j["status"] = {{"running", false}, {"collector_alive", false},
                       {"devices", json::object()}};
        j["points"] = json::object();
        j["logs"]   = json::array({ json{{"ts",""},{"level","ERROR"},
                                         {"msg","快照文件内容损坏"}} });
        return j.dump();
    }
}

} // namespace industrial
