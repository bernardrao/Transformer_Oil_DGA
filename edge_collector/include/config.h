#pragma once
/**
 * config.h — 多设备混合协议配置结构体
 *
 * 配置文件顶层结构：
 *   { "mqtt":{...}, "web":{...}, "logging":{...}, "devices":[...] }
 *
 * 每个 device 条目：
 *   { "id":"xxx", "protocol":"modbus|iec104|iec61850|opcua|dlt645|dlt698",
 *     "modbus":{...}  // 只填对应协议的块
 *   }
 *
 * DLT645/698 采用"总线"模型：一个条目 = 一个物理端点（串口或TCP网关），
 *   内含 meters[] 数组；同一端点的表由同一线程顺序轮询。
 */
#include "types.h"
#include "alert_codes.h"   // AlertLimits（装置级报警阈值，默认=前端那套）
#include "snapshot_ipc.h"  // RuntimeConfig（快照/控制套接字路径，采集器与 Web 进程共用）
#include <map>
#include <string>
#include <vector>

namespace industrial {

// ── MQTT ─────────────────────────────────────────────────────────────────────
struct MqttConfig {
    std::string broker       = "localhost";
    int         port         = 1883;
    std::string client_id    = "industrial_collector";
    std::string username;
    std::string password;
    std::string topic_prefix = "factory/line1";
    int         qos          = 1;
    bool        retain       = false;
    int         keepalive    = 60;
};

// ── Modbus TCP ───────────────────────────────────────────────────────────────
struct ModbusConfig {
    std::string              host          = "127.0.0.1";
    int                      port          = 502;
    int                      unit_id       = 1;
    int                      timeout_sec   = 3;
    double                   poll_interval = 1.0;
    std::vector<ModbusPoint> points;
};

// ── IEC 60870-5-104 ──────────────────────────────────────────────────────────
struct IEC104Config {
    std::string              host           = "127.0.0.1";
    int                      port           = 2404;
    int                      common_address = 1;
    double                   poll_interval  = 2.0;
    int                      timeout_sec    = 10;
    std::vector<IEC104Point> points;
};

// ── IEC 61850 MMS ────────────────────────────────────────────────────────────
struct IEC61850Config {
    std::string                host           = "127.0.0.1";
    int                        port           = 102;
    double                     poll_interval  = 1.0;
    int                        timeout_ms     = 5000;
    std::string                auth_password;
    bool                       use_reports    = false;
    std::vector<IEC61850Point> points;
};

// ── OPC UA ───────────────────────────────────────────────────────────────────
struct OpcUaConfig {
    std::string             endpoint_url    = "opc.tcp://127.0.0.1:4840";
    double                  poll_interval   = 1.0;
    int                     timeout_ms      = 5000;
    std::string             security_policy = "None";
    std::string             username;
    std::string             password;
    std::vector<OpcUaPoint> points;
};

// ── DLT645 总线配置 ──────────────────────────────────────────────────────────
// 一个条目 = 一根串口（或一个 TCP 网关），可挂多块表。
// 同一端点下的表由同一线程顺序轮询，保证 RS485 帧不冲突。
struct BusDlt645Config {
    std::string connection_type = "serial";   // "serial" | "tcp"
    std::string serial_port     = "/dev/ttyUSB0";
    int         baud_rate       = 9600;
    std::string host;                         // TCP 网关
    int         tcp_port        = 20108;
    double      poll_interval   = 5.0;        // 对整条总线的一轮的最小间隔（秒）
    int         timeout_ms      = 3000;       // 单表单次请求超时
    std::vector<MeterConfig645> meters;
};

// ── DLT698 总线配置 ──────────────────────────────────────────────────────────
struct BusDlt698Config {
    std::string connection_type = "serial";
    std::string serial_port     = "/dev/ttyUSB0";
    int         baud_rate       = 9600;
    std::string host;
    int         tcp_port        = 20108;
    double      poll_interval   = 5.0;
    int         timeout_ms      = 5000;
    std::vector<MeterConfig698> meters;
};

// ── Web / Log ────────────────────────────────────────────────────────────────
struct WebConfig {
    int         port    = 8080;
    std::string bind    = "0.0.0.0";
    bool        enabled = true;
    // debug 模式：从磁盘 web/ 目录实时伺服前端（改完刷新即可，免重新编译）。
    // 也可用命令行 --debug 开启。debug_root 空时用编译期 IC_WEB_SOURCE_DIR。
    bool        debug      = false;
    std::string debug_root;
    // HTTPS：tls_enabled=true 时用 SSLServer，需 cert/key（PEM）。
    // 生成自签证书：bash scripts/gen_cert.sh
    bool        tls_enabled = false;
    std::string tls_cert    = "cert.pem";
    std::string tls_key     = "key.pem";
};

struct LogConfig {
    std::string level        = "info";
    std::string file         = "collector.log";
    size_t      max_bytes    = 10 * 1024 * 1024;
    int         backup_count = 5;
};

// ── 本地缓存 / 断点续传 ──────────────────────────────────────────────────────
// 无论 MQTT 是否在线都缓存；收到续传指令后回放到 history_topic。
//   指令 JSON（发到 command_topic）：
//     {}                              普通续传：从持久化断点继续，发完推进断点
//     {"since": <rowid>}              从指定游标续传（不动断点）
//     {"start":"ISO","end":"ISO"}     按时间段回放（不动断点）
struct CacheConfig {
    bool        enabled        = true;
    std::string db_path        = "cache.db";
    int         retention_hours= 24;          // 缓存保留时长
    int64_t     max_rows       = 1000000;     // 行数上限（防磁盘失控）
    std::string history_topic;                // 空=用 {prefix}/history
    std::string command_topic;                // 空=用 {prefix}/cmd/replay
    int         replay_rate_ms = 50;          // 每条回放间隔
    int         replay_chunk   = 200;         // 每次查询块大小

