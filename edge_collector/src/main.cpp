// src/main.cpp — 多设备混合协议主入口
#include "config.h"
#include "mqtt_publisher.h"
#include "modbus_collector.h"
#include "iec104_collector.h"
#include "iec61850_collector.h"
#include "opcua_collector.h"
#include "dlt645_collector.h"
#include "dlt698_collector.h"
// ★P3·D：Web 已拆成独立进程（edge_web_server）★
// 采集器进程不再包含任何 HTTP 服务器 —— Web 处理函数出问题不能再把采集带走。
// 取而代之的两条通道：出向 = 快照文件（state_snapshot），入向 = Unix 套接字（control_server）。
#include "shared_state.h"
#include "state_snapshot.h"
#include "control_server.h"
#include "dga_writer.h"

#include <spdlog/spdlog.h>
#include <spdlog/sinks/rotating_file_sink.h>
#include <spdlog/sinks/stdout_color_sinks.h>
#include <spdlog/sinks/base_sink.h>

#include <algorithm>
#include <atomic>
#include <cctype>
#include <chrono>
#include <csignal>
#include <iostream>
#include <mutex>
#include <set>
#include <stdexcept>
#include <thread>
#include <utility>
#include <vector>

// ── SharedState spdlog sink ───────────────────────────────────────────────────
template<typename Mutex>
class StateSink : public spdlog::sinks::base_sink<Mutex> {
public:
    explicit StateSink(industrial::SharedState& s) : s_(s) {}
protected:
    void sink_it_(const spdlog::details::log_msg& msg) override {
        std::string lv = "INFO";
        if (msg.level == spdlog::level::warn)    lv = "WARN";
        else if (msg.level >= spdlog::level::err) lv = "ERROR";
        s_.addLog(lv, std::string(msg.payload.begin(), msg.payload.end()));
    }
    void flush_() override {}
private:
    industrial::SharedState& s_;
};
using StateSinkMt = StateSink<std::mutex>;

static industrial::SharedState* g_state = nullptr;
static void onSignal(int) {
    spdlog::warn("收到停止信号");
    if (g_state) g_state->running = false;
}

static void initLogger(const industrial::LogConfig& lc,
                        industrial::SharedState& state) {
    using namespace spdlog;
    auto lvl = level::info;
    if      (lc.level=="debug") lvl=level::debug;
    else if (lc.level=="trace") lvl=level::trace;
    else if (lc.level=="warn")  lvl=level::warn;
    else if (lc.level=="error") lvl=level::err;

    auto con  = std::make_shared<sinks::stdout_color_sink_mt>();
    auto file = std::make_shared<sinks::rotating_file_sink_mt>(
                    lc.file, lc.max_bytes, lc.backup_count);
    auto web  = std::make_shared<StateSinkMt>(state);

    auto col_logger = std::make_shared<spdlog::logger>("col",
                          sinks_init_list{con, file, web});
    col_logger->set_level(lvl);
    col_logger->set_pattern("[%H:%M:%S.%e] [%^%l%$] %v");
    set_default_logger(col_logger);
}

// 连续多少轮"有点但全 BAD"判定为掉线，触发外层重连
static constexpr int MAX_DEAD_CYCLES = 3;

// 可中断睡眠：按 200ms 分片，running 置 false 时立即返回（SIGINT 不卡顿）
static void interruptibleSleep(industrial::SharedState& state, double seconds) {
    auto until = std::chrono::steady_clock::now()
               + std::chrono::milliseconds((int)(seconds * 1000));
    while (state.running && std::chrono::steady_clock::now() < until)
        std::this_thread::sleep_for(std::chrono::milliseconds(200));
}

// ── DGA 原始数据落库 ────────────────────────────────────────────────────────
// 采集器直写 readings 表，诊断流水线(Python)读它。只有配了完整三级身份
// (company_id/station_id/transformer_id) 的设备才落库；其余设备行为不变。
static industrial::DgaWriter* g_dga = nullptr;

