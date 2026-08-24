// src/web_server.cpp — 边缘 HTTP 管理界面（★独立进程★，P3·D）
//
// 数据源全部在进程外，见 web_server.h 顶部与 edge_web/README.md。
// httplib v0.12.6：不定义 CPPHTTPLIB_ZLIB/OPENSSL/BROTLI_SUPPORT 即可禁用这些功能
#include <httplib.h>
#include "web_server.h"
#include "config.h"
#include "cache_hotcfg.h"   // live/restart 清单与热更新判据同源

// 编译期注入的源码 web/ 目录（CMake 传入），debug 模式默认从此处实时伺服
#ifndef IC_WEB_SOURCE_DIR
#define IC_WEB_SOURCE_DIR ""
#endif
// web_assets_gen.h 由 CMake add_custom_command 从 web/index.html 生成
#include "web_assets_gen.h"
#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>
#include <sqlite3.h>
#include <chrono>
#include <iomanip>
#include <sstream>
#include <fstream>
#include <thread>
#include <cstdint>
#include <sys/stat.h>
#include <sys/statvfs.h>

using json = nlohmann::json;
namespace industrial {

// ── 构造 / 析构 ───────────────────────────────────────────────────────────────
WebServer::WebServer(const AppConfig& cfg)
    : cfg_(cfg), snap_(cfg.runtime), ctl_(cfg.runtime),
      port_(cfg.web.port), bind_(cfg.web.bind),
      debug_(cfg.web.debug),
      debugRoot_(!cfg.web.debug_root.empty() ? cfg.web.debug_root
                                             : std::string(IC_WEB_SOURCE_DIR))
{
    const WebConfig& wcfg = cfg.web;
    if (wcfg.tls_enabled) {
        // HTTPS：用 SSLServer（is-a Server），证书无效则 listen 会静默失败，必须查
        auto ssl = std::make_unique<httplib::SSLServer>(
                       wcfg.tls_cert.c_str(), wcfg.tls_key.c_str());
        if (ssl->is_valid()) {
            tlsActive_ = true;
            svr_ = std::move(ssl);
            spdlog::info("Web HTTPS 已启用 (cert={}, key={})",
                         wcfg.tls_cert, wcfg.tls_key);
        } else {
            spdlog::error("HTTPS 证书/私钥无效 (cert={}, key={})，回退明文 HTTP；"
                          "可运行 scripts/gen_cert.sh 生成自签证书",
                          wcfg.tls_cert, wcfg.tls_key);
            svr_ = std::make_unique<httplib::Server>();
        }
    } else {
        svr_ = std::make_unique<httplib::Server>();
    }
}

WebServer::~WebServer() { stop(); }

void WebServer::start() {
    setupRoutes();
    const char* scheme = tlsActive_ ? "https" : "http";
    thread_ = std::thread([this, scheme] {
        spdlog::info("Web 管理界面: {}://{}:{}", scheme, bind_, port_);
        if (!svr_->listen(bind_.c_str(), port_)) {
            // ★区分"监听失败"与"被要求停机"★ stop() 之后 listen() 也返回 false，
            // 那不是失败。混为一谈会让每次正常停机都以退出码 1 收场，
            // 于是 Restart=on-failure 把它当崩溃拉起来，`systemctl stop` 停不掉。
            if (!stopping_.load(std::memory_order_relaxed)) {
                spdlog::error("Web 服务启动失败：{}:{} 无法监听（端口被占用或权限不足？）",
                              bind_, port_);
                listenFailed_.store(true, std::memory_order_release);
            }
        }
        threadDone_.store(true, std::memory_order_release);
    });
}

void WebServer::stop() {
    // ★先置停机意向，再关监听★ 顺序反了会有一个窗口：provider 刚检查完
    // stopping_（还是 false）就进入 3 秒等待，svr_->stop() 对它毫无作用。
    stopping_.store(true, std::memory_order_relaxed);
    svr_->stop();
    if (thread_.joinable()) thread_.join();
}

void WebServer::join() {
    if (thread_.joinable()) thread_.join();
}

// ── 路由注册 ─────────────────────────────────────────────────────────────────
void WebServer::setupRoutes() {
    // ★线程池放大到 64★ 默认池 = max(8, 核数-1)（本机 16 核 → 仅 15）。
    // /api/stream(SSE) 的 content-provider 阻塞在条件变量上，**每条 SSE 连接独占一个
    // 工作线程直到断开**；SSE 连接数一旦逼近池大小，常规请求(/api/all、/api/sysinfo、
    // /api/diagnosis)就抢不到线程 → 排队 → 前置隧道(cloudflared)超时 → 502。
    // SSE 线程大多阻塞不吃 CPU，64 足够 ~60 个客户端与常规请求并存。必须在 listen() 前设。
    svr_->new_task_queue = [] { return new httplib::ThreadPool(64); };

    // ★关掉 SO_REUSEPORT —— httplib 默认是开的★
    // 开着的后果不是"启动失败"，是**两个实例同时绑成功**，内核在它们之间
    // 轮流分发连接。于是一次失败的重启留下的旧进程会**接走一半请求**：
    // 半数刷新看到旧界面/旧配置，半数看到新的，日志里两边都"一切正常"。
    // ★这比干净地启动失败危险得多★ —— 端口冲突本该是一眼可见的硬错误。
    // 保留 SO_REUSEADDR：它只是允许跨过 TIME_WAIT 立刻重新绑定（重启必需），
    // 不会让两个活着的监听者共存。
    // socket_t 定义在 httplib.h 的**全局**作用域（不在 httplib 命名空间里）
    svr_->set_socket_options([](socket_t sock) {
        int yes = 1;
        setsockopt(sock, SOL_SOCKET, SO_REUSEADDR,
                   reinterpret_cast<const void*>(&yes), sizeof(yes));
    });

    // keep-alive 超时设为 1s：比前端 2s 轮询间隔短，确保每次 refresh 建新连接，
    // 避免浏览器复用已关闭的 stale 连接导致 ERR_CONNECTION_TIMED_OUT
    svr_->set_keep_alive_max_count(10);
    svr_->set_keep_alive_timeout(1);
    svr_->set_read_timeout(5, 0);
    svr_->set_write_timeout(5, 0);

    svr_->set_default_headers({
        {"Access-Control-Allow-Origin",  "*"},
        {"Access-Control-Allow-Methods", "GET,POST,PUT,OPTIONS"},
        {"Access-Control-Allow-Headers", "Content-Type"},
        {"Cache-Control",                "no-cache"}
    });
    svr_->Options(".*", [](const httplib::Request&, httplib::Response& res){
        res.status = 204;
    });

    // 静态资源：debug 模式从磁盘 web/ 目录实时伺服（改完刷新即可）；
    // 否则用编译时打包进 web_assets_gen.h 的字节数组。
    bool mounted = false;
    if (debug_ && !debugRoot_.empty()) {
        mounted = svr_->set_mount_point("/", debugRoot_);
        if (mounted)
            spdlog::warn("【DEBUG】前端从磁盘实时伺服: {}（改完刷新即可，无需重编）",
                         debugRoot_);
        else
            spdlog::error("【DEBUG】挂载 {} 失败，回退到编译内嵌前端", debugRoot_);
    }
    if (!mounted) {
        // 编译内嵌：从生成的资源表注册各路由
        for (size_t i = 0; i < WEB_ASSET_COUNT; ++i) {
            const auto& a = WEB_ASSETS[i];
            std::string body(a.data, a.size);
            std::string mime = a.mime;
            svr_->Get(a.path, [body, mime](const httplib::Request&, httplib::Response& res){
                res.set_content(body, mime.c_str());
            });
        }
    }

    svr_->Get("/api/all",             [this](auto& q, auto& r){ handleApiAll(q, r); });
    svr_->Get("/api/stream",          [this](auto& q, auto& r){ handleApiStream(q, r); });
    svr_->Get("/api/status",          [this](auto& q, auto& r){ handleApiStatus(q, r); });
    svr_->Get("/api/points",          [this](auto& q, auto& r){ handleApiPoints(q, r); });
    svr_->Get("/api/logs",            [this](auto& q, auto& r){ handleApiLogs(q, r); });
    svr_->Get("/favicon.ico",         [](const httplib::Request&, httplib::Response& r){ r.status = 204; });
    svr_->Get("/api/config",          [this](auto& q, auto& r){ handleApiConfig(q, r); });
    svr_->Put("/api/config",          [this](auto& q, auto& r){ handleApiConfigPut(q, r); });
    svr_->Get("/api/config/full",     [this](auto& q, auto& r){ handleApiConfigFullGet(q, r); });
    svr_->Post("/api/config/full",    [this](auto& q, auto& r){ handleApiConfigFullPost(q, r); });
    svr_->Post("/api/control",        [this](auto& q, auto& r){ handleApiControl(q, r); });
    svr_->Get("/api/diagnosis",       [this](auto& q, auto& r){ handleApiDiagnosis(q, r); });
    svr_->Get("/api/sysinfo",         [this](auto& q, auto& r){ handleApiSysinfo(q, r); });
}

// ── 快照 → 对外响应体 ─────────────────────────────────────────────────────────
// ★这里没有任何"组装"：快照文件的内容**就是**原来 buildAllJson 的输出★，
//   序列化那段整体搬到了 edge_collector/src/state_snapshot.cpp。所以拆进程对
//   前端是透明的 —— 只多了 status.collector_alive / snapshot_age_s 两个字段。
std::string WebServer::currentAllJson(int n) {
    auto v = snap_.read();
    if (!v.ok)
        return snap_.degradedJson(v.age_s < 0 ? "快照文件不存在" : "快照文件读不出内容");

    std::string body = SnapshotReader::withLiveness(v.body, v.alive, v.age_s);

    // 快照恒定带满 500 条日志，按请求参数裁剪在读侧做（写侧不该为每个客户端裁）
    try {
        json j = json::parse(body);
        if (j.contains("logs") && j["logs"].is_array() && (int)j["logs"].size() > n) {
            json trimmed = json::array();
            auto& arr = j["logs"];
            for (size_t i = arr.size() - (size_t)n; i < arr.size(); ++i)
                trimmed.push_back(arr[i]);
            j["logs"] = std::move(trimmed);
            body = j.dump();
        }
    } catch (const std::exception&) { /* withLiveness 已保证是合法 JSON，兜底不动 */ }
    return body;
}

// ── /api/all ─────────────────────────────────────────────────────────────────
void WebServer::handleApiAll(const httplib::Request& req, httplib::Response& res) {
    int n = 80;
    if (req.has_param("n")) try { n = std::stoi(req.get_param_value("n")); } catch(...) {}
    res.set_content(currentAllJson(std::min(n, 500)), "application/json");
}

// ── /api/stream  Server-Sent Events ──────────────────────────────────────────
// ★实时性没有退化★：不是轮询数据库，而是 inotify 等采集器 rename 快照 ——
// 采集器写完的下一毫秒这里就醒，与拆分前"采集线程 notify 条件变量"等价。
//: SSE 每帧最多等多久（没有新快照就发一次心跳）——原来是一次 waitForChange(3000)。
//: 切成小片只为**留出停机检查点**，总时长不变，推送实时性也不变。
static constexpr int kSseWaitMs  = 3000;
static constexpr int kSseSliceMs = 200;

void WebServer::handleApiStream(const httplib::Request&, httplib::Response& res) {
    res.set_header("Content-Type",      "text/event-stream");
    res.set_header("Cache-Control",     "no-cache");
    res.set_header("X-Accel-Buffering", "no");   // 禁用 nginx 缓冲

    // ★每条连接一个 SnapshotReader，且必须在回调**外**创建、由 lambda 持有★
    // 各客户端要有各自的 inotify fd（共用一个会互相吃掉事件，只有一个客户端收到更新）；
    // 而"每帧新建一个"则会丢窗口：在 sink.write 返回到下一次 inotify_add_watch 之间
    // 落地的那次 rename，新 fd 无从知晓 —— 拆分前 wait_for 是**先取 seq 再阻塞**，
    // 结构上不会漏。这里再加一道 mtime 比对补齐：等之前先看快照是不是已经比上次发的新。
    auto watcher = std::make_shared<SnapshotReader>(cfg_.runtime);
    res.set_chunked_content_provider("text/event-stream",
        [this, watcher, first = true, lastAge = 0.0, lastSent = std::chrono::steady_clock::now()]
        (size_t /*offset*/, httplib::DataSink& sink) mutable -> bool {
            // ★返回 false = 结束这条流★ 这是本进程能被 SIGTERM 停下来的唯一出口：
            // httplib 的 stop() 关的是监听套接字，**打断不了正在跑的 provider**。
            // 只要这里一直返回 true，工作线程就不退、listen() 回不来、join() 卡死，
            // systemd 等满 TimeoutStopSec=10 才 SIGKILL，单元停在 failed。
            // ★而"单元长期停在 failed"会掩盖真正的崩溃★ —— 人会学会忽略它。
            if (stopping_.load(std::memory_order_relaxed)) return false;
            if (first) {
                first = false;   // 连接建立后立即推一次当前数据
            } else {
                // 快照的"绝对新鲜时刻" = now - age。比上次发出去的那份新 → 直接发，不等。
                auto v = snap_.read();
                double elapsed = std::chrono::duration<double>(
                                     std::chrono::steady_clock::now() - lastSent).count();
                bool newerAlready = v.ok && (v.age_s < lastAge + elapsed - 0.05);
                if (!newerAlready) {
                    // ★等待必须切片★ 一次 waitForChange(3000) 里没有任何检查点，
                    // 停机时最坏要等满 3 秒；切成 200ms 一片后，停机反应 < 0.2s。
                    // 切片不改变语义：inotify 有事件时任何一片都会立刻返回 true。
                    bool changed = false;
                    for (int waited = 0; waited < kSseWaitMs; waited += kSseSliceMs) {
                        if (stopping_.load(std::memory_order_relaxed)) return false;
                        if (watcher->waitForChange(kSseSliceMs)) { changed = true; break; }
                    }
                    if (!changed) {
                        if (stopping_.load(std::memory_order_relaxed)) return false;
                        static const std::string hb = ": hb\n\n";
                        return sink.write(hb.data(), hb.size());
                    }
                }
            }
            auto v = snap_.read();
            lastAge  = v.ok ? v.age_s : 0.0;
            lastSent = std::chrono::steady_clock::now();
            std::string body = "data: " + currentAllJson(40) + "\n\n";
            return sink.write(body.data(), body.size());
        }
    );
}

// ── /api/status ──────────────────────────────────────────────────────────────
void WebServer::handleApiStatus(const httplib::Request&, httplib::Response& res) {
    try {
        json j = json::parse(currentAllJson(1));
        res.set_content(j["status"].dump(), "application/json");
    } catch (const std::exception& e) {
        res.status = 500;
        res.set_content(json{{"error", e.what()}}.dump(), "application/json");
    }
}

// ── /api/points ──────────────────────────────────────────────────────────────
void WebServer::handleApiPoints(const httplib::Request& req, httplib::Response& res) {
    std::string filter = req.has_param("id") ? req.get_param_value("id") : "";
    try {
        json j = json::parse(currentAllJson(1));
        json pts = j.value("points", json::object());
        if (!filter.empty()) {
            json only = json::object();
            if (pts.contains(filter)) only[filter] = pts[filter];
            pts = std::move(only);
        }
        res.set_content(pts.dump(), "application/json");
    } catch (const std::exception& e) {
        res.status = 500;
        res.set_content(json{{"error", e.what()}}.dump(), "application/json");
    }
}

// ── /api/logs ────────────────────────────────────────────────────────────────
void WebServer::handleApiLogs(const httplib::Request& req, httplib::Response& res) {
    int n = 100;
    if (req.has_param("n")) try { n = std::stoi(req.get_param_value("n")); } catch(...) {}
    try {
        json j = json::parse(currentAllJson(std::min(n, 500)));
        res.set_content(j.value("logs", json::array()).dump(), "application/json");
    } catch (const std::exception& e) {
        res.status = 500;
        res.set_content(json{{"error", e.what()}}.dump(), "application/json");
    }
}

// ── 活配置：向采集器要，不读文件 ───────────────────────────────────────────────
// ★为什么不直接读 stack.json★：配置可以被热改（PUT /api/config），采集器内存里
// 那份才是正在生效的。读文件会在"改了还没落盘"的窗口里给出漂移的答案。
static bool fetchLiveConfig(const ControlClient& ctl, AppConfig& out, std::string& err) {
    auto rep = ctl.call(ctrl::kConfigGet);
    if (!rep.ok) { err = rep.error; return false; }
    if (!rep.data.contains("full")) { err = "采集器返回缺少 full"; return false; }
    try {
        out = appConfigFromJsonString(rep.data["full"].dump());
        return true;
    } catch (const std::exception& e) {
        err = std::string("解析采集器配置失败: ") + e.what();
        return false;
    }
}

// 采集器不在时的统一出口：503 + 明确原因。★不返回空配置伪装成"没有设备"★
static void replyCollectorDown(httplib::Response& res, const std::string& err) {
    res.status = 503;
    json j; j["ok"] = false; j["error"] = err;
    res.set_content(j.dump(), "application/json");
}

// ── /api/config GET ───────────────────────────────────────────────────────────
void WebServer::handleApiConfig(const httplib::Request&, httplib::Response& res) {
    AppConfig cfg;
    std::string err;
    if (!fetchLiveConfig(ctl_, cfg, err)) { replyCollectorDown(res, err); return; }

    json j;
    j["mqtt"]["broker"]       = cfg.mqtt.broker;
    j["mqtt"]["port"]         = cfg.mqtt.port;
    j["mqtt"]["topic_prefix"] = cfg.mqtt.topic_prefix;
    j["mqtt"]["qos"]          = cfg.mqtt.qos;
    j["mqtt"]["keepalive"]    = cfg.mqtt.keepalive;
    j["web"]["port"]    = cfg.web.port;
    j["web"]["enabled"] = cfg.web.enabled;

    json devArr = json::array();
    for (auto& e : cfg.devices) {
        json d;
        d["id"]       = e.id;
        d["enabled"]  = e.enabled;
        d["protocol"] = protocolStr(e.protocol);
        d["poll_interval"] = e.pollInterval();
        switch (e.protocol) {
            case Protocol::MODBUS:
                d["endpoint"] = e.modbus.host+":"+std::to_string(e.modbus.port);
                d["point_count"] = (int)e.modbus.points.size();
                break;
            case Protocol::IEC104:
                d["endpoint"] = e.iec104.host+":"+std::to_string(e.iec104.port);
                d["point_count"] = (int)e.iec104.points.size();
                break;
            case Protocol::IEC61850:
                d["endpoint"] = e.iec61850.host+":"+std::to_string(e.iec61850.port);
                d["point_count"] = (int)e.iec61850.points.size();
                break;
            case Protocol::OPCUA:
                d["endpoint"] = e.opcua.endpoint_url;
                d["point_count"] = (int)e.opcua.points.size();
                break;
            case Protocol::DLT645:
                d["endpoint"] = e.dlt645.connection_type=="tcp"
                    ? e.dlt645.host+":"+std::to_string(e.dlt645.tcp_port)
                    : e.dlt645.serial_port;
                d["meter_count"] = (int)e.dlt645.meters.size();
                break;
            case Protocol::DLT698:
                d["endpoint"] = e.dlt698.connection_type=="tcp"
                    ? e.dlt698.host+":"+std::to_string(e.dlt698.tcp_port)
                    : e.dlt698.serial_port;
                d["meter_count"] = (int)e.dlt698.meters.size();
                break;
        }
        devArr.push_back(std::move(d));
    }
    j["devices"] = devArr;
    res.set_content(j.dump(2), "application/json");
}

// ── /api/config PUT（热更新：MQTT参数 / 轮询周期）────────────────────────────
void WebServer::handleApiConfigPut(const httplib::Request& req, httplib::Response& res) {
    json body;
    try { body = json::parse(req.body); }
    catch (const std::exception& e) {
        res.status = 400;
        res.set_content(json{{"ok",false},{"error",e.what()}}.dump(), "application/json");
        return;
    }
    // 改配置这件事整体交给采集器做（它才有那份内存 + config_path）。
    // ★不在 Web 侧改文件★：两个进程同时写 stack.json 必然打架。
    auto rep = ctl_.call(ctrl::kConfigPatch, body);
    if (!rep.ok) { replyCollectorDown(res, rep.error); return; }
    // 本端点能改的三个字段（topic_prefix / qos / poll_interval）恰好**全是 live 的**，
    // 说出来，别让调用方去猜。
    json resp;
    resp["ok"]      = true;
    resp["message"] = "已热更新，立即生效（无需重启）";
    resp["live"]    = json::array({"mqtt.topic_prefix","mqtt.qos","devices[].poll_interval"});
    res.set_content(resp.dump(), "application/json");
}

// ── 「哪些配置改完立刻生效」的**唯一事实来源** ────────────────────────────────
//
// ★这段以前是错的，而且是"接口主动给出错误保证"这一类错★：原先回
// live=["mqtt","cache","logging"] / restart=["devices","web"]，七项里只对了两项——
//   · cache   声称 live，实则**不生效**：MqttPublisher 的 cacheCfg_ 只在启动时赋值一次，
//             没有任何更新入口，回放线程读的是冻结副本。实测把 replay_rate_ms 50→0，
//             接口回 200 +"立即生效"，吞吐仍精确停在 20 行/秒(=1000/50)。
//   · logging 声称 live，实则**不生效**：initLogger 全程只在 main() 里调一次。
//   · devices 声称要重启，但其中 poll_interval **是 live 的**（采集循环每轮重读）。
//   · alerts（报警阈值）**两个清单里都没有**，而它恰恰是 live 的 —— 现场标定最常改的
//             就是它，改完到底生不生效，接口一个字没说。
//
// ★判据（改采集器时必须同步改这里）★：凡是采集循环**每轮在 config_mutex 下重读**的
// 字段才算 live。见 edge_collector/src/main.cpp 三个采集循环里那段统一的
// 「加锁 → 取 poll_interval / topic_prefix / qos / retain / alerts」。其余都是
// 启动/建连时读一次的，必须重启。
//
// ★粒度必须到字段★：按整段说必然说错——mqtt 段里 topic_prefix 是 live 的、
// broker/port 不是；devices 段里 poll_interval 是 live 的、连接参数不是。
static json liveFields() {
    json a = json::array({
        "mqtt.topic_prefix", "mqtt.qos", "mqtt.retain",
        "alerts.*",                    // 报警阈值：三个采集循环每轮拷出
        "devices[].poll_interval"
    });
    // ★cache 的热字段从 cache_hotcfg.h 取，不在这里另抄一份★——
    // 抄一份就会漂：接口说 live、实现却没热改（或反过来），正是本次要根治的病。
    for (const auto& f : cacheHotFieldNames()) a.push_back(f);
    return a;
}
static json restartCollectorFields() {
    json a = json::array({
        "mqtt.broker", "mqtt.port", "mqtt.client_id",
        "mqtt.username", "mqtt.password", "mqtt.keepalive",
        "logging.*",
        "devices[] 连接参数与点表", "dga_db.*", "runtime.*"
    });
    for (const auto& f : cacheColdFieldNames()) a.push_back(f);
    return a;
}
// ★解析了、存了，但没有任何代码使用的字段★——既不是 live 也不是"重启就好"。
// 混进 restart 会让人以为重启能解决，实际重启也没用。
static json deadFields() {
    json a = json::array();
    for (const auto& f : cacheDeadFieldNames()) a.push_back(f);
    return a;
}
static json restartWebFields() {
    return json::array({"web.*"});     // 端口/TLS/debug 归 edge_web 进程
}

// ── /api/config/full GET ─────────────────────────────────────────────────────
void WebServer::handleApiConfigFullGet(const httplib::Request&, httplib::Response& res) {
    auto rep = ctl_.call(ctrl::kConfigGet);
    if (!rep.ok) { replyCollectorDown(res, rep.error); return; }
    res.set_content(rep.data["full"].dump(), "application/json");
}

// ── /api/config/full POST ────────────────────────────────────────────────────
void WebServer::handleApiConfigFullPost(const httplib::Request& req, httplib::Response& res) {
    json full;
    try { full = json::parse(req.body); }
    catch (const std::exception& e) {
        res.status = 400;
        res.set_content(json{{"ok",false},{"error",e.what()}}.dump(), "application/json");
        return;
    }
    auto rep = ctl_.call(ctrl::kConfigSet, json{{"full", full}});
    if (!rep.ok) {
        // 采集器拒绝（配置非法）算 400，采集器不在算 503 —— 两种前端提示不一样
        bool down = rep.error.find("采集器未运行") != std::string::npos;
        res.status = down ? 503 : 400;
        res.set_content(json{{"ok",false},{"error",rep.error}}.dump(), "application/json");
        return;
    }
    json resp;
    resp["ok"] = true;
    // ★message 是前端**唯一**会显示的字段★（config.js 保存成功后只 alert(j.message)），
    // 所以只改下面几个数组、不改这句话，等于什么都没改。
    resp["message"] =
        "配置已保存。立即生效：MQTT主题/QoS/retain、报警阈值、轮询周期、"
        "缓存的回放与排空参数；★需重启采集器：MQTT连接参数、cache.max_rows/db_path、"
        "日志、设备连接参数与点表★；web 段需重启 Web 进程。"
        "注意 cache.retention_hours 目前未实现，改了不起作用（环形缓存的保留期由 max_rows 决定）。";
    resp["live"]              = liveFields();
    resp["restart_collector"] = restartCollectorFields();
    resp["restart_web"]       = restartWebFields();
    resp["unimplemented"]     = deadFields();
    // restart = 两者并集，保留旧键名以免其它调用方直接失配
    json all = resp["restart_collector"];
    for (auto& x : resp["restart_web"]) all.push_back(x);
    resp["restart"] = all;
    res.set_content(resp.dump(), "application/json");
}

// ── /api/control ─────────────────────────────────────────────────────────────
void WebServer::handleApiControl(const httplib::Request& req, httplib::Response& res) {
    json body;
    try { body = json::parse(req.body); }
    catch (const std::exception& e) {
        res.status = 400;
        res.set_content(json{{"ok",false},{"error",e.what()}}.dump(), "application/json");
        return;
    }
    const std::string action = body.value("action", std::string());
    if (action != "pause" && action != "resume" && action != "stop") {
        res.status = 400;
        res.set_content(R"({"ok":false,"error":"unknown action"})", "application/json");
        return;
    }
    auto rep = ctl_.call(ctrl::kControl, json{{"action", action}});
    if (!rep.ok) { replyCollectorDown(res, rep.error); return; }
    res.set_content(R"({"ok":true})", "application/json");
}

// ── /api/diagnosis ───────────────────────────────────────────────────────────
// 只读诊断结论，供 web/assets/dga.js 的 refreshVerdict() 显示。
// 结论由 Python 诊断流水线写入共用 SQLite 的 diagnosis / review_event 两张表，
// 本端点只 SELECT，绝不写。
//
// ★★ 合并规则（召回优先的核心，改动前务必读懂）★★
//   未关闭(OPEN)的复检单 **优先于** 最新一条 diagnosis。
//   原因：每日趋势复算判为 NORMAL 时，按设计**不会**去动 review_event —— 只有
//   人工 acknowledge() 能关单。若这里直接取最新 diagnosis，就会在复检单还挂着
//   的时候把界面刷成"正常"，等于在显示层把数据层刻意保住的复检状态冲掉，
//   制造出一个"看起来正常"的漏报。所以顺序必须是：
//        有 OPEN 复检单 -> REVIEW
//        否则取最新 diagnosis
//        都没有         -> decision = null（前端显示"暂无"）
//   ★任何情况下都不得在无结论时伪造 NORMAL★
//
// 注：本项目约定"SQL 集中在 pipeline/storage.py 便于日后换 ClickHouse"。
//     此处是该约定之外的**第二处** diagnosis/review_event 查询点，迁移时勿漏。
//     ★P3·D 后它跟着 Web 拆到了独立进程★——依旧**只 SELECT，绝不写**。多进程
//     共用 stack.db 的并发前提是"写入方按表分离"（C++ 写 cache_ring/readings、
//     Python 写 diagnosis/review_event/upload_cursor），Web 进程只读不写，不参与这个划分。
void WebServer::handleApiDiagnosis(const httplib::Request& req,
                                   httplib::Response& res) {
    auto q = [&](const char* k) {
        return req.has_param(k) ? req.get_param_value(k) : std::string();
    };
    const std::string company = q("company"), station = q("station"),
                      transformer = q("transformer");

    json out;
    out["company_id"]     = company;
    out["station_id"]     = station;
    out["transformer_id"] = transformer;
    out["decision"]       = nullptr;

    auto reply = [&](const std::string& note) {
        if (!note.empty()) out["note"] = note;
        res.set_content(out.dump(), "application/json");
    };

    if (company.empty() || station.empty() || transformer.empty()) {
        res.status = 400;
        out["note"] = "需要 company/station/transformer 三个参数";
        res.set_content(out.dump(), "application/json");
        return;
    }

    std::string dbPath;
    bool dbEnabled = false;
    {
        // 库路径取本进程从 stack.json 读的那份（与采集器同一个文件）。
        // 不走控制通道：路径不是热改项，且采集器不在时诊断库照样能查——
        // ★结论是 Python 流水线写的，采集器挂了不代表结论不可读★
        dbEnabled = cfg_.dga_db.enabled;
        dbPath    = cfg_.dga_db.db_path;
    }
    if (!dbEnabled || dbPath.empty()) { reply("未配置 dga_db"); return; }

    // 每请求开一个独立连接：sqlite3 句柄不可跨线程共享，且诊断查询频率极低。
    // ★不要用 SQLITE_OPEN_READONLY★ 库是 WAL 模式，只读打开仍需对 -wal/-shm
    // 有写权限，否则会失败或读到陈旧数据。所以这里"以读写方式打开"是 WAL 的要求，
    // ★不是写意图★——本进程只发 SELECT。（拆进程前是采集器的 DgaWriter 句柄，
    //   现在 Web 进程自己开；WAL 本就支持多进程并发读写。）
    sqlite3* db = nullptr;
    if (sqlite3_open_v2(dbPath.c_str(), &db, SQLITE_OPEN_READWRITE, nullptr)
        != SQLITE_OK) {
        if (db) sqlite3_close(db);
        reply("诊断库不可用（流水线尚未初始化）");
        return;
    }
    sqlite3_exec(db, "PRAGMA busy_timeout=5000;", nullptr, nullptr, nullptr);

    auto text = [](sqlite3_stmt* st, int i) -> json {
        const unsigned char* p = sqlite3_column_text(st, i);
        return p ? json(reinterpret_cast<const char*>(p)) : json(nullptr);
    };

    // ① 先看有没有未关闭的复检单（每个 item 取最近一条事件，状态仍为 OPEN）
    bool          hasOpen = false;
    sqlite3_int64 openDiagId = -1;      // 触发这张复检单的 diagnosis.id
    {
        static const char* kSql =
            "SELECT re.item_id, re.event_ts, re.note, re.diagnosis_id FROM review_event re "
            "JOIN (SELECT item_id, MAX(id) AS mid FROM review_event "
            "      GROUP BY item_id) last ON re.id = last.mid "
            "WHERE re.status='OPEN' AND re.company_id=? AND re.station_id=? "
            "  AND re.transformer_id=? ORDER BY re.event_ts DESC LIMIT 1;";
        sqlite3_stmt* st = nullptr;
        if (sqlite3_prepare_v2(db, kSql, -1, &st, nullptr) == SQLITE_OK) {
            sqlite3_bind_text(st, 1, company.c_str(),     -1, SQLITE_TRANSIENT);
            sqlite3_bind_text(st, 2, station.c_str(),     -1, SQLITE_TRANSIENT);
            sqlite3_bind_text(st, 3, transformer.c_str(), -1, SQLITE_TRANSIENT);
            if (sqlite3_step(st) == SQLITE_ROW) {
                hasOpen = true;
                out["decision"]  = "REVIEW";
                out["item_id"]   = text(st, 0);
                out["run_ts"]    = text(st, 1);
                out["open_note"] = text(st, 2);
                if (sqlite3_column_type(st, 3) != SQLITE_NULL)
                    openDiagId = sqlite3_column_int64(st, 3);
            }
            sqlite3_finalize(st);
        }
        // prepare 失败 = review_event 表还不存在（流水线没跑过）——不是错误，
        // 继续往下看 diagnosis。
    }

    // ② 取诊断明细（route / 嫌疑类型 / 依据）
    //    · 有 OPEN 复检单时：取**触发这张单的那条**诊断——运维要看的是"当初为什么
    //      被拉去复检"，不是之后那条把它盖过去的 NORMAL。若取最新条，界面会出现
    //      "复检 · （原因空白）"这种没法交代的显示。
    //    · 无复检单时：取最新一条。
    const bool byId = (hasOpen && openDiagId >= 0);
    {
        static const char* kSqlLatest =
            "SELECT run_ts, reading_ts, job_type, decision, route, gate_stage, "
            "       suspected_type, reason FROM diagnosis "
            "WHERE company_id=? AND station_id=? AND transformer_id=? "
            "ORDER BY run_ts DESC, id DESC LIMIT 1;";
        static const char* kSqlById =
            "SELECT run_ts, reading_ts, job_type, decision, route, gate_stage, "
            "       suspected_type, reason FROM diagnosis WHERE id=? LIMIT 1;";
        sqlite3_stmt* st = nullptr;
        if (sqlite3_prepare_v2(db, byId ? kSqlById : kSqlLatest, -1, &st, nullptr)
            == SQLITE_OK) {
            if (byId) {
                sqlite3_bind_int64(st, 1, openDiagId);
            } else {
                sqlite3_bind_text(st, 1, company.c_str(),     -1, SQLITE_TRANSIENT);
                sqlite3_bind_text(st, 2, station.c_str(),     -1, SQLITE_TRANSIENT);
                sqlite3_bind_text(st, 3, transformer.c_str(), -1, SQLITE_TRANSIENT);
            }
            if (sqlite3_step(st) == SQLITE_ROW) {
                out["reading_ts"]     = text(st, 1);
                out["job_type"]       = text(st, 2);
                out["route"]          = text(st, 4);
                out["gate_stage"]     = text(st, 5);
                out["suspected_type"] = text(st, 6);
                out["reason"]         = text(st, 7);
                if (!hasOpen) {                    // ★只在无 OPEN 单时才采信★
                    out["decision"] = text(st, 3);
                    out["run_ts"]   = text(st, 0);
                }
            }
            sqlite3_finalize(st);
        }
    }

    sqlite3_close(db);
    if (out["decision"].is_null()) reply("尚无诊断结论");
    else                           reply("");
}

// ── /api/sysinfo  服务器资源（CPU / 内存 / 数据库大小 / 数据分区剩余）─────────────
// 供统计页显示。全部只读 /proc 与文件系统，不改任何状态。CPU 用两次 /proc/stat
// 采样差值（间隔 100ms，自包含、无跨请求共享状态、线程安全）。
namespace {
// 读 /proc/stat 首行 cpu 累计：total=各态之和，idle=idle+iowait
bool readCpuSample(uint64_t& total, uint64_t& idle) {
    std::ifstream f("/proc/stat");
    std::string tag;
    if (!(f >> tag) || tag != "cpu") return false;
    uint64_t v[10] = {0};
    int n = 0;
    for (; n < 10 && (f >> v[n]); ++n) {}
    if (n < 5) return false;
    idle = v[3] + v[4];                 // idle + iowait
    total = 0; for (int i = 0; i < n; ++i) total += v[i];
    return true;
}
// 文件大小（含 sqlite -wal/-shm），取不到返回 -1
int64_t fileSizeWithWal(const std::string& path) {
    if (path.empty()) return -1;
    struct stat st{};
    if (stat(path.c_str(), &st) != 0) return -1;
    int64_t sz = st.st_size;
    for (const char* suf : {"-wal", "-shm"}) {
        struct stat s2{};
        if (stat((path + suf).c_str(), &s2) == 0) sz += s2.st_size;
    }
    return sz;
}
} // namespace

void WebServer::handleApiSysinfo(const httplib::Request&, httplib::Response& res) {
    json j;

    // CPU%：两次采样差值
    {
        uint64_t t0 = 0, i0 = 0, t1 = 0, i1 = 0;
        if (readCpuSample(t0, i0)) {
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
            if (readCpuSample(t1, i1) && t1 > t0) {
                double dt = double(t1 - t0), di = double(i1 - i0);
                j["cpu_percent"] = (dt > 0) ? (100.0 * (1.0 - di / dt)) : 0.0;
            }
        }
    }

    // 内存：/proc/meminfo（kB）
    {
        std::ifstream f("/proc/meminfo");
        std::string key; uint64_t val; std::string unit;
        uint64_t memTotal = 0, memAvail = 0;
        while (f >> key >> val >> unit) {
            if (key == "MemTotal:")     memTotal = val * 1024;
            else if (key == "MemAvailable:") { memAvail = val * 1024; break; }
        }
        if (memTotal) {
            j["mem_total"]     = memTotal;
            j["mem_available"] = memAvail;
        }
    }

    // 数据库大小 + 数据分区剩余空间
    std::string cachePath, dgaPath;
    {
        cachePath = cfg_.cache.db_path;
        dgaPath   = cfg_.dga_db.db_path;
    }
    {
        int64_t cs = fileSizeWithWal(cachePath);
        int64_t ds = fileSizeWithWal(dgaPath);
        j["cache_db"] = { {"path", cachePath}, {"size", cs} };
        j["dga_db"]   = { {"path", dgaPath},   {"size", ds} };

        // 数据分区：以缓存库所在目录为准（两库通常同分区）
        std::string probe = cachePath.empty() ? dgaPath : cachePath;
        auto slash = probe.find_last_of('/');
        std::string dir = (slash == std::string::npos) ? std::string(".") : probe.substr(0, slash);
        if (dir.empty()) dir = "/";
        struct statvfs vfs{};
        if (statvfs(dir.c_str(), &vfs) == 0) {
            uint64_t total = uint64_t(vfs.f_blocks) * vfs.f_frsize;
            uint64_t freeB = uint64_t(vfs.f_bavail) * vfs.f_frsize;
            j["disk"] = { {"path", dir}, {"total", total}, {"free", freeB} };
        }
    }

    res.set_content(j.dump(), "application/json");
}

} // namespace industrial
