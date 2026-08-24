// control_server.cpp — Unix 域套接字控制通道服务端（跑在采集器进程里）

#include "control_server.h"
#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/stat.h>
#include <unistd.h>
#include <cerrno>
#include <cstring>
#include <poll.h>

using json = nlohmann::json;

namespace industrial {

ControlServer::ControlServer(SharedState& state, const RuntimeConfig& rt)
    : state_(state), rt_(rt) {}

ControlServer::~ControlServer() { stop(); }

bool ControlServer::start() {
    const std::string path = controlSockPath(rt_.dir);
    // 上次非正常退出会留下套接字文件，bind 会报 EADDRINUSE —— 先清掉。
    // 安全的做法本该是先试连接确认没人在听，但同一目录同一 unit 只可能有一个采集器
    // 实例（systemd 保证），这里直接删。
    ::unlink(path.c_str());

    fd_ = ::socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd_ < 0) {
        spdlog::error("[control] socket() 失败：{}", strerror(errno));
        return false;
    }
    sockaddr_un addr{};
    addr.sun_family = AF_UNIX;
    if (path.size() >= sizeof(addr.sun_path)) {
        spdlog::error("[control] 套接字路径过长（>{} 字节）：{}",
                      sizeof(addr.sun_path) - 1, path);
        ::close(fd_); fd_ = -1;
        return false;
    }
    std::strncpy(addr.sun_path, path.c_str(), sizeof(addr.sun_path) - 1);

    if (::bind(fd_, (sockaddr*)&addr, sizeof(addr)) != 0) {
        spdlog::error("[control] bind {} 失败：{}", path, strerror(errno));
        ::close(fd_); fd_ = -1;
        return false;
    }
    // 权限 = 认证。0660：只有同 uid/gid 的进程能连（Web 进程与采集器同为 root）。
    ::chmod(path.c_str(), 0660);

    if (::listen(fd_, 8) != 0) {
        spdlog::error("[control] listen 失败：{}", strerror(errno));
        ::close(fd_); fd_ = -1;
        return false;
    }
    thread_ = std::thread([this] { loop(); });
    spdlog::info("[control] 控制通道: {}", path);
    return true;
}

void ControlServer::stop() {
    if (stop_.exchange(true)) return;
    if (fd_ >= 0) { ::shutdown(fd_, SHUT_RDWR); ::close(fd_); fd_ = -1; }
    if (thread_.joinable()) thread_.join();
    ::unlink(controlSockPath(rt_.dir).c_str());
}