// ── 装置级报警：本轮点位 → 双掩码（存储模型/位布局见 alert_codes.h）────────────
// 点名按缓存列的规范名精确匹配（外加几个无歧义的气体化学名别名）。★不含 temp/
// moisture 这类通用别名★：本函数对所有设备都跑，通用别名会在非变压器设备上误匹配。
// 非变压器设备无这些点 → 输入全缺 → evaluateAlerts 返回 0/0，天然 no-op。
// present=本轮采到；good=GOOD 且可解析（present 但非 good 的特征气体 → 触发「质量掉」位）。
static industrial::AlertInputs buildAlertInputs(const industrial::DataPoints& pts) {
    industrial::AlertInputs in;
    auto set = [](industrial::AlertSignal& s, const industrial::DataPoint& p) {
        auto v = p.toDouble();
        s.present = true;
        s.good    = (p.quality == industrial::Quality::GOOD) && v.has_value();
        s.value   = v.value_or(0.0);
    };
    for (const auto& p : pts) {
        std::string n(p.name.size(), '\0');
        std::transform(p.name.begin(), p.name.end(), n.begin(),
                       [](unsigned char c) { return (char)std::tolower(c); });
        if      (n == "h2"   || n == "hydrogen")  set(in.h2,   p);
        else if (n == "ch4"  || n == "methane")   set(in.ch4,  p);
        else if (n == "c2h6" || n == "ethane")    set(in.c2h6, p);
        else if (n == "c2h4" || n == "ethylene")  set(in.c2h4, p);
        else if (n == "c2h2" || n == "acetylene") set(in.c2h2, p);
        else if (n == "co"   || n == "carbon_monoxide") set(in.co,  p);
        else if (n == "co2"  || n == "carbon_dioxide")  set(in.co2, p);
        else if (n == "micro_water")   set(in.micro_water,   p);
        else if (n == "gas_content")   set(in.gas_content,   p);
        else if (n == "oil_temp")      set(in.oil_temp,      p);
        else if (n == "oil_level")     set(in.oil_level,     p);
        else if (n == "core_current")  set(in.core_current,  p);
        else if (n == "clamp_current") set(in.clamp_current, p);
    }
    return in;
}
static std::pair<int64_t, int64_t> evalAlertMasks(const industrial::DataPoints& pts,
                                                  const industrial::AlertLimits& lim) {
    auto r = industrial::evaluateAlerts(buildAlertInputs(pts), lim);
    return { (int64_t)r.warn, (int64_t)r.alarm };
}

static void writeDgaIfConfigured(const std::string& eid,
                                 const industrial::DataPoints& pts,
                                 industrial::SharedState& state)
{
    if (!g_dga || !g_dga->isOpen()) return;
    industrial::TransformerId id;
    {
        std::lock_guard<std::mutex> lk(state.config_mutex);
        for (auto& e : state.config.devices)
            if (e.id == eid) {
                id.company_id     = e.company_id;
                id.station_id     = e.station_id;
                id.transformer_id = e.transformer_id;
                break;
            }
    }
    if (!id.valid()) return;          // 非变压器设备，不落 readings
    std::string why;
    // Dropped=召回安全丢弃(气体不全，需可见排查)；Throttled=事件感知节流跳过(正常，静默，
    // 否则每 5s 刷屏)；Written=已落库。见 dga_writer.h / dga_throttle.h。
    if (g_dga->writeReading(id, pts, &why) == industrial::DgaWrite::Dropped)
        spdlog::warn("[{}] DGA 未落库: {}", eid, why);
}

