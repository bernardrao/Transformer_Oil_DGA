// config_roundtrip_test.cpp — stack.json 序列化 ⇄ 解析 往返回归
//
// 编译：make config_roundtrip_test && ./config_roundtrip_test
//
// ★为什么必须有这个测试★
// 曾经 dga_db 与 alert_limits 只在**解析侧**被认、序列化侧漏写。后果不是"少个字段"，
// 而是：Web 上点一次"保存配置"（PUT /api/config 或 POST /api/config/full，两者都
// 会 saveConfig）就把它们从 stack.json 里**静默抹掉**。下次采集器重启时
// dga_db.enabled 回到默认 false → DgaWriter 不再写 readings → 诊断流水线断粮，
// 而界面、日志、报警一切正常 —— ★一条彻头彻尾的漏报通道，且完全无声★。
//
// 所以：AppConfig 新增字段时，解析与序列化必须成对改，并在这里加一条断言。

#include "config.h"
#include <nlohmann/json.hpp>
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <cmath>
#include <string>
#include <vector>

using namespace industrial;

static int g_pass = 0, g_fail = 0;
static void chk(bool cond, const char* what) {
    if (cond) ++g_pass;
    else { ++g_fail; std::printf("  ✗ %s\n", what); }
}

// ── ⑥ 用的：递归收集 JSON 里所有键路径 ──────────────────────────────────────
// 数组元素按下标展开（devices[0].nameplate.model），这样"第 2 台的铭牌没了"
// 也是一条独立的缺失项，不会被第 1 台掩盖。
static void keyPaths(const nlohmann::json& j, const std::string& prefix,
                     std::vector<std::string>& out) {
    if (j.is_object()) {
        for (auto it = j.begin(); it != j.end(); ++it) {
            std::string p = prefix.empty() ? it.key() : prefix + "." + it.key();
            out.push_back(p);
            keyPaths(it.value(), p, out);
        }
    } else if (j.is_array()) {
        for (size_t i = 0; i < j.size(); ++i) {
            std::string p = prefix + "[" + std::to_string(i) + "]";
            keyPaths(j[i], p, out);
        }
    }
}

