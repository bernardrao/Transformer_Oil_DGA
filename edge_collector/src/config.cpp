// src/config.cpp — 多设备混合协议配置解析
#include "config.h"
#include <fstream>
#include <set>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>

using json = nlohmann::json;
namespace industrial {

#define JG(j,k,d) ((j).contains(k) ? (j).at(k).get<decltype(d)>() : (d))

// ── 辅助 ─────────────────────────────────────────────────────────────────────
static ModbusDataType parseDataType(const std::string& s) {
    if (s=="bool")                return ModbusDataType::BOOL;
    if (s=="int16")               return ModbusDataType::INT16;
    if (s=="uint16")              return ModbusDataType::UINT16;
    if (s=="int32")               return ModbusDataType::INT32;
    if (s=="uint32")              return ModbusDataType::UINT32;
    if (s=="float"||s=="float32") return ModbusDataType::FLOAT32;
    throw std::runtime_error("未知 data_type: " + s);
}
static std::string dataTypeStr(ModbusDataType t) {
    switch(t){
        case ModbusDataType::BOOL:    return "bool";
        case ModbusDataType::INT16:   return "int16";
        case ModbusDataType::UINT16:  return "uint16";
        case ModbusDataType::INT32:   return "int32";
        case ModbusDataType::UINT32:  return "uint32";
        case ModbusDataType::FLOAT32: return "float";
    }
    return "uint16";
}

static Protocol parseProtocol(const std::string& s) {
    if (s=="iec104")   return Protocol::IEC104;
    if (s=="iec61850") return Protocol::IEC61850;
    if (s=="opcua")    return Protocol::OPCUA;
    if (s=="dlt645")   return Protocol::DLT645;
    if (s=="dlt698")   return Protocol::DLT698;
    return Protocol::MODBUS;
}
static const char* protoStr(Protocol p) {
    switch(p){
        case Protocol::MODBUS:   return "modbus";
        case Protocol::IEC104:   return "iec104";
        case Protocol::IEC61850: return "iec61850";
        case Protocol::OPCUA:    return "opcua";
        case Protocol::DLT645:   return "dlt645";
        case Protocol::DLT698:   return "dlt698";
    }
    return "modbus";
}

// ── 各协议点表解析 ────────────────────────────────────────────────────────────
static ModbusConfig parseModbus(const json& m) {
    ModbusConfig c;
    c.host          = JG(m,"host",         c.host);
    c.port          = JG(m,"port",         c.port);
    c.unit_id       = JG(m,"unit_id",      c.unit_id);
    c.timeout_sec   = JG(m,"timeout",      c.timeout_sec);
    c.poll_interval = JG(m,"poll_interval",c.poll_interval);
    if (m.contains("points"))
        for (auto& p : m["points"]) {
            ModbusPoint mp;
            mp.name        = p.at("name").get<std::string>();
            mp.address     = p.at("address").get<int>();
            mp.func_code   = JG(p,"func_code", 3);
            mp.data_type   = parseDataType(JG(p,"data_type",std::string("uint16")));
            mp.scale       = JG(p,"scale",  1.0f);
            mp.offset      = JG(p,"offset", 0.0f);
            mp.unit        = JG(p,"unit",        std::string(""));
            mp.description = JG(p,"description", std::string(""));
            c.points.push_back(std::move(mp));
        }
    return c;
}

static IEC104Config parseIEC104(const json& m) {
    IEC104Config c;
    c.host           = JG(m,"host",           c.host);
    c.port           = JG(m,"port",           c.port);
    c.common_address = JG(m,"common_address", c.common_address);
    c.poll_interval  = JG(m,"poll_interval",  c.poll_interval);
    c.timeout_sec    = JG(m,"timeout",        c.timeout_sec);
    if (m.contains("points"))
        for (auto& p : m["points"]) {
            IEC104Point ip;
            ip.name        = p.at("name").get<std::string>();
            ip.ioa         = p.at("ioa").get<int>();
            ip.type_id     = p.at("type_id").get<int>();
            ip.scale       = JG(p,"scale",  1.0f);
            ip.offset      = JG(p,"offset", 0.0f);
            ip.unit        = JG(p,"unit",        std::string(""));
            ip.description = JG(p,"description", std::string(""));
            c.points.push_back(std::move(ip));
        }
    return c;
}

static IEC61850Config parseIEC61850(const json& m) {
    IEC61850Config c;
    c.host          = JG(m,"host",          c.host);
    c.port          = JG(m,"port",          c.port);
    c.poll_interval = JG(m,"poll_interval", c.poll_interval);
    c.timeout_ms    = JG(m,"timeout_ms",    c.timeout_ms);
    c.auth_password = JG(m,"auth_password", c.auth_password);
    c.use_reports   = JG(m,"use_reports",   c.use_reports);
    if (m.contains("points"))
        for (auto& p : m["points"]) {
            IEC61850Point ip;
            ip.name        = p.at("name").get<std::string>();
            ip.object_ref  = p.at("object_ref").get<std::string>();
            ip.fc          = JG(p,"fc", std::string("MX"));
            ip.scale       = JG(p,"scale",  1.0f);
            ip.offset      = JG(p,"offset", 0.0f);
            ip.unit        = JG(p,"unit",        std::string(""));
            ip.description = JG(p,"description", std::string(""));
            c.points.push_back(std::move(ip));
        }
    return c;
}

static OpcUaConfig parseOpcUa(const json& m) {
    OpcUaConfig c;
    c.endpoint_url   = JG(m,"endpoint_url",   c.endpoint_url);
    c.poll_interval  = JG(m,"poll_interval",  c.poll_interval);
    c.timeout_ms     = JG(m,"timeout_ms",     c.timeout_ms);
    c.security_policy= JG(m,"security_policy",c.security_policy);
    c.username       = JG(m,"username",       c.username);
    c.password       = JG(m,"password",       c.password);
    if (m.contains("points"))
        for (auto& p : m["points"]) {
            OpcUaPoint op;
            op.name        = p.at("name").get<std::string>();
            op.node_id     = p.at("node_id").get<std::string>();
            op.scale       = JG(p,"scale",  1.0f);
            op.offset      = JG(p,"offset", 0.0f);
            op.unit        = JG(p,"unit",        std::string(""));
            op.description = JG(p,"description", std::string(""));
            c.points.push_back(std::move(op));
        }
    return c;
}

static BusDlt645Config parseDlt645(const json& m) {
    BusDlt645Config c;
    c.connection_type = JG(m,"connection_type", c.connection_type);
    c.serial_port     = JG(m,"serial_port",     c.serial_port);
    c.baud_rate       = JG(m,"baud_rate",        c.baud_rate);
    c.host            = JG(m,"host",             c.host);
    c.tcp_port        = JG(m,"tcp_port",         c.tcp_port);
    c.poll_interval   = JG(m,"poll_interval",    c.poll_interval);
    c.timeout_ms      = JG(m,"timeout_ms",       c.timeout_ms);
    if (m.contains("meters"))
        for (auto& mt : m["meters"]) {
            MeterConfig645 mc;
            mc.id             = mt.at("id").get<std::string>();
            mc.meter_address  = JG(mt,"meter_address", std::string("000000000001"));
            if (mt.contains("points"))
                for (auto& p : mt["points"]) {
                    Dlt645Point dp;
                    dp.name        = p.at("name").get<std::string>();
                    dp.data_id     = p.at("data_id").get<std::string>();
                    dp.scale       = JG(p,"scale",  1.0f);
                    dp.offset      = JG(p,"offset", 0.0f);
                    dp.unit        = JG(p,"unit",        std::string(""));
                    dp.description = JG(p,"description", std::string(""));
                    mc.points.push_back(std::move(dp));
                }
            c.meters.push_back(std::move(mc));
        }
    return c;
}

static BusDlt698Config parseDlt698(const json& m) {
    BusDlt698Config c;
    c.connection_type = JG(m,"connection_type", c.connection_type);
    c.serial_port     = JG(m,"serial_port",     c.serial_port);
    c.baud_rate       = JG(m,"baud_rate",        c.baud_rate);
    c.host            = JG(m,"host",             c.host);
    c.tcp_port        = JG(m,"tcp_port",         c.tcp_port);
    c.poll_interval   = JG(m,"poll_interval",    c.poll_interval);
    c.timeout_ms      = JG(m,"timeout_ms",       c.timeout_ms);
    if (m.contains("meters"))
        for (auto& mt : m["meters"]) {
            MeterConfig698 mc;
            mc.id             = mt.at("id").get<std::string>();
            mc.meter_address  = JG(mt,"meter_address", std::string("000000000001"));
            if (mt.contains("points"))
                for (auto& p : mt["points"]) {
                    Dlt698Point dp;
                    dp.name        = p.at("name").get<std::string>();
                    dp.oad         = p.at("oad").get<std::string>();
                    dp.scale       = JG(p,"scale",  1.0f);
                    dp.offset      = JG(p,"offset", 0.0f);
                    dp.unit        = JG(p,"unit",        std::string(""));
                    dp.description = JG(p,"description", std::string(""));
                    mc.points.push_back(std::move(dp));
                }
            c.meters.push_back(std::move(mc));
        }
    return c;
}

// ── 装置级报警阈值覆盖 ────────────────────────────────────────────────────────
// stack.json 可选 "alert_limits"，逐条覆盖 AlertLimits 的默认（=前端那套）。
// 每条形如 {"warn":100,"alarm":200,"op":">="}；缺省保留内置默认（含 op）。
// 现场标定用：改阈值不必重编。★不动 dga_params.json（诊断召回带，另一回事）★
static AlertOp parseAlertOp(const std::string& s, AlertOp dflt) {
    if (s == ">=") return AlertOp::GE;
    if (s == ">")  return AlertOp::GT;
    if (s == "<=") return AlertOp::LE;
    return dflt;   // 未识别 → 保留该规则内置方向（不静默改成错方向）
}
// parseAlertOp 的逆运算 `alertOpStr` 已移到 alert_codes.h（快照序列化也要用）。
// ★两者必须成对，且只能有一份实现★——写出去的 op 串必须能被读回来，
// 否则一次"保存配置"就会把 oil_level 的 LE（低为坏）方向翻掉 = 油位低到底也不报警。
static void applyAlertRule(const json& m, const char* key, AlertRule& r) {
    if (!m.contains(key)) return;
    const auto& o = m.at(key);
    // ★四级都可以写 null = 该量未标定这一级★（不是 0，也不是"很大的数"）
    // 梯子**从上往下填、null 留给低档**，见 alert_codes.h::alertLevel 那段。
    auto lvl = [&](const char* k, double& dst) {
        if (!o.contains(k)) return;
        dst = o.at(k).is_null() ? std::numeric_limits<double>::quiet_NaN()
                                : o.at(k).get<double>();
    };
    lvl("warn",   r.warn_v);
    lvl("alarm",  r.alarm_v);
    lvl("danger", r.danger_v);
    lvl("trip",   r.trip_v);
    if (o.contains("op")) r.op = parseAlertOp(o.at("op").get<std::string>(), r.op);
    // ★梯子写反是静默降级，不是报错★ 见 alert_codes.h::alertLadderMonotonic。
    // 只出声不改值：替运维"纠正"成某个猜测的顺序，比让他看见更危险。
    if (!alertLadderMonotonic(r))
        spdlog::warn("[config] alert_limits '{}' 的阈值梯子不单调"
                     "（warn={} alarm={} danger={} trip={} op={}）"
                     "—— 高等级可能永不命中，等于静默降级，请核对",
                     key, r.warn_v, r.alarm_v, r.danger_v, r.trip_v, alertOpStr(r.op));
}
static void parseAlertLimits(const json& m, AlertLimits& a) {
    // ★现场标定的静默失败 = 潜在漏报★ 阈值是占位、须现场标定，运维**必然**会改这块。
    // 键名打错（如 "hydrogen" 而非 "h2"）时会静默保留默认，改的人以为收紧了其实没有。
    // 故对未识别的键出声告警 —— 不改行为，只让打错立刻可见。
    // ★名单来自 alertRuleByName 那一份★（见 alert_codes.h）：解析、告警、序列化
    // 三处共用，加点位只改那一处。
    for (auto it = m.begin(); it != m.end(); ++it) {
        if (it.key() == "c2h2_detect") continue;          // 标量，不是 AlertRule
        if (!alertRuleByName(a, it.key()))
            spdlog::warn("[config] alert_limits 未识别的键 '{}'（拼写错误？该项被忽略、沿用默认阈值）",
                         it.key());
    }
    for (const auto& n : alertRuleNames())
        applyAlertRule(m, n.c_str(), *alertRuleByName(a, n));
    a.c2h2_detect = JG(m, "c2h2_detect", a.c2h2_detect);
}

// ── 速率判据阈值（★采集器不判，只原样往返★，见 config.h::RateLimits）─────────
// 解析侧和序列化侧必须成对存在，否则一次"保存配置"就把整段抹掉 ——
// 而抹掉之后 Python 侧的速率判据会明说"未配置"退出，不会静默变正常。
// 但那也意味着 >30ppm/天 这条判据从此不再运行，没人会注意到。
static void parseRateRules(const json& m, std::map<std::string, AlertRule>& out) {
    if (!m.is_object()) return;
    for (auto it = m.begin(); it != m.end(); ++it) {
        const auto& o = it.value();
        if (!o.is_object()) continue;
        AlertRule r{};
        // ★warn/alarm 都可以是 null = 该级未标定★（标准只给了一个数，
        // 编第二个数就是编数据）。NaN 是唯一与方向无关的"没有这一级"表示法。
        auto num = [&](const char* k) {
            return (o.contains(k) && !o.at(k).is_null())
                 ? o.at(k).get<double>() : std::numeric_limits<double>::quiet_NaN();
        };
        r.warn_v  = num("warn");
        r.alarm_v = num("alarm");
        r.danger_v = num("danger");
        r.trip_v   = num("trip");
        r.op = o.contains("op") ? parseAlertOp(o.at("op").get<std::string>(), AlertOp::GT)
                                : AlertOp::GT;
        out[it.key()] = r;
    }
}
static void parseRateLimits(const json& m, RateLimits& r) {
    r.enabled                 = JG(m, "enabled",                 r.enabled);
    r.min_days_daily          = JG(m, "min_days_daily",          r.min_days_daily);
    r.min_days_monthly        = JG(m, "min_days_monthly",        r.min_days_monthly);
    r.monthly_window_days     = JG(m, "monthly_window_days",     r.monthly_window_days);
    r.daily_max_gap_days      = JG(m, "daily_max_gap_days",      r.daily_max_gap_days);
    r.monthly_max_gap_days    = JG(m, "monthly_max_gap_days",    r.monthly_max_gap_days);
    r.baseline_retention_days = JG(m, "baseline_retention_days", r.baseline_retention_days);
    r.relative_min_delta_ppm  = JG(m, "relative_min_delta_ppm",  r.relative_min_delta_ppm);
    if (m.contains("daily"))   parseRateRules(m.at("daily"),   r.daily);
    if (m.contains("monthly")) parseRateRules(m.at("monthly"), r.monthly);
    if (m.contains("relative_monthly"))
        parseRateRules(m.at("relative_monthly"), r.relative_monthly);
    if (m.contains("absolute_gas"))
        parseRateRules(m.at("absolute_gas"), r.absolute_gas);
    // ★基线留存必须活得比月窗长★ 否则月度判据永远不触发，且一声不吭。
    // 这里只出声不改值：改成"安全值"会让配置文件与实际生效的值不一致，
    // 而判它的是另一个进程，看到的仍是文件里那个数。
    if (r.baseline_retention_days <= r.monthly_window_days)
        spdlog::warn("[config] rate_limits.baseline_retention_days({}) <= "
                     "monthly_window_days({})：月度速率判据会因基线被清掉而永不触发",
                     r.baseline_retention_days, r.monthly_window_days);
}

// ── appConfigFromJson (内部) ──────────────────────────────────────────────────
static AppConfig appConfigFromJson(const json& j) {
    AppConfig cfg;

    if (j.contains("mqtt")) {
        auto& m = j["mqtt"];
        cfg.mqtt.broker       = JG(m,"broker",       cfg.mqtt.broker);
        cfg.mqtt.port         = JG(m,"port",          cfg.mqtt.port);
        cfg.mqtt.client_id    = JG(m,"client_id",     cfg.mqtt.client_id);
        cfg.mqtt.username     = JG(m,"username",      cfg.mqtt.username);
        cfg.mqtt.password     = JG(m,"password",      cfg.mqtt.password);
        cfg.mqtt.topic_prefix = JG(m,"topic_prefix",  cfg.mqtt.topic_prefix);
        cfg.mqtt.qos          = JG(m,"qos",           cfg.mqtt.qos);
        cfg.mqtt.retain       = JG(m,"retain",        cfg.mqtt.retain);
        cfg.mqtt.keepalive    = JG(m,"keepalive",     cfg.mqtt.keepalive);
    }
    // ★★ alert_limits 必须在 devices 之前解析 ★★
    // devices[].alert_limits 是**稀疏覆盖**，它的基底是全局 alert_limits。
    // 若顺序反过来，每台设备都会以「编译期默认值」为基底 —— 现场标定过的全局
    // 阈值对所有设备静默失效，而算出来的数依然像模像样，没有任何报错。
    // config_roundtrip_test ③‴ 有一条专门钉这个顺序。
    if (j.contains("alert_limits")) parseAlertLimits(j["alert_limits"], cfg.alerts);

    if (j.contains("devices")) {
        for (auto& d : j["devices"]) {
            DeviceEntry entry;
            entry.id      = d.at("id").get<std::string>();
            entry.enabled = JG(d,"enabled", true);
            entry.protocol = parseProtocol(d.at("protocol").get<std::string>());
            entry.reconnect_interval_sec = JG(d,"reconnect_interval_sec", 5);
            // 变压器三级身份（可选；三者齐全才落 readings）
            entry.company_id     = JG(d,"company_id",     std::string(""));
            entry.station_id     = JG(d,"station_id",     std::string(""));
            entry.transformer_id = JG(d,"transformer_id", std::string(""));
            // 铭牌/台账：采集器只保管，不使用。缺块 = 全空，不是错误。
            if (d.contains("nameplate")) {
                auto& n = d["nameplate"];
                entry.nameplate.model           = JG(n,"model",           std::string(""));
                entry.nameplate.capacity_kva    = JG(n,"capacity_kva",    std::string(""));
                entry.nameplate.manufacturer    = JG(n,"manufacturer",    std::string(""));
                entry.nameplate.made_on         = JG(n,"made_on",         std::string(""));
                entry.nameplate.commissioned_on = JG(n,"commissioned_on", std::string(""));
                entry.nameplate.voltage_kv      = JG(n,"voltage_kv",      std::string(""));
                entry.nameplate.oil_mass_kg          = JG(n,"oil_mass_kg",          std::string(""));
                entry.nameplate.oil_density_kg_per_l = JG(n,"oil_density_kg_per_l", std::string(""));
                entry.nameplate.op_state             = JG(n,"op_state",             std::string(""));
            }
            // ── 按台阈值覆盖 ────────────────────────────────────────────
            // ★只存 JSON 里真出现过的键★ 存全量的话，日后改全局阈值时这台会
            // 僵在旧值上，而配置文件看不出它被"钉住"了。
            // ★起点是全局规则而不是空规则★：配置里只写 {"warn":15} 时，
            // op/alarm/danger 必须继承全局，否则 op 会退回内置默认，
            // 而 oil_level 那种方向反转的量一旦 op 错了就是"低到底也不报警"。
            if (d.contains("alert_limits") && d["alert_limits"].is_object()) {
                for (auto it = d["alert_limits"].begin();
                     it != d["alert_limits"].end(); ++it) {
                    const AlertRule* base = alertRuleByName(cfg.alerts, it.key());
                    if (!base) {
                        spdlog::warn("[config] devices[{}].alert_limits 未识别的键 '{}'"
                                     "（拼写错误？该项被忽略）", entry.id, it.key());
                        continue;
                    }
                    AlertRule r = *base;
                    applyAlertRule(d["alert_limits"], it.key().c_str(), r);
                    entry.alert_overrides[it.key()] = r;
                }
            }
            switch (entry.protocol) {
                case Protocol::MODBUS:
                    if (d.contains("modbus"))   entry.modbus   = parseModbus(d["modbus"]);
                    break;
                case Protocol::IEC104:
                    if (d.contains("iec104"))   entry.iec104   = parseIEC104(d["iec104"]);
                    break;
                case Protocol::IEC61850:
                    if (d.contains("iec61850")) entry.iec61850 = parseIEC61850(d["iec61850"]);
                    break;
                case Protocol::OPCUA:
                    if (d.contains("opcua"))    entry.opcua    = parseOpcUa(d["opcua"]);
                    break;
                case Protocol::DLT645:
                    if (d.contains("dlt645"))   entry.dlt645   = parseDlt645(d["dlt645"]);
                    break;
                case Protocol::DLT698:
                    if (d.contains("dlt698"))   entry.dlt698   = parseDlt698(d["dlt698"]);
                    break;
            }
            cfg.devices.push_back(std::move(entry));
        }
    }
    if (j.contains("web")) {
        auto& m = j["web"];
        cfg.web.port       = JG(m,"port",       cfg.web.port);
        cfg.web.bind       = JG(m,"bind",       cfg.web.bind);
        cfg.web.enabled    = JG(m,"enabled",    cfg.web.enabled);
        cfg.web.debug      = JG(m,"debug",      cfg.web.debug);
        cfg.web.debug_root = JG(m,"debug_root", cfg.web.debug_root);
        cfg.web.tls_enabled= JG(m,"tls_enabled",cfg.web.tls_enabled);
        cfg.web.tls_cert   = JG(m,"tls_cert",   cfg.web.tls_cert);
        cfg.web.tls_key    = JG(m,"tls_key",    cfg.web.tls_key);
    }
    // runtime：采集器与 edge_web 两个进程的会合点。★两边读同一份 stack.json，
    // 所以只要不手改就不会不一致；真要改必须两个进程一起重启★
    if (j.contains("runtime")) {
        auto& m = j["runtime"];
        cfg.runtime.dir             = JG(m,"dir",             cfg.runtime.dir);
        cfg.runtime.min_interval_ms = JG(m,"min_interval_ms", cfg.runtime.min_interval_ms);
        cfg.runtime.stale_after_s   = JG(m,"stale_after_s",   cfg.runtime.stale_after_s);
    }
    if (j.contains("logging")) {
        auto& m = j["logging"];
        cfg.logging.level        = JG(m,"level",        cfg.logging.level);
        cfg.logging.file         = JG(m,"file",         cfg.logging.file);
        cfg.logging.max_bytes    = (size_t)JG(m,"max_bytes",(int)cfg.logging.max_bytes);
        cfg.logging.backup_count = JG(m,"backup_count", cfg.logging.backup_count);
    }
    if (j.contains("cache")) {
        auto& m = j["cache"];
        cfg.cache.enabled         = JG(m,"enabled",         cfg.cache.enabled);
        cfg.cache.db_path         = JG(m,"db_path",         cfg.cache.db_path);
        cfg.cache.retention_hours = JG(m,"retention_hours", cfg.cache.retention_hours);
        cfg.cache.max_rows        = (int64_t)JG(m,"max_rows", (int)cfg.cache.max_rows);
        cfg.cache.history_topic   = JG(m,"history_topic",   cfg.cache.history_topic);
        cfg.cache.command_topic   = JG(m,"command_topic",   cfg.cache.command_topic);
        cfg.cache.replay_rate_ms  = JG(m,"replay_rate_ms",  cfg.cache.replay_rate_ms);
        cfg.cache.replay_chunk    = JG(m,"replay_chunk",    cfg.cache.replay_chunk);
        cfg.cache.auto_drain      = JG(m,"auto_drain",      cfg.cache.auto_drain);
        cfg.cache.drain_interval_sec = JG(m,"drain_interval_sec", cfg.cache.drain_interval_sec);
        cfg.cache.ack_timeout_ms  = JG(m,"ack_timeout_ms",  cfg.cache.ack_timeout_ms);
        cfg.cache.schema_locked   = JG(m,"schema_locked",   cfg.cache.schema_locked);
    }
    if (cfg.cache.history_topic.empty())
        cfg.cache.history_topic = cfg.mqtt.topic_prefix + "/history";
    if (cfg.cache.command_topic.empty())
        cfg.cache.command_topic = cfg.mqtt.topic_prefix + "/cmd/replay";
    if (j.contains("dga_db")) {
        auto& m = j["dga_db"];
        cfg.dga_db.enabled = JG(m,"enabled", cfg.dga_db.enabled);
        cfg.dga_db.db_path = JG(m,"db_path", cfg.dga_db.db_path);
    }
    if (j.contains("rate_limits"))  parseRateLimits(j["rate_limits"], cfg.rates);

    // ★生效阈值 = 全局 ∘ 本台覆盖★，在这里算一次，运行期直接用 entry.alerts。
    // 放在最后是因为全局与设备两段都要先解析完。派生量不序列化（见 config.h）。
    for (auto& e : cfg.devices) {
        e.alerts = cfg.alerts;
        for (const auto& kv : e.alert_overrides)
            if (AlertRule* r = alertRuleByName(e.alerts, kv.first)) *r = kv.second;
    }

    return cfg;
}

// ── appConfigToJson (内部) ────────────────────────────────────────────────────
static json appConfigToJson(const AppConfig& cfg) {
    json j;
    j["mqtt"] = {{"broker",cfg.mqtt.broker},{"port",cfg.mqtt.port},
        {"client_id",cfg.mqtt.client_id},{"username",cfg.mqtt.username},
        {"password",cfg.mqtt.password},{"topic_prefix",cfg.mqtt.topic_prefix},
        {"qos",cfg.mqtt.qos},{"retain",cfg.mqtt.retain},
        {"keepalive",cfg.mqtt.keepalive}};

    json devArr = json::array();
    for (auto& e : cfg.devices) {
        json d;
        d["id"]       = e.id;
        d["enabled"]  = e.enabled;
        d["protocol"] = protoStr(e.protocol);
        d["reconnect_interval_sec"] = e.reconnect_interval_sec;
        // ★变压器三级身份必须写出去★ 同 dga_db/alert_limits 的坑：只解析不序列化，
        // 一次"保存配置"就把它们抹掉。丢了之后 DgaWriter 认不出这台设备是哪台变压器，
        // ★readings 直接不再落行★——诊断流水线断粮，而采集/北向/界面全部正常。
        // 空串照写：空本身就是有效状态（非变压器设备），写出来才看得见。
        d["company_id"]     = e.company_id;
        d["station_id"]     = e.station_id;
        d["transformer_id"] = e.transformer_id;
        // ★铭牌同理，必须写出去★ 采集器自己一个字节都不用，正因如此最容易被漏掉：
        // 漏了不会有任何症状，直到某天有人在 Web 上点一次"保存配置"，
        // 现场三台变压器的台账**一次性全没了**，而采集/诊断/北向全部照常工作。
        // 全空也照写：空块本身无歧义（"这台没填台账"由字段空串表达，不由块的有无表达），
        // 于是一次往返不会改变任何语义。
        d["nameplate"] = {
            {"model",           e.nameplate.model},
            {"capacity_kva",    e.nameplate.capacity_kva},
            {"manufacturer",    e.nameplate.manufacturer},
            {"made_on",         e.nameplate.made_on},
            {"commissioned_on", e.nameplate.commissioned_on},
            {"voltage_kv",      e.nameplate.voltage_kv},
            {"oil_mass_kg",          e.nameplate.oil_mass_kg},
            {"oil_density_kg_per_l", e.nameplate.oil_density_kg_per_l},
            {"op_state",             e.nameplate.op_state}};
        // ★按台阈值覆盖必须序列化★ 它是 resolve_limits.py 按铭牌展开的结果，
        // 只解析不写出去的话，一次"保存配置"就把整个分档结果抹回全局值 ——
        // 而全局值对高电压等级的机器是**放宽**的。空 map 不写键，保持文件干净。
        if (!e.alert_overrides.empty()) {
            json ov = json::object();
            for (const auto& kv : e.alert_overrides) {
                const AlertRule& r = kv.second;
                auto nn = [](double v) { return std::isnan(v) ? json(nullptr) : json(v); };
                ov[kv.first] = {{"warn", nn(r.warn_v)}, {"alarm", nn(r.alarm_v)},
                                {"danger", nn(r.danger_v)}, {"trip", nn(r.trip_v)},
                                {"op", alertOpStr(r.op)}};
            }
            d["alert_limits"] = ov;
        }
        switch (e.protocol) {
            case Protocol::MODBUS: {
                json pts = json::array();
                for (auto& p : e.modbus.points)
                    pts.push_back({{"name",p.name},{"address",p.address},
                        {"func_code",p.func_code},{"data_type",dataTypeStr(p.data_type)},
                        {"scale",p.scale},{"offset",p.offset},
                        {"unit",p.unit},{"description",p.description}});
                d["modbus"] = {{"host",e.modbus.host},{"port",e.modbus.port},
                    {"unit_id",e.modbus.unit_id},{"timeout",e.modbus.timeout_sec},
                    {"poll_interval",e.modbus.poll_interval},{"points",pts}};
                break;
            }
            case Protocol::IEC104: {
                json pts = json::array();
                for (auto& p : e.iec104.points)
                    pts.push_back({{"name",p.name},{"ioa",p.ioa},{"type_id",p.type_id},
                        {"scale",p.scale},{"offset",p.offset},
                        {"unit",p.unit},{"description",p.description}});
                d["iec104"] = {{"host",e.iec104.host},{"port",e.iec104.port},
                    {"common_address",e.iec104.common_address},
                    {"poll_interval",e.iec104.poll_interval},
                    {"timeout",e.iec104.timeout_sec},{"points",pts}};
                break;
            }
            case Protocol::IEC61850: {
                json pts = json::array();
                for (auto& p : e.iec61850.points)
                    pts.push_back({{"name",p.name},{"object_ref",p.object_ref},
                        {"fc",p.fc},{"scale",p.scale},{"offset",p.offset},
                        {"unit",p.unit},{"description",p.description}});
                d["iec61850"] = {{"host",e.iec61850.host},{"port",e.iec61850.port},
                    {"poll_interval",e.iec61850.poll_interval},
                    {"timeout_ms",e.iec61850.timeout_ms},
                    {"auth_password",e.iec61850.auth_password},
                    {"use_reports",e.iec61850.use_reports},{"points",pts}};
                break;
            }
            case Protocol::OPCUA: {
                json pts = json::array();
                for (auto& p : e.opcua.points)
                    pts.push_back({{"name",p.name},{"node_id",p.node_id},
                        {"scale",p.scale},{"offset",p.offset},
                        {"unit",p.unit},{"description",p.description}});
                d["opcua"] = {{"endpoint_url",e.opcua.endpoint_url},
                    {"poll_interval",e.opcua.poll_interval},
                    {"timeout_ms",e.opcua.timeout_ms},
                    {"security_policy",e.opcua.security_policy},
                    {"username",e.opcua.username},{"password",e.opcua.password},
                    {"points",pts}};
                break;
            }
            case Protocol::DLT645: {
                json mts = json::array();
                for (auto& m : e.dlt645.meters) {
                    json pts = json::array();
                    for (auto& p : m.points)
                        pts.push_back({{"name",p.name},{"data_id",p.data_id},
                            {"scale",p.scale},{"offset",p.offset},
                            {"unit",p.unit},{"description",p.description}});
                    mts.push_back({{"id",m.id},{"meter_address",m.meter_address},
                        {"points",pts}});
                }
                d["dlt645"] = {{"connection_type",e.dlt645.connection_type},
                    {"serial_port",e.dlt645.serial_port},{"baud_rate",e.dlt645.baud_rate},
                    {"host",e.dlt645.host},{"tcp_port",e.dlt645.tcp_port},
                    {"poll_interval",e.dlt645.poll_interval},
                    {"timeout_ms",e.dlt645.timeout_ms},{"meters",mts}};
                break;
            }
            case Protocol::DLT698: {
                json mts = json::array();
                for (auto& m : e.dlt698.meters) {
                    json pts = json::array();
                    for (auto& p : m.points)
                        pts.push_back({{"name",p.name},{"oad",p.oad},
                            {"scale",p.scale},{"offset",p.offset},
                            {"unit",p.unit},{"description",p.description}});
                    mts.push_back({{"id",m.id},{"meter_address",m.meter_address},
                        {"points",pts}});
                }
                d["dlt698"] = {{"connection_type",e.dlt698.connection_type},
                    {"serial_port",e.dlt698.serial_port},{"baud_rate",e.dlt698.baud_rate},
                    {"host",e.dlt698.host},{"tcp_port",e.dlt698.tcp_port},
                    {"poll_interval",e.dlt698.poll_interval},
                    {"timeout_ms",e.dlt698.timeout_ms},{"meters",mts}};
                break;
            }
        }
        devArr.push_back(std::move(d));
    }
    j["devices"] = devArr;
    j["cache"] = {{"enabled",cfg.cache.enabled},{"db_path",cfg.cache.db_path},
        {"retention_hours",cfg.cache.retention_hours},
        {"max_rows",(int)cfg.cache.max_rows},
        {"history_topic",cfg.cache.history_topic},
        {"command_topic",cfg.cache.command_topic},
        {"replay_rate_ms",cfg.cache.replay_rate_ms},
        {"auto_drain",cfg.cache.auto_drain},
        {"drain_interval_sec",cfg.cache.drain_interval_sec},
        {"ack_timeout_ms",cfg.cache.ack_timeout_ms},
        {"schema_locked",cfg.cache.schema_locked},
        {"replay_chunk",cfg.cache.replay_chunk}};
    j["web"]     = {{"port",cfg.web.port},{"bind",cfg.web.bind},{"enabled",cfg.web.enabled},
                    {"debug",cfg.web.debug},{"debug_root",cfg.web.debug_root},
                    {"tls_enabled",cfg.web.tls_enabled},{"tls_cert",cfg.web.tls_cert},
                    {"tls_key",cfg.web.tls_key}};
    // ★★ dga_db / alert_limits 必须序列化 ★★
    // 曾经漏掉这两段（只在解析侧认、不在序列化侧写）——后果是**任何一次配置保存**
    // （Web 的 PUT /api/config 或 POST /api/config/full，两者都会 saveConfig）都会
    // 把它们从 stack.json 里悄悄抹掉，**没有任何报错**：
    //   · dga_db 的 enabled 默认 false → 下次采集器重启后 DgaWriter 直接不写 readings
    //     → 诊断流水线断粮、界面一切正常 = ★彻头彻尾的漏报通道★
    //   · alert_limits 丢失 → 现场标定过的阈值悄悄退回内置默认值
    // 新增 AppConfig 字段时，★解析侧和序列化侧必须成对改★，否则就是同一个坑。
    j["dga_db"] = {{"enabled",cfg.dga_db.enabled},{"db_path",cfg.dga_db.db_path}};
    {
        auto rule = [](const AlertRule& r) {
            // danger/trip 为 NaN（该量未标定这一级）时写 null —— JSON 没有 NaN，
            // 而写成 0 会被读回来当成"该级阈值是 0"，那是恒成立的假告警。
            auto nn = [](double v) { return std::isnan(v) ? json(nullptr) : json(v); };
            return json{{"warn",nn(r.warn_v)},{"alarm",nn(r.alarm_v)},
                        {"danger",nn(r.danger_v)},{"trip",nn(r.trip_v)},
                        {"op",alertOpStr(r.op)}};
        };
        // ★键序与 alertRuleNames() 同一份★ 加点位只改 alert_codes.h 那张表
        const AlertLimits& a = cfg.alerts;
        json al = json::object();
        for (const auto& n : alertRuleNames()) al[n] = rule(*alertRuleByName(a, n));
        al["c2h2_detect"] = a.c2h2_detect;
        j["alert_limits"] = al;
    }
    // ★rate_limits 同样必须序列化★ 采集器一行都不用它，但只解析不写出去，
    // 第一次保存配置就会把整段速率阈值抹掉 —— 与 dga_db/alert_limits 同一个坑。
    {
        auto num = [](double v) { return std::isnan(v) ? json(nullptr) : json(v); };
        auto rule = [&](const AlertRule& r) {
            // danger/trip 也写出去：解析侧认它们，序列化侧不写 = 又一个"保存即抹掉"
            return json{{"warn", num(r.warn_v)}, {"alarm", num(r.alarm_v)},
                        {"danger", num(r.danger_v)}, {"trip", num(r.trip_v)},
                        {"op", alertOpStr(r.op)}};
        };
        auto group = [&](const std::map<std::string, AlertRule>& m) {
            json g = json::object();
            for (const auto& kv : m) g[kv.first] = rule(kv.second);
            return g;
        };
        const RateLimits& r = cfg.rates;
        j["rate_limits"] = {
            {"enabled",                 r.enabled},
            {"min_days_daily",          r.min_days_daily},
            {"min_days_monthly",        r.min_days_monthly},
            {"monthly_window_days",     r.monthly_window_days},
            {"daily_max_gap_days",      r.daily_max_gap_days},
            {"monthly_max_gap_days",    r.monthly_max_gap_days},
            {"baseline_retention_days", r.baseline_retention_days},
            {"relative_min_delta_ppm",  r.relative_min_delta_ppm},
            {"daily",                   group(r.daily)},
            {"monthly",                 group(r.monthly)},
            {"relative_monthly",        group(r.relative_monthly)},
            {"absolute_gas",            group(r.absolute_gas)}};
    }
    j["runtime"] = {{"dir",cfg.runtime.dir},
                    {"min_interval_ms",cfg.runtime.min_interval_ms},
                    {"stale_after_s",cfg.runtime.stale_after_s}};
    j["logging"] = {{"level",cfg.logging.level},{"file",cfg.logging.file},
        {"max_bytes",(int)cfg.logging.max_bytes},
        {"backup_count",cfg.logging.backup_count}};
    return j;
}

// ── loadConfig ────────────────────────────────────────────────────────────────
AppConfig loadConfig(const std::string& path) {
    std::ifstream f(path);
    if (!f.is_open()) throw std::runtime_error("无法打开配置文件: " + path);
    json j;
    try { f >> j; }
    catch (const json::parse_error& e) {
        throw std::runtime_error(std::string("JSON 解析错误: ") + e.what());
    }
    AppConfig cfg = appConfigFromJson(j);
    if (cfg.devices.empty())
        throw std::runtime_error("配置文件中没有 devices[]，请检查格式");
    return cfg;
}

// ── saveConfig ────────────────────────────────────────────────────────────────
void saveConfig(const AppConfig& cfg, const std::string& path) {
    std::ofstream f(path);
    if (!f.is_open()) throw std::runtime_error("无法写配置: " + path);
    f << appConfigToJson(cfg).dump(2);
}

// ── 公共内存序列化/反序列化 ───────────────────────────────────────────────────
std::string appConfigToJsonString(const AppConfig& cfg) {
    return appConfigToJson(cfg).dump(2);
}

AppConfig appConfigFromJsonString(const std::string& s) {
    json j;
    try { j = json::parse(s); }
    catch (const json::parse_error& e) {
        throw std::runtime_error(std::string("JSON 解析错误: ") + e.what());
    }
    if (!j.contains("devices") || j["devices"].empty())
        throw std::runtime_error("devices[] 不能为空");
    return appConfigFromJson(j);
}

} // namespace industrial