// ── 单设备采集主循环（Modbus/IEC104/IEC61850/OPC UA）────────────────────────
// 返回 = 该次连接结束（正常停止或掉线），由外层 runDeviceForever 决定是否重连。
template<typename Collector>
static void runSingleLoop(const std::string& eid,
                           Collector& col,
                           industrial::MqttPublisher& mqtt,
                           industrial::SharedState& state)
{
    state.setStatus(eid, "运行中");
    spdlog::info("[{}] 采集循环启动", eid);

    int dead = 0;
    while (state.running) {
        if (state.paused) {
            std::this_thread::sleep_for(std::chrono::milliseconds(200));
            continue;
        }
        auto t0 = std::chrono::steady_clock::now();

        double interval;
        std::string prefix; int qos; bool retain;
        industrial::AlertLimits alertLim;
        {
            std::lock_guard<std::mutex> lk(state.config_mutex);
            interval = 1.0;
            // ★用本台的生效阈值，不是全局那一份★（2026-08-14）
            // e.alerts = 全局 alert_limits ∘ devices[].alert_limits（本台覆盖），
            // 在 loadConfig 末尾算好。按铭牌电压分档展开的结果就落在覆盖里 ——
            // 这里若取 state.config.alerts，展开结果**一个数都不会生效**，
            // 而配置里明明写着，四份对账也全绿：典型的"配了没用上"。
            // 没有覆盖的设备 e.alerts 逐字等于全局，所以这行改动对现网是恒等的。
            alertLim = state.config.alerts;   // 兜底：设备不在配置里（不该发生）
            for (auto& e : state.config.devices)
                if (e.id == eid) { interval = e.pollInterval(); alertLim = e.alerts; break; }
            prefix = state.config.mqtt.topic_prefix;
            qos    = state.config.mqtt.qos;
            retain = state.config.mqtt.retain;
        }

        int good = 0, total = 0;
        try {
            auto pts  = col.readAll();
            total = (int)pts.size();
            for (auto& p : pts)
                if (p.quality == industrial::Quality::GOOD) ++good;
            state.updatePoints(eid, pts);
            state.incPoll(eid, good, total);
            const auto alertMasks = evalAlertMasks(pts, alertLim);
            mqtt.publishPoints(pts, prefix + "/" + eid, qos, retain,
                               alertMasks.first, alertMasks.second);
            state.incPublished(eid);
            writeDgaIfConfigured(eid, pts, state);
        } catch (const std::exception& e) {
            spdlog::error("[{}] 采集异常: {}", eid, e.what());
            std::lock_guard<std::mutex> lk(state.stats_mutex);
            ++state.device_stats[eid].errors;
        }

        // 掉线检测：连续 N 轮"有点但全 BAD" → 返回触发重连
        if (total > 0 && good == 0) {
            if (++dead >= MAX_DEAD_CYCLES) {
                spdlog::warn("[{}] 连续 {} 轮无有效数据，触发重连", eid, dead);
                return;
            }
        } else {
            dead = 0;
        }

        auto elapsed  = std::chrono::steady_clock::now() - t0;
        auto sleep_ms = std::chrono::milliseconds((int)(interval*1000)) - elapsed;
        if (sleep_ms > std::chrono::milliseconds(0))
            std::this_thread::sleep_for(sleep_ms);
    }
}