int main() {
    std::printf("── config 往返回归 ──\n");

    AppConfig a;
    // 一个最小可用配置（devices 非空：appConfigFromJson 之外的 loadConfig 会校验）
    DeviceEntry d;
    d.id = "dga_tx1";
    d.protocol = Protocol::IEC61850;
    d.iec61850.host = "127.0.0.1";
    d.iec61850.port = 15638;
    // ★变压器三级身份：丢了 DgaWriter 就认不出这台是哪台变压器 → readings 停写★
    d.company_id     = "DEMO-A";
    d.station_id     = "ST-01";
    d.transformer_id = "T1";
    // ★铭牌/台账：采集器自己一个字节都不用，所以最容易被漏在序列化外★
    // 漏了没有任何症状 —— 直到某天有人点一次"保存配置"，现场几台变压器的台账
    // 一次性全没了，而采集/诊断/北向全部照常。台账没有别的副本，就是配置本身。
    d.nameplate.model           = "SFZ9-50000/110";
    d.nameplate.capacity_kva    = "50000";
    d.nameplate.manufacturer    = "某某变压器厂";
    d.nameplate.made_on         = "2002-06-18";
    d.nameplate.commissioned_on = "2002-08-01";
    d.nameplate.voltage_kv      = "110";
    d.nameplate.oil_mass_kg          = "180";   // 铭牌上的总油量(kg)
    d.nameplate.oil_density_kg_per_l = "0.89";  // 油密度(kg/L)
    d.nameplate.op_state             = "in_service";  // 运行中（国标两套值之一）
    // ★按台阈值覆盖★ 国标按电压等级分档，同站两台不同电压不能共用一份阈值。
    // 这里给第一台钉一个 micro_water 覆盖（模拟 resolve_limits.py 的产物）。
    d.alert_overrides["micro_water"] =
        AlertRule{ 15, 35, AlertOp::GE, std::numeric_limits<double>::quiet_NaN() };
    a.devices.push_back(d);

    // 第二台：铭牌整块留空。空块必须**原样**活下来 ——
    // 界面靠"所有项全空"判定"这台没配台账"并明说出来；若往返后变成缺块或被填了
    // 默认值，"没配置"就会退化成"—"，与"配了但某项缺"分不开。
    DeviceEntry d2 = d;
    d2.id = "dga_tx2";
    d2.transformer_id = "T2";
    d2.nameplate = NameplateInfo{};
    d2.alert_overrides.clear();   // 这一台"什么都没配"，阈值完全跟随全局
    a.devices.push_back(d2);

    a.mqtt.broker       = "127.0.0.1";
    a.mqtt.port         = 15631;
    a.mqtt.topic_prefix = "substation/st01";
    a.cache.enabled     = true;
    a.cache.db_path     = "/data/stack.db";

    // ★这两段就是曾经丢掉的★
    a.dga_db.enabled = true;
    a.dga_db.db_path = "/data/stack.db";
    a.alerts.h2.warn_v      = 77;      // 模拟现场标定过的阈值（★③‴要用它验解析顺序★）
    a.alerts.h2.alarm_v     = 155;
    a.alerts.h2.danger_v    = 900;     // ★第 3 级★ 手册 v2 对氢气这一级写 '—'，
                                       //   内置默认已置空，所以必须在夹具里显式标一个，
                                       //   否则"第三级能不能活着往返"这条就没人验了
    a.alerts.h2.trip_v      = 5000;    // ★第 4 级（停运）★
    a.alerts.c2h2_detect    = 0.5;
    // oil_level 是唯一方向相反的（低为坏）——op 必须原样活下来
    chk(a.alerts.oil_level.op == AlertOp::LE, "前提：oil_level 内置方向是 LE");

    // ★速率判据阈值：采集器一行都不用它，所以最像"不必序列化"的那种字段★
    // 它是 >30ppm/天 / 乙炔 3ppm/月 这套判据的**唯一**阈值来源（判它的是
    // Python 侧定时任务）。被保存抹掉之后，那个任务会明说"未配置"而退出，
    // 不会静默变正常 —— 但那也意味着这条判据从此不再运行，没人会注意到。
    a.rates.monthly_window_days     = 30;
    a.rates.baseline_retention_days = 400;
    a.rates.daily["h2"]      = AlertRule{ 30, std::numeric_limits<double>::quiet_NaN(),
                                          AlertOp::GT };
    a.rates.monthly["c2h2"]  = AlertRule{ 3,  std::numeric_limits<double>::quiet_NaN(),
                                          AlertOp::GT };
    a.rates.relative_min_delta_ppm = 2.0;
    a.rates.relative_monthly["total_hc"] =
        AlertRule{ 10, std::numeric_limits<double>::quiet_NaN(), AlertOp::GT };
    a.rates.absolute_gas["c2h2"] =
        AlertRule{ 0.1, std::numeric_limits<double>::quiet_NaN(), AlertOp::GT };

    a.runtime.dir           = "/run/ic_test";
    a.runtime.stale_after_s = 42;

    AppConfig b = appConfigFromJsonString(appConfigToJsonString(a));

    // ① 常规段
    chk(b.mqtt.broker       == a.mqtt.broker,       "①mqtt.broker");
    chk(b.mqtt.topic_prefix == a.mqtt.topic_prefix, "①mqtt.topic_prefix");
    chk(b.devices.size()    == 2,                   "①devices 条数");
    chk(b.devices[0].id     == "dga_tx1",           "①device.id");
    chk(b.cache.db_path     == a.cache.db_path,     "①cache.db_path");
    chk(b.devices[0].company_id     == "DEMO-A", "★①device.company_id 必须活下来★");
    chk(b.devices[0].station_id     == "ST-01",  "★①device.station_id 必须活下来★");
    chk(b.devices[0].transformer_id == "T1",     "★①device.transformer_id 必须活下来（丢了=readings 停写）★");

    // ② ★dga_db：丢了就等于诊断断粮★
    chk(b.dga_db.enabled == true,            "★②dga_db.enabled 必须活下来（默认 false = 静默停写 readings）★");
    chk(b.dga_db.db_path == "/data/stack.db","★②dga_db.db_path 必须活下来★");

    // ③ ★alert_limits：丢了 = 现场标定过的阈值悄悄退回默认★
    chk(b.alerts.h2.warn_v   == 77,   "★③标定过的 h2 warn 阈值保住★");
    chk(b.alerts.h2.alarm_v  == 155,  "★③标定过的 h2 alarm 阈值保住★");
    chk(b.alerts.c2h2_detect == 0.5,  "★③c2h2 检出阈保住★");
    chk(b.alerts.oil_level.op == AlertOp::LE,
        "★③oil_level 的 LE 方向保住（翻成 GE = 油位低到底也不报警）★");
    chk(b.alerts.c2h2.op == AlertOp::GT, "③c2h2 的 GT 方向保住");
    // ★2026-07-31 起关键气体一律 GT★（IEEE 表里"正常"含边界值：正常 100 ⇒ ≤100 正常）
    chk(b.alerts.ch4.op      == AlertOp::GT, "③关键气体的 GT 方向保住");
    chk(b.alerts.total_hc.op == AlertOp::GE, "③非关键气体的 GE 方向保住");
    // ★第三级"危险"必须活下来★ 丢了就退回两级，四级判别静默失效
    chk(b.alerts.h2.danger_v   == 900,   "★③′标定过的 h2 危险阈保住★");
    // ★内置默认里被**故意置空**的那一级，往返后必须还是空★
    // 氢气的第 3 级是手册 v2 写 '—' + 单调性置空的结果（见 limit_policy）。
    // 序列化把它写成 0 的话，GT 方向恒成立 —— 每一条读数都报第 3 级。
    { AlertLimits d; chk(std::isnan(d.h2.danger_v),
        "★③′前提：内置默认的 h2 第 3 级是空的（手册写 '—' + 单调性置空）★"); }
    chk(b.alerts.tdcg.danger_v == 4630,  "★③′TDCG 危险阈保住★（TDCG≠总烃）");
    chk(b.alerts.tdcg.warn_v   == 720,   "★③′TDCG 注意阈保住★");
    // ★未标定的级往返后必须仍然是 NaN★ —— 变成 0 就是恒成立的假告警。
    // 2026-08-07 起梯子从上往下填，**每个点位的 danger 都有值了**，所以这条
    // 改用 warn 来验：oil_temp 是 {warn:null, alarm:85, danger:95}，
    // warn 这一格才是现在的"未标定"代表。
    chk(std::isnan(b.alerts.oil_temp.warn_v),
        "★③′未标定的 warn 往返后仍是 NaN（变 0 = GE 方向恒成立 = 永远告警）★");
    chk(b.alerts.oil_temp.alarm_v == 85 && b.alerts.oil_temp.danger_v == 95,
        "★③′油温按 danger>alarm>warn 填在高两档★ 放在 warn/alarm 上的话，"
        "油温再高也到不了第 3 级，bit24 对它形同不存在");
    // ★第 4 级（停运）同理★ 2026-08-07 手册 v2 加的一级。现网全部未标定，
    // 所以这一级最像"反正没人用、不写也行"的字段 —— 而它恰恰是最高级别的报警。
    chk(b.alerts.h2.trip_v == 5000, "★③′h2 第 4 级（trip/停运）阈值保住★");
    chk(std::isnan(b.alerts.tdcg.trip_v),
        "★③′未标定的 trip 往返后仍是 NaN（变 0 = 永远停运级）★");

    // ③′ ★铭牌/台账：配置是这份数据的唯一副本，丢了就是丢了★
    chk(b.devices[0].nameplate.model           == "SFZ9-50000/110", "★③′铭牌 model★");
    chk(b.devices[0].nameplate.capacity_kva    == "50000",          "★③′铭牌 capacity_kva★");
    chk(b.devices[0].nameplate.manufacturer    == "某某变压器厂",     "★③′铭牌 manufacturer★");
    chk(b.devices[0].nameplate.made_on         == "2002-06-18",     "★③′铭牌 made_on★");
    chk(b.devices[0].nameplate.commissioned_on == "2002-08-01",     "★③′铭牌 commissioned_on★");
    chk(b.devices[0].nameplate.voltage_kv      == "110",            "★③′铭牌 voltage_kv★");
    chk(b.devices[0].nameplate.oil_mass_kg          == "180"
        && b.devices[0].nameplate.oil_density_kg_per_l == "0.89",
        "★③′铭牌总油量/油密度★ 丢了 DL/T 722 的绝对产气速率就永远算不出来，"
        "而且不会报错——只会一直显示「未标定」");
    chk(b.devices[0].nameplate.op_state == "in_service", "★③′铭牌 op_state★（国标两套值：投运前/运行中）");
    chk(b.devices[1].nameplate.empty(),
        "★③′空铭牌往返后仍然是空（被填默认值就会把\"没配台账\"伪装成\"缺某项\"）★");

    // ③‴ ★按台阈值覆盖 + 解析顺序★
    chk(b.devices[0].alert_overrides.count("micro_water") == 1
        && b.devices[0].alert_overrides["micro_water"].warn_v == 15,
        "★③‴devices[].alert_limits 必须活下来★ 它是按铭牌电压分档展开的结果，"
        "被保存抹掉就退回全局值 —— 而全局值对高电压等级的机器是**放宽**的");
    chk(b.devices[0].alerts.micro_water.warn_v == 15,
        "★③‴生效阈值 = 全局 ∘ 本台覆盖★ 覆盖过的点位用本台的值");
    // ★这一条钉的是解析顺序，不是数值★
    // devices[].alert_limits 是稀疏覆盖，基底必须是**已解析的全局** alert_limits。
    // 若 alert_limits 在 devices 之后才解析，每台的基底就是编译期默认（h2.warn=100），
    // 现场标定过的 77 对所有设备静默失效 —— 而算出来的数依然像模像样。
    chk(b.devices[0].alerts.h2.warn_v == 77,
        "★③‴没被覆盖的点位取**全局标定值 77**，不是编译期默认 100★ "
        "（这一条一旦红了，多半是 alert_limits 的解析被挪到 devices 后面去了）");
    // ★比较必须容忍 NaN★ micro_water 的 warn 现在是"未标定"(NaN)，而 NaN==NaN
    // 在 C++ 里是 false —— 直接用 == 会让这条断言在两边都正确时反而红。
    auto same_lvl = [](double x, double y) {
        return (std::isnan(x) && std::isnan(y)) || x == y;
    };
    chk(b.devices[1].alert_overrides.empty()
        && same_lvl(b.devices[1].alerts.micro_water.warn_v, a.alerts.micro_water.warn_v)
        && same_lvl(b.devices[1].alerts.micro_water.alarm_v, a.alerts.micro_water.alarm_v)
        && same_lvl(b.devices[1].alerts.micro_water.danger_v, a.alerts.micro_water.danger_v),
        "★③‴没有覆盖的设备完全跟随全局★ 空 map 不写键，文件保持干净");

    // ③″ 速率判据阈值（map 型，键名 C++ 不认识也必须原样带回来）
    chk(b.rates.daily.count("h2") == 1,   "★③″rate_limits.daily.h2 必须活下来★");
    chk(b.rates.daily["h2"].warn_v == 30, "★③″日增速阈 30ppm/天 保住★");
    chk(b.rates.monthly.count("c2h2") == 1 && b.rates.monthly["c2h2"].warn_v == 3,
        "★③″乙炔月增速阈 3ppm/月 保住（这是绝对阈放宽 35 倍的对冲）★");
    // ★alarm 未标定必须仍是 NaN★ 变成 0 的话，">0" 恒成立 = 每一次判别都告警，
    // 而"天天都在告警"与"从不告警"对现场是同一个结果：没人再看它。
    chk(std::isnan(b.rates.daily["h2"].alarm_v),
        "★③″未标定的速率 alarm 往返后仍是 NaN（变 0 = 恒告警）★");
    chk(b.rates.baseline_retention_days == 400 && b.rates.monthly_window_days == 30,
        "★③″基线留存期/月窗保住（留存短于月窗 = 月度判据永不触发）★");
    chk(b.rates.relative_monthly.count("total_hc") == 1
        && b.rates.relative_monthly["total_hc"].warn_v == 10,
        "★③‴相对产气速率阈 10%/月（总烃）保住 —— DL/T 722-2014 的另一条腿★");
    chk(b.rates.relative_min_delta_ppm == 2.0,
        "★③‴相对速率噪声底保住（丢了会退回默认 2.0，现场改小了却不知道）★");
    chk(b.rates.absolute_gas.count("c2h2") == 1
        && b.rates.absolute_gas["c2h2"].warn_v == 0.1,
        "★③‴绝对产气速率阈 0.1mL/天（乙炔）保住 —— 0.1 这种小数最像「四舍五入没了」★");

    // ④ runtime：两个进程的会合点，丢了 Web 就找不到快照
    chk(b.runtime.dir           == "/run/ic_test", "④runtime.dir");
    chk(b.runtime.stale_after_s == 42,             "④runtime.stale_after_s");

    // ⑤ 二次往返稳定（保存两次不应继续退化）
    AppConfig c = appConfigFromJsonString(appConfigToJsonString(b));
    chk(c.dga_db.enabled == true && c.alerts.h2.warn_v == 77 &&
        c.alerts.oil_level.op == AlertOp::LE &&
        c.devices[0].transformer_id == "T1", "⑤连存两次仍不退化");

    // ⑥ ★通用闸：拿真的 stack.json 往返，逐个键路径比对★
    //
    // 上面 ①~⑤ 是**逐字段点名**的，只能守住已经想到的字段 —— 而这个 bug 家族的
    // 本质就是"没想到"：新加一个配置项、只写解析侧、测试里也忘了加断言，
    // 三处一起漏，于是回归测试全绿地放它过去。
    // 这一条不点名任何字段：源码树里那份 stack.json 有什么键，往返后就必须还有
    // 什么键。新加配置项时只要写进 stack.json，忘了序列化就会在这里当场失败。
    //
    // ★只查"少了什么"，不查"多了什么"★ 序列化侧把解析时缺省的字段补写出来
    // （例如缺块的 nameplate 被补成空块）是正常且期望的行为，不算退化。
    {
        std::ifstream f(IC_STACK_JSON);
        if (!f) {
            std::printf("  ⚠ 找不到 %s，⑥ 跳过\n", IC_STACK_JSON);
            ++g_fail;   // ★不是"跳过就算了"★：闸门本身失灵必须看得见
        } else {
            std::stringstream ss; ss << f.rdbuf();
            nlohmann::json src = nlohmann::json::parse(ss.str());
            nlohmann::json rt  =
                nlohmann::json::parse(appConfigToJsonString(
                    appConfigFromJsonString(ss.str())));

            std::vector<std::string> want, got;
            keyPaths(src, "", want);
            keyPaths(rt,  "", got);

            // ★唯一豁免：下划线开头的注释键★ JSON 没有注释，本项目用 `_comment`
            // 代替，采集器不解析它，所以保存一次就没了 —— 实测 run/stack.json 里
            // 那条 `_comment` 已经在某次保存中消失。这是**已知且可接受**的：注释丢了
            // 会被人眼看见，不会伪装成正常运行。★除此之外一律不许豁免★ ——
            // 往这里加白名单等于给自己开一条无声的字段丢失通道。
            auto exempt = [](const std::string& p) {
                return p.rfind("_", 0) == 0 || p.find("._") != std::string::npos;
            };

            int lost = 0;
            for (const auto& p : want) {
                if (exempt(p)) continue;
                bool found = false;
                for (const auto& q : got) if (p == q) { found = true; break; }
                if (!found) {
                    if (lost < 12) std::printf("  ✗ ⑥往返后丢失键：%s\n", p.c_str());
                    ++lost;
                }
            }
            char msg[128];
            std::snprintf(msg, sizeof msg,
                          "★⑥真实 stack.json 往返无字段丢失（丢了 %d 个）★", lost);
            chk(lost == 0, msg);
        }
    }

    std::printf("── 通过 %d / 失败 %d ──\n", g_pass, g_fail);
    if (g_fail == 0) std::printf("自测通过 %d/%d\n", g_pass, g_pass);
    return g_fail == 0 ? 0 : 1;
}