void ControlServer::loop() {
    while (!stop_.load()) {
        // poll 而非裸 accept：stop() 关 fd 时能干净退出，不留一个卡在 accept 的线程
        pollfd pfd{fd_, POLLIN, 0};
        int pr = ::poll(&pfd, 1, 500);
        if (stop_.load()) break;
        if (pr <= 0) continue;

        int cfd = ::accept(fd_, nullptr, nullptr);
        if (cfd < 0) { if (stop_.load()) break; continue; }

        // 一次连接 = 一行请求 + 一行响应。读超时 2s，防一个坏客户端把线程占死。
        timeval tv{2, 0};
        ::setsockopt(cfd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        ::setsockopt(cfd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

        std::string line;
        char buf[4096];
        ssize_t n;
        // 配置整份上传可能有几十 KB，读到 '\n' 为止
        while ((n = ::recv(cfd, buf, sizeof(buf), 0)) > 0) {
            line.append(buf, (size_t)n);
            if (line.find('\n') != std::string::npos) break;
            if (line.size() > 8u * 1024 * 1024) break;   // 上限，防内存打爆
        }
        std::string reply;
        if (line.empty()) {
            reply = ctrl::encodeErr("空请求");
        } else {
            auto nl = line.find('\n');
            reply = handle(nl == std::string::npos ? line : line.substr(0, nl));
        }
        ::send(cfd, reply.data(), reply.size(), MSG_NOSIGNAL);
        ::close(cfd);
    }
}

std::string ControlServer::handle(const std::string& line) {
    auto req = ctrl::decodeRequest(line);
    if (!req.valid) return ctrl::encodeErr(req.error);

    // ── 取活配置 ────────────────────────────────────────────────────────────
    // ★读采集器内存里的那份，不是读文件★：配置可被热改，读文件会拿到漂移的版本。
    if (req.verb == ctrl::kConfigGet) {
        std::string s;
        {
            std::lock_guard<std::mutex> lk(state_.config_mutex);
            s = appConfigToJsonString(state_.config);
        }
        json d;
        d["full"] = json::parse(s);
        return ctrl::encodeOk(d);
    }

    // ── 整份替换 ────────────────────────────────────────────────────────────
    if (req.verb == ctrl::kConfigSet) {
        try {
            if (!req.args.contains("full"))
                return ctrl::encodeErr("缺少 args.full");
            AppConfig newCfg = appConfigFromJsonString(req.args["full"].dump());
            // 保持历史行为：不允许通过 API 关掉 web
            newCfg.web.enabled = true;
            std::string path;
            {
                std::lock_guard<std::mutex> lk(state_.config_mutex);
                path = state_.config_path;
                state_.config = newCfg;
            }
            if (!path.empty()) saveConfig(newCfg, path);
            // ★热更新★：把新配置推给持有自己副本的组件（cache 段 → MqttPublisher）。
            // 不可热改/未实现的字段由对方出声告警，绝不静默。
            if (onApplied_) onApplied_(newCfg);
            state_.addLog("INFO", "配置已通过 Web API 保存");
            return ctrl::encodeOk();
        } catch (const std::exception& e) {
            return ctrl::encodeErr(e.what());
        }
    }

    // ── 局部热改（原 PUT /api/config）────────────────────────────────────────
    if (req.verb == ctrl::kConfigPatch) {
        try {
            const json& j = req.args;
            AppConfig snap;
            {
            std::lock_guard<std::mutex> lk(state_.config_mutex);
            if (j.contains("topic_prefix"))
                state_.config.mqtt.topic_prefix = j["topic_prefix"].get<std::string>();
            if (j.contains("qos"))
                state_.config.mqtt.qos = j["qos"].get<int>();
            if (j.contains("poll_interval") && j.contains("device_id")) {
                double iv = j["poll_interval"].get<double>();
                std::string did = j["device_id"].get<std::string>();
                for (auto& e : state_.config.devices) {
                    if (e.id != did) continue;
                    switch (e.protocol) {
                        case Protocol::MODBUS:   e.modbus.poll_interval   = iv; break;
                        case Protocol::IEC104:   e.iec104.poll_interval   = iv; break;
                        case Protocol::IEC61850: e.iec61850.poll_interval = iv; break;
                        case Protocol::OPCUA:    e.opcua.poll_interval    = iv; break;
                        case Protocol::DLT645:   e.dlt645.poll_interval   = iv; break;
                        case Protocol::DLT698:   e.dlt698.poll_interval   = iv; break;
                    }
                    break;
                }
            }
            if (!state_.config_path.empty()) {
                try { saveConfig(state_.config, state_.config_path); } catch (...) {}
            }
            snap = state_.config;
            }   // ★先放开 config_mutex 再回调★：回调会去拿 MqttPublisher 的锁，
                // 持锁跨回调是典型的锁序陷阱，哪怕今天还没有反向路径也不该埋。
            state_.addLog("INFO", "配置已热更新");
            if (onApplied_) onApplied_(snap);
            return ctrl::encodeOk();
        } catch (const std::exception& e) {
            return ctrl::encodeErr(e.what());
        }
    }

    // ── 启停 ────────────────────────────────────────────────────────────────
    if (req.verb == ctrl::kControl) {
        const std::string action = req.args.value("action", std::string());
        if      (action == "pause")  { state_.paused = true;   state_.addLog("WARN", "采集已暂停"); }
        else if (action == "resume") { state_.paused = false;  state_.addLog("INFO", "采集已恢复"); }
        else if (action == "stop")   { state_.running = false; state_.addLog("WARN", "程序停止指令"); }
        else return ctrl::encodeErr("未知 action: " + action);
        return ctrl::encodeOk();
    }

    return ctrl::encodeErr("未知 verb: " + req.verb);
}

} // namespace industrial