// ── DLT645 总线循环（多表共享同一 transport）────────────────────────────────
static void runBusDlt645(const industrial::DeviceEntry& entry,
                          industrial::MqttPublisher& mqtt,
                          industrial::SharedState& state)
{
    auto& bus = entry.dlt645;
    if (bus.meters.empty()) {
        spdlog::warn("[{}] DLT645 buses 无表配置，跳过", entry.id);
        return;
    }

    std::shared_ptr<industrial::ITransport> transport;
    if (bus.connection_type == "tcp")
        transport = std::make_shared<industrial::TcpTransport>(bus.host, bus.tcp_port);
    else
        transport = std::make_shared<industrial::SerialTransport>(bus.serial_port, bus.baud_rate);

    transport->open();   // 失败抛异常，由外层 runDeviceForever 重连

    // 每块表一个 collector，共享同一 transport
    std::vector<industrial::Dlt645Collector> collectors;
    for (auto& m : bus.meters) {
        collectors.emplace_back(transport, m, bus.timeout_ms);
        std::string eid = entry.id + "/" + m.id;
        std::lock_guard<std::mutex> lk(state.stats_mutex);
        state.device_stats[eid].protocol = "DLT645";
        state.device_stats[eid].status   = "运行中";
    }
    spdlog::info("[{}] DLT645 总线就绪，共 {} 块表", entry.id, collectors.size());

    int dead = 0;
    while (state.running) {
        if (state.paused) {
            std::this_thread::sleep_for(std::chrono::milliseconds(200));
            continue;
        }
        auto t0 = std::chrono::steady_clock::now();

        double interval;
        std::string prefix; int qos; bool retain;
        industrial::AlertLimits alertLim;
        {
            std::lock_guard<std::mutex> lk(state.config_mutex);
            interval = entry.dlt645.poll_interval;
            // ★用本台的生效阈值，不是全局那一份★（2026-08-14）
            // e.alerts = 全局 alert_limits ∘ devices[].alert_limits（本台覆盖），
            // 在 loadConfig 末尾算好。按铭牌电压分档展开的结果就落在覆盖里 ——
            // 这里若取 state.config.alerts，展开结果**一个数都不会生效**，
            // 而配置里明明写着，四份对账也全绿：典型的"配了没用上"。
            // 没有覆盖的设备 e.alerts 逐字等于全局，所以这行改动对现网是恒等的。
            alertLim = state.config.alerts;   // 兜底：设备不在配置里（不该发生）
            for (auto& e : state.config.devices)
                if (e.id == entry.id) { interval = e.dlt645.poll_interval; alertLim = e.alerts; break; }
            prefix = state.config.mqtt.topic_prefix;
            qos    = state.config.mqtt.qos;
            retain = state.config.mqtt.retain;
        }

        int round_good = 0, round_total = 0;
        for (auto& col : collectors) {
            const std::string eid = entry.id + "/" + col.meterId();
            try {
                auto pts  = col.readAll();
                int  good = 0;
                for (auto& p : pts)
                    if (p.quality == industrial::Quality::GOOD) ++good;
                round_good += good; round_total += (int)pts.size();
                state.updatePoints(eid, pts);
                state.incPoll(eid, good, (int)pts.size());
                const auto alertMasks = evalAlertMasks(pts, alertLim);
                mqtt.publishPoints(pts, prefix + "/" + eid, qos, retain,
                                   alertMasks.first, alertMasks.second);
                state.incPublished(eid);
            } catch (const std::exception& e) {
                spdlog::error("[{}] 采集异常: {}", eid, e.what());
                std::lock_guard<std::mutex> lk(state.stats_mutex);
                ++state.device_stats[eid].errors;
            }
        }

        // 掉线检测：连续 N 轮全 BAD → 返回触发重连
        if (round_total > 0 && round_good == 0) {
            if (++dead >= MAX_DEAD_CYCLES) {
                spdlog::warn("[{}] DLT645 连续 {} 轮无有效数据，触发重连", entry.id, dead);
                return;
            }
        } else {
            dead = 0;
        }

        auto elapsed  = std::chrono::steady_clock::now() - t0;
        auto sleep_ms = std::chrono::milliseconds((int)(interval*1000)) - elapsed;
        if (sleep_ms > std::chrono::milliseconds(0))
            std::this_thread::sleep_for(sleep_ms);
    }
    transport->close();
}