    // ── 已送达水位线（北向可靠通道）──────────────────────────────────────
    // ★为什么需要★ broker 部署在中心侧，边缘按保留期删数据时必须知道
    // 数据是否真的送到了中心。实时通道是 best-effort（离线直接丢，靠缓存兜底），
    // 只有这条排空通道带 PUBACK 确认，游标才是可信的"已送达"凭据。
    //
    // 代价：每行数据会走两次北向（实时一次 + 排空一次，不同 topic）。
    // 实时通道给页面看，排空通道是可靠副本。计量链路上可把间隔调大或关掉实时。
    bool        auto_drain      = true;       // 自动排空缓存（false=仅中心下令时补送）
    int         drain_interval_sec = 30;      // 排空轮询间隔
    int         ack_timeout_ms  = 15000;      // 等 PUBACK 超时；超时不推进游标

    // ── 缓存列的冻结（三階段模型）─────────────────────────────────────────
    // cache_ring 的列 = 核心量 + 配置阶段的测点。schema_locked 控制“后期新增”：
    //   false（默认，调试/配置阶段）：配置点表里新出现的点，启动时 append 成独立列。
    //   true （正式运行）：新点只落 extra，不再加列。加字段前把它改回 false、
    //                      停采集、启动一次完成 ALTER，再改回 true 正式运行。
    // 冻结清单持久化在 meta.cache_columns，是运行期唯一权威（本开关只影响“是否追加”）。
    bool        schema_locked   = false;
};

// ── 变压器铭牌/台账 ──────────────────────────────────────────────────────────
// 采集器**不使用**这些字段，一个字节都不读、不上报、不落库 —— 它们纯粹是随设备
// 走的静态资料，供界面（adv_edge_web 底部铭牌栏）显示。放在设备条目里是因为
// 台账天然是"每台一份"，和三级身份同源；单开一个文件就得再维护一套 id 对应关系。
//
// ★全部是字符串，容量也是★ 数值型的 0 与"没填"分不开，而"没填"必须看得见。
// 空串 = 这一项没填，界面显示"—"；整块全空 = 这台的台账压根没配，界面要**明确
// 说出来**（"铭牌未配置"），不能和"填了但某项缺"渲染成同一个样子 —— 那正是
// strip_prefix 那个 bug 的形状：配置问题伪装成已知的数据缺口，被当成正常放过去。
struct NameplateInfo {
    std::string model;            // 型号，如 SFZ9-50000/110
    std::string capacity_kva;     // 额定容量（kVA），只写数字，单位由界面加
    std::string manufacturer;     // 制造厂家
    std::string made_on;          // 出厂日期 YYYY-MM-DD
    std::string commissioned_on;  // 投运日期 YYYY-MM-DD（与出厂日期不是一回事）
    // ★电压等级（kV）★ 也是字符串：数值型的 0 与"没填"分不开，同 capacity_kva。
    // 用途：DL/T 722-2014 的注意值按电压等级分档（乙炔 220kV及以下 5 / 330kV+ 1）。
    // ★但目前不参与选阈★ —— 乙炔的 warn 一律取最严的那档(1)，按电压放宽只会让
    // ≤220kV 的机器少报，与「漏报优先」相反。先作为台账字段存着、界面显示。
    std::string voltage_kv;
    // ★总油量与油密度★ 也是字符串，同上：0 与"没填"分不开，而这两个数直接进乘法。
    // 用途：DL/T 722-2014 的**绝对**产气速率 γa =(Ci₂−Ci₁)/Δt × m/ρ，没有它们算不出来。
    // ★单位写进字段名★ 导则的公式用 t 与 t/m³，而铭牌上标的是 kg 与 kg/L。
    // 两者数值上 1 kg/L = 1 t/m³ 但 180 kg ≠ 180 t —— 叫 oil_mass 早晚有人填错一个
    // 千倍的数，而 γa 是线性的，错一千倍不会报错，只会让判据永不触发。
    std::string oil_mass_kg;          // 设备总油量（kg），铭牌上有
    std::string oil_density_kg_per_l; // 油密度（kg/L），矿物油 20℃ 约 0.89
    // ★设备状态：投运前(交接) / 运行中★ 国标对这两种状态给的是**两套**注意值，
    // 投运前严得多（乙炔不得检出、总烃 20 而非 150）。取值见
    // config/standards.json 的 op_states："commissioning" | "in_service"。
    // ★空串 = 没填，不等于"运行中"★ —— 解析时会按默认表判并**在界面上标出来**，
    // 让"没配"与"配成运行中"看得出区别（shared/standards.py::DEFAULT_STATE）。
    std::string op_state;