// ── DLT698 总线循环 ──────────────────────────────────────────────────────────
static void runBusDlt698(const industrial::DeviceEntry& entry,
                          industrial::MqttPublisher& mqtt,
                          industrial::SharedState& state)
{
    auto& bus = entry.dlt698;
    if (bus.meters.empty()) { spdlog::warn("[{}] DLT698 无表配置", entry.id); return; }

    std::shared_ptr<industrial::ITransport> transport;
    if (bus.connection_type == "tcp")
        transport = std::make_shared<industrial::TcpTransport>(bus.host, bus.tcp_port);
    else
        transport = std::make_shared<industrial::SerialTransport>(bus.serial_port, bus.baud_rate);

    transport->open();   // 失败抛异常，由外层 runDeviceForever 重连

    std::vector<industrial::Dlt698Collector> collectors;
    for (auto& m : bus.meters) {
        collectors.emplace_back(transport, m, bus.timeout_ms);
        std::string eid = entry.id + "/" + m.id;
        std::lock_guard<std::mutex> lk(state.stats_mutex);
        state.device_stats[eid].protocol = "DLT698";
        state.device_stats[eid].status   = "运行中";
    }
    spdlog::info("[{}] DLT698 总线就绪，共 {} 块表", entry.id, collectors.size());

    int dead = 0;
    while (state.running) {
        if (state.paused) {
            std::this_thread::sleep_for(std::chrono::milliseconds(200));
            continue;
        }
        auto t0 = std::chrono::steady_clock::now();

        double interval;
        std::string prefix; int qos; bool retain;
        industrial::AlertLimits alertLim;
        {
            std::lock_guard<std::mutex> lk(state.config_mutex);
            interval = entry.dlt698.poll_interval;
            // ★用本台的生效阈值，不是全局那一份★（2026-08-14）
            // e.alerts = 全局 alert_limits ∘ devices[].alert_limits（本台覆盖），
            // 在 loadConfig 末尾算好。按铭牌电压分档展开的结果就落在覆盖里 ——
            // 这里若取 state.config.alerts，展开结果**一个数都不会生效**，
            // 而配置里明明写着，四份对账也全绿：典型的"配了没用上"。
            // 没有覆盖的设备 e.alerts 逐字等于全局，所以这行改动对现网是恒等的。
            alertLim = state.config.alerts;   // 兜底：设备不在配置里（不该发生）
            for (auto& e : state.config.devices)
                if (e.id == entry.id) { interval = e.dlt698.poll_interval; alertLim = e.alerts; break; }
            prefix = state.config.mqtt.topic_prefix;
            qos    = state.config.mqtt.qos;
            retain = state.config.mqtt.retain;
        }

        int round_good = 0, round_total = 0;
        for (auto& col : collectors) {
            const std::string eid = entry.id + "/" + col.meterId();
            try {
                auto pts  = col.readAll();
                int  good = 0;
                for (auto& p : pts)
                    if (p.quality == industrial::Quality::GOOD) ++good;
                round_good += good; round_total += (int)pts.size();
                state.updatePoints(eid, pts);
                state.incPoll(eid, good, (int)pts.size());
                const auto alertMasks = evalAlertMasks(pts, alertLim);
                mqtt.publishPoints(pts, prefix + "/" + eid, qos, retain,
                                   alertMasks.first, alertMasks.second);
                state.incPublished(eid);
            } catch (const std::exception& e) {
                spdlog::error("[{}] 采集异常: {}", eid, e.what());
                std::lock_guard<std::mutex> lk(state.stats_mutex);
                ++state.device_stats[eid].errors;
            }
        }

        if (round_total > 0 && round_good == 0) {
            if (++dead >= MAX_DEAD_CYCLES) {
                spdlog::warn("[{}] DLT698 连续 {} 轮无有效数据，触发重连", entry.id, dead);
                return;
            }
        } else {
            dead = 0;
        }

        auto elapsed  = std::chrono::steady_clock::now() - t0;
        auto sleep_ms = std::chrono::milliseconds((int)(interval*1000)) - elapsed;
        if (sleep_ms > std::chrono::milliseconds(0))
            std::this_thread::sleep_for(sleep_ms);
    }
    transport->close();
}

// ── 单设备入口（Modbus/IEC104/IEC61850/OPC UA）──────────────────────────────
static void runDevice(const industrial::DeviceEntry& entry,
                       industrial::MqttPublisher& mqtt,
                       industrial::SharedState& state)
{
    switch (entry.protocol) {
        case industrial::Protocol::MODBUS: {
            industrial::ModbusCollector col(entry.modbus);
            col.connect();
            runSingleLoop(entry.id, col, mqtt, state);
            col.disconnect();
            break;
        }
        case industrial::Protocol::IEC104: {
            industrial::IEC104Collector col(entry.iec104);
            col.connect();
            runSingleLoop(entry.id, col, mqtt, state);
            col.disconnect();
            break;
        }
        case industrial::Protocol::IEC61850: {
            industrial::IEC61850Collector col(entry.iec61850);
            col.connect();
            runSingleLoop(entry.id, col, mqtt, state);
            col.disconnect();
            break;
        }
        case industrial::Protocol::OPCUA: {
            industrial::OpcUaCollector col(entry.opcua);
            col.connect();
            runSingleLoop(entry.id, col, mqtt, state);
            col.disconnect();
            break;
        }
        case industrial::Protocol::DLT645:
            runBusDlt645(entry, mqtt, state);
            break;
        case industrial::Protocol::DLT698:
            runBusDlt698(entry, mqtt, state);
            break;
    }
}

// ── 单设备无限重连包装：连接失败/掉线后按配置间隔重试，直到 running=false ──────
// 所有协议统一经此入口，重连逻辑只此一处。
static void runDeviceForever(const industrial::DeviceEntry& entry,
                              industrial::MqttPublisher& mqtt,
                              industrial::SharedState& state)
{
    const int interval = entry.reconnect_interval_sec > 0
                       ? entry.reconnect_interval_sec : 5;
    while (state.running) {
        try {
            runDevice(entry, mqtt, state);   // 正常返回 = 停止或掉线
        } catch (const std::exception& e) {
            spdlog::error("[{}] 连接/采集失败: {}", entry.id, e.what());
        }
        if (!state.running) break;

        state.setStatus(entry.id, "重连中");
        spdlog::warn("[{}] {} 秒后重连…", entry.id, interval);
        interruptibleSleep(state, interval);
    }
}