    bool empty() const {
        return model.empty() && capacity_kva.empty() && manufacturer.empty()
            && made_on.empty() && commissioned_on.empty() && voltage_kv.empty()
            && oil_mass_kg.empty() && oil_density_kg_per_l.empty()
            && op_state.empty();
    }
};

// ── 单设备条目 ───────────────────────────────────────────────────────────────
// ── 按台的报警阈值覆盖 ───────────────────────────────────────────────────────
// ★为什么阈值不能只有全局一份★ 国标的注意值按**电压等级**和**设备状态**分档
// （DL/T 722-2014 乙炔 ≤220kV 是 5、≥330kV 是 1），同一个站里两台不同电压的
// 变压器不能共用一份阈值。
//
// ★分档规则不在 C++ 里★ 它在 shared/standards.py，由 scripts/resolve_limits.py
// 在**配置期**按铭牌展开成普通数字写进 devices[].alert_limits。采集器只管读数字。
// 若让四个消费者各自实现一遍"按电压选档"，就是把「四份数值漂移」升级成
// 「四份规则漂移」—— 后者连对账都写不出来。
struct DeviceEntry {
    std::string    id;
    bool           enabled  = true;
    Protocol       protocol = Protocol::MODBUS;

    // 变压器三级身份（公司/站点/变压器）。三者都非空时，本设备采到的 DGA 数据
    // 会由 DgaWriter 直写 readings 表（与诊断流水线共用同一个库）。留空则该设备
    // 只走 MQTT/Web，不落 readings —— 非变压器设备保持原行为不变。
    std::string    company_id;
    std::string    station_id;
    std::string    transformer_id;

    // 铭牌/台账（可选，采集器不使用，只是原样保管并写回）。见 NameplateInfo。
    NameplateInfo  nameplate;
    // 稀疏覆盖：只放这台真正与全局不同的点位（原样往返，序列化写它）
    std::map<std::string, AlertRule> alert_overrides;
    // ★运行时用这一份★ = 全局 alert_limits ∘ alert_overrides，解析末尾算好。
    // 不序列化（它是派生量；写出去就成了第二个真相源，改全局时这份会僵住）。
    AlertLimits    alerts;

    // 断线后重连间隔（秒）。每个设备独立线程内无限重连，间隔由用户配置。
    int            reconnect_interval_sec = 5;

    // 只有与 protocol 匹配的块会被使用
    ModbusConfig    modbus;
    IEC104Config    iec104;
    IEC61850Config  iec61850;
    OpcUaConfig     opcua;
    BusDlt645Config dlt645;
    BusDlt698Config dlt698;