// ── main ─────────────────────────────────────────────────────────────────────
int main(int argc, char* argv[]) {
    std::string cfgPath = "config/config.json";
    int  webPort   = -1;
    bool debugWeb  = false;

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if      (a == "--web-port" && i+1 < argc) webPort = std::stoi(argv[++i]);
        else if (a == "--debug") debugWeb = true;
        else if (a == "--help") {
            std::cout
                << "用法: industrial_collector [config.json] [--web-port PORT] [--debug]\n"
                << "  config.json 中 devices[] 支持混合协议\n"
                << "  --debug  前端从磁盘 web/ 实时伺服（改完刷新即可，免重编）\n";
            return 0;
        } else { cfgPath = a; }
    }

    industrial::AppConfig cfg;
    try { cfg = industrial::loadConfig(cfgPath); }
    catch (const std::exception& e) {
        std::cerr << "[FATAL] " << e.what() << "\n"; return 1;
    }
    if (webPort > 0) cfg.web.port = webPort;
    if (debugWeb)    cfg.web.debug = true;   // 命令行 --debug 覆盖配置

    industrial::SharedState state;
    state.config      = cfg;
    state.config_path = cfgPath;

    // 初始化各设备 DeviceStats
    {
        time_t t = time(nullptr); char buf[24]; std::tm tmbuf{};
        gmtime_r(&t, &tmbuf);          // 同 types.h::nowIso()，静态 tm 不可重入
        strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &tmbuf);
        std::lock_guard<std::mutex> lk(state.stats_mutex);
        for (auto& e : cfg.devices) {
            if (!e.enabled) continue;
            // DLT 总线：每块表有独立 stats；其他：entry 本身
            if (e.protocol == industrial::Protocol::DLT645) {
                for (auto& m : e.dlt645.meters) {
                    std::string eid = e.id + "/" + m.id;
                    state.device_stats[eid].protocol   = "DLT645";
                    state.device_stats[eid].start_time = buf;
                }
            } else if (e.protocol == industrial::Protocol::DLT698) {
                for (auto& m : e.dlt698.meters) {
                    std::string eid = e.id + "/" + m.id;
                    state.device_stats[eid].protocol   = "DLT698";
                    state.device_stats[eid].start_time = buf;
                }
            } else {
                state.device_stats[e.id].protocol   = industrial::protocolStr(e.protocol);
                state.device_stats[e.id].start_time = buf;
            }
        }
    }

    g_state = &state;
    initLogger(cfg.logging, state);
    std::signal(SIGINT,  onSignal);
    std::signal(SIGTERM, onSignal);

    // 统计启用的设备/表数量
    int n_entries = 0, n_meters = 0;
    for (auto& e : cfg.devices) {
        if (!e.enabled) continue;
        ++n_entries;
        if (e.protocol == industrial::Protocol::DLT645)
            n_meters += (int)e.dlt645.meters.size();
        else if (e.protocol == industrial::Protocol::DLT698)
            n_meters += (int)e.dlt698.meters.size();
    }

    spdlog::info("╔════════════════════════════════════════════════════╗");
    spdlog::info("║   工业数据采集程序 v1.4.0  (多设备混合协议)          ║");
    spdlog::info("║   Modbus / IEC104 / IEC61850 / OPC UA              ║");
    spdlog::info("║   DLT645 / DLT698  (串口总线 & TCP 网关)            ║");
    spdlog::info("╚════════════════════════════════════════════════════╝");
    spdlog::info("设备条目: {}  其中 DLT 电表: {}  配置: {}",
        n_entries, n_meters, cfgPath);

    // ── 与 Web 进程的两条通道 ────────────────────────────────────────────────
    // ★采集器不再 listen 任何 HTTP 端口★（端口由 edge_web_server 接管，
    //   两边同时绑会有一个失败，所以这里必须是"整个删掉"而不是"条件关闭"）。
    // 这两条通道起不来只影响界面，绝不能影响采集 —— 所以失败只告警、不退出。
    industrial::SnapshotWriter snapshot(state, cfg.runtime);
    if (!snapshot.start())
        spdlog::error("快照通道启动失败 —— Web 界面将显示'采集器未运行'，采集本身不受影响");
    // ★控制通道推迟到 mqtt/cache 构造之后再声明并启动★：它的配置回调要把 cache 段
    // 推给 MqttPublisher，声明顺序决定析构顺序 —— control 必须先于 mqtt 析构，
    // 否则控制线程可能回调进一个已销毁的发布器。见下方。

    // 本地缓存（声明在 mqtt 之前 → 析构在 mqtt 之后：回放线程先停再毁缓存）
    std::unique_ptr<industrial::DataCache> cache;
    if (cfg.cache.enabled) {
        // 配置阶段的测点名（各设备各协议点表的并集）——交给缓存决定哪些点建独立列。
        std::vector<std::string> configuredPoints;
        {
            std::set<std::string> seen;
            auto add = [&](const std::string& n){ if (!n.empty() && seen.insert(n).second) configuredPoints.push_back(n); };
            for (const auto& d : cfg.devices) {
                if (!d.enabled) continue;
                for (const auto& p : d.modbus.points)   add(p.name);
                for (const auto& p : d.iec104.points)   add(p.name);
                for (const auto& p : d.iec61850.points) add(p.name);
                for (const auto& p : d.opcua.points)    add(p.name);
                for (const auto& m : d.dlt645.meters) for (const auto& p : m.points) add(p.name);
                for (const auto& m : d.dlt698.meters) for (const auto& p : m.points) add(p.name);
            }
        }
        cache = std::make_unique<industrial::DataCache>(
            cfg.cache.db_path, cfg.cache.retention_hours, cfg.cache.max_rows,
            configuredPoints, cfg.cache.schema_locked);
    }

    // DGA 原始数据落库（与诊断流水线共用同一个 SQLite）
    industrial::DgaWriter dga;
    if (cfg.dga_db.enabled) {
        if (dga.open(cfg.dga_db.db_path)) {
            g_dga = &dga;
        } else {
            spdlog::error("DGA 数据库打开失败，本次不落 readings: {}", cfg.dga_db.db_path);
        }
    }

    // MQTT
    industrial::MqttPublisher mqtt(cfg.mqtt);
    mqtt.attachCache(cache.get(), cfg.cache);
    // ★非阻塞首连★ 连不上不再退出进程：北向 broker/云端是可选通道，变电站本地
    // 的采集、readings 落库、Web 监控必须能独立运行（边缘优先）。离线期间数据
    // 照写本地缓存，broker 恢复后由后台重试线程连上，可用续传指令补发历史。
    mqtt.connectAsync();

    // ── 控制通道（声明在 mqtt/cache 之后 → 先于它们析构，回调不会打到已销毁对象）──
    industrial::ControlServer control(state, cfg.runtime);
    // ★cache 段热更新★：配置保存后把新值推给持有自己副本的 MqttPublisher。
    // 判据集中在 cache_hotcfg.h：可热改的当场生效，不可热改/未实现的**出声告警**。
    control.setOnConfigApplied([&mqtt](const industrial::AppConfig& c) {
        mqtt.updateCacheConfig(c.cache);
    });
    if (!control.start())
        spdlog::error("控制通道启动失败 —— Web 的配置保存/启停将不可用，采集本身不受影响");

    // 每个启用的 DeviceEntry 启动一个线程
    std::vector<std::thread> threads;
    for (const auto& entry : cfg.devices) {
        if (!entry.enabled) {
            spdlog::info("[{}] 已禁用，跳过", entry.id);
            continue;
        }
        // 捕获 entry 的副本（entry 是 const& 指向 cfg.devices，生命周期与 cfg 一致）
        threads.emplace_back([&entry, &mqtt, &state]() {
            spdlog::info("[{}] 线程启动 protocol={}", entry.id,
                         industrial::protocolStr(entry.protocol));
            runDeviceForever(entry, mqtt, state);   // 内含无限重连
            spdlog::info("[{}] 线程退出", entry.id);
        });
    }

    for (auto& t : threads)
        if (t.joinable()) t.join();

    mqtt.disconnect();
    control.stop();
    snapshot.stop();   // 顺带删掉快照文件 → Web 立刻如实显示"采集器未运行"
    spdlog::info("所有设备线程已退出，程序正常结束");
    return 0;
}