    // 当前协议的轮询周期（便于上层统一读取）
    double pollInterval() const {
        switch (protocol) {
            case Protocol::MODBUS:   return modbus.poll_interval;
            case Protocol::IEC104:   return iec104.poll_interval;
            case Protocol::IEC61850: return iec61850.poll_interval;
            case Protocol::OPCUA:    return opcua.poll_interval;
            case Protocol::DLT645:   return dlt645.poll_interval;
            case Protocol::DLT698:   return dlt698.poll_interval;
        }
        return 1.0;
    }
};

// ── DGA 原始数据落库 ─────────────────────────────────────────────────────────
// 采集器直写 readings 表；诊断流水线(Python)读 readings、写 diagnosis/review_event。
// 写入方按表分离，无并发冲突。db_path **必须绝对路径**（两个进程工作目录不同）。
struct DgaDbConfig {
    bool        enabled = false;
    std::string db_path = "/var/lib/transformer/dga.db";
};

// ── 气体增长「速率」判据阈值（★采集器自己不判，只负责原样带着★）──────────────
//
// 为什么这段配置在 C++ 这边却没有任何代码用它：
//   速率判据（>30 ppm/天、乙炔 3 ppm/月，IEEE Std C57.104-91 的另一半）需要
//   历史状态，而 evaluateAlerts 是**刻意无状态**的（见 alert_codes.h 文件头）。
//   判它的是 Python 侧的定时任务 edge_diagnose/pipeline/rate_baseline.py。
//
// 那为什么不干脆放到 Python 自己的文件里：
//   ★因为 appConfigToJson 是白名单★ —— stack.json 里任何 C++ 不认识的顶层键，
//   都会在**第一次"保存配置"**时被静默抹掉（dga_db / alert_limits / nameplate
//   都栽过这个坑）。现场专家改完速率阈值，随手在 Web 上点一次保存，阈值就没了，
//   而且没有任何报错。所以：阈值只放一份，就放在 stack.json，C++ 负责原样往返。
//
// daily/monthly 用 map 而不是具名字段：C++ 不认识键名也能原样带回去，
// 专家新增一个点位不会被"未识别的键"吞掉。★默认为空★ —— 内置一份数字就是
// 第二份口径，迟早与配置分叉；配置里没有时，Python 侧会明说"未配置、不判"。
struct RateLimits {
    bool   enabled                 = true;
    double min_days_daily          = 0.5;    // 时间差小于此值不判（除以≈0 会得到假告警）
    double min_days_monthly        = 7.0;
    double monthly_window_days     = 30.0;   // 月窗回看天数
    double daily_max_gap_days      = 3.0;    // 基线离目标日超过此值就不判（见 rate_baseline）
    double monthly_max_gap_days    = 15.0;
    double baseline_retention_days = 400.0;  // ★必须严格大于 monthly_window_days★
    // 相对产气速率的「噪声底」：增量小于此值时不判（DL/T 722 说"起始含量很低时
    // 不宜采用相对产气速率"，我们落到**增量**上而不是基线上——按基线设门槛会把
    // 总烃 5→20 这种真劣化一起挡掉，详见 shared/rate_rules.py）
    double relative_min_delta_ppm  = 2.0;
    std::map<std::string, AlertRule> daily;             // ppm/天  绝对速率
    std::map<std::string, AlertRule> monthly;           // ppm/月  绝对速率
    std::map<std::string, AlertRule> relative_monthly;  // %/月   ★相对★速率
    std::map<std::string, AlertRule> absolute_gas;      // mL/天  ★绝对产气★速率
    // ★absolute_gas 是唯一按台算的判据★ 阈值全局一份，但换算要用每台铭牌的
    // oil_mass_kg / oil_density_kg_per_l（见 NameplateInfo）。所以那两个铭牌字段
    // 掉了不只是台账少两行，是这条判据整条不判 —— 而且只显示"未标定"，不报错。
};

// ── 全局配置 ─────────────────────────────────────────────────────────────────
struct AppConfig {
    MqttConfig               mqtt;
    std::vector<DeviceEntry> devices;
    WebConfig                web;
    LogConfig                logging;
    CacheConfig              cache;
    DgaDbConfig              dga_db;
    AlertLimits              alerts;   // 装置级报警阈值；默认=前端 dga.js，stack.json 的 alert_limits 可覆盖（现场标定不重编）
    RateLimits               rates;    // 速率判据阈值；★采集器不判，只负责原样往返★（见 RateLimits 注释）
    RuntimeConfig            runtime;  // 快照文件 + 控制套接字所在目录（tmpfs）。★采集器与 edge_web 两个进程必须一致★
};

AppConfig   loadConfig(const std::string& path);
void        saveConfig(const AppConfig& cfg, const std::string& path);

// Web 配置 API 用：内存序列化/反序列化（无文件 I/O）
std::string appConfigToJsonString(const AppConfig& cfg);
AppConfig   appConfigFromJsonString(const std::string& jsonStr);

} // namespace industrial
