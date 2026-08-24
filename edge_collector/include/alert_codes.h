#pragma once
/**
 * alert_codes.h — 装置级报警的 32 位事件码注册表 + 纯函数评估器
 *
 * ═══════════════════════════════════════════════════════════════════════════
 *  这是什么：把「装置级越限报警」编码成两条 32 位掩码，随每行 cache_ring 上北向。
 * ═══════════════════════════════════════════════════════════════════════════
 *
 * ★存储模型 = 每行带当前电平（level-on-every-row），不是边沿脉冲★
 *   cache_ring 本来每台每轮都写一行。event_warn/event_alarm 记的是**写这行那一刻
 *   的当前报警电平**（自描述），中心侧靠相邻行 diff 还原「变化前/后」事件序列：
 *   before=上一行、after=当前行。好处：采集侧**无状态**（每轮拿当前值比阈值即可，
 *   同 dga_throttle.h / iec104_quality.h 的纯函数模式）；mask=0 == 当前无报警，
 *   无 CLEAR 歧义；单行被环覆盖也不丢报警态（下一行照样带电平）——对「零漏报」更硬。
 *
 * ★阈值梯子四级、双掩码两级，差额由 bit24/bit25 补★
 *   电平 ≥1 → 置 event_warn 对应位；≥2 → 同时置 event_alarm 位；
 *   ≥3 → 另置 bit24；≥4 → 另置 bit25（两者都同时进两条掩码）。
 *   同一位布局：event_alarm 的位一定也在 event_warn 里（高一级必然先满足低一级）。
 *
 * ★梯子从上往下填、null 留给低档★（2026-08-07 用户定：danger > alarm > warn）
 *   一个点位的数不够四级时，先保 danger、再 alarm、最后 warn。所以
 *   oil_temp 写成 {warn:null, alarm:85, danger:95} 而不是 {85, 95, null}。
 *   理由：后者让这个量**永远到不了第 3 级**，bit24 对它形同不存在，严重度天花板
 *   被静默封死；前者只是把同一次越限报重一档。★越限本身两种写法都报得出来★，
 *   漏不掉，差的只是分级 —— 而"判重"和"判不出最高级"的代价完全不对等。
 *
 * ═══════════════════════════════════════════════════════════════════════════
 *  ★★★ 事件码注册表：单一真相源，只增不改、永不复用旧位（同 quality_mask 铁律）★★★
 * ═══════════════════════════════════════════════════════════════════════════
 *  cache_ring 是环，跨版本升级会留存旧行。若重排/复用位，新版二进制会用移位的位
 *  含义解旧行的掩码 —— 把一类报警误当另一类，静默错报/漏报。新位只能在预留区追加：
 *  旧行里新位恒为 0 = 「当时无此类报警」，偏保守侧。
 *
 *  分区（每区留预留位，未来同类报警在本区内追加）：
 *    bit 0..7   气体类
 *    bit 8..15  油 / 微水 / 温
 *    bit 16..23 电气量
 *    bit 24..31 跨类别的严重度旗子（24=到第 3 级、25=到第 4 级）+ 预留
 *
 * ★阈值来源★ 默认值取自前端 dga.js 的那套告警阈值（ALARM_RULES / GAS_LEVELS），
 *   其中一级(注意)的五种特征气体来自已标定的 NORMAL_BAND，其余为占位，**须现场按
 *   DL/T 722、GB/T 7252 标定**。可由 stack.json 的 alert_limits 覆盖（配置驱动，
 *   不重编即可重标定）。★不碰 config/dga_params.json★——那是诊断召回带，另一回事。
 */
#include <cstdint>
#include <algorithm>
#include <cmath>
#include <limits>
#include <string>
#include <vector>

namespace industrial {

// ── 32 位事件码注册表（下标即位号，★只增不改★）──────────────────────────────
enum AlertBit : uint32_t {
    // 气体类 bit 0..7
    ALERT_C2H2_DETECT   = 0,   // 乙炔检出（c2h2 > detect，电弧放电标记；presence，非阈值）
    ALERT_GAS_LIMIT     = 1,   // 特征气体越限（h2/ch4/c2h6/c2h4/c2h2 任一越阈；哪种看列值）
    ALERT_GAS_QUALITY   = 2,   // 特征气体质量掉（任一特征气体有值但质量非 GOOD = 传感器可疑）
    ALERT_TOTAL_HC      = 3,   // 总烃越限（派生 CH4+C2H6+C2H4+C2H2；组分不全则不判）
    ALERT_GAS_CONTENT   = 4,   // 含气量越限
    // ★2026-07-31 追加（用户指定）★ 一氧化碳/二氧化碳 —— 固体绝缘（纸）的指示气体
    ALERT_CO_LIMIT      = 5,   // CO 或 CO2 越限（哪一种看该行列值，同 GAS_LIMIT 的先例）
    ALERT_CELLULOSE     = 6,   // CO/CO2 比值越限 = 纤维素降解嫌疑（见 AlertLimits::co_over_co2）
    ALERT_TDCG          = 7,   // TDCG 越限（H2+CH4+C2H6+C2H4+C2H2+CO，★含 CO，不是总烃★）
    // ★气体区 0..7 已用满★，再加气体类报警只能去 24..31
    // 油 / 微水 / 温 bit 8..15
    ALERT_OIL_TEMP      = 8,   // 油温越限
    ALERT_OIL_LEVEL     = 9,   // 油位越限（<= 方向，低于阈为坏）
    ALERT_MICRO_WATER   = 10,  // 微水越限
    // 11..15 预留（油/微水/温）
    // 电气量 bit 16..23
    ALERT_CORE_CURRENT  = 16,  // 铁芯接地电流越限
    ALERT_CLAMP_CURRENT = 17,  // 夹件接地电流越限
    // 18..23 预留（电气量）
    // ── 跨类别的严重度标志 bit 24..31 ────────────────────────────────────
    // ★这两位不属于任何一个量，是"到了第 N 级"的旗子★：双掩码只能表达两级
    // （warn/alarm），而阈值梯子有四级。第 3、第 4 级各用一个独立位承载：
    // 任一关键量到达该级就置位，**同时进 warn 和 alarm 两条掩码**
    // （保持 alarm ⊆ warn 的不变量）。哪一种量到了，看该行列值。
    //
    // ★这两位钉的是"第几级"这个序数，不是某个中文名字★
    //   位的含义按 quality_mask 铁律只增不改，而级别的**叫法**是会变的：
    //   IEEE C57.104-91 管第 3 级叫"危险"，而手册 v2 那套四级
    //   （注意值1 / 注意值2 / 告警值 / 停运值）里第 3 级叫"告警值"、
    //   第 4 级才叫"停运值"。若把位锚在中文名上，将来换一套命名就会有人
    //   想"给停运级新开一位" —— 那就是复用/错位旧行的开始。
    //   常量名保留 DANGER/TRIP 只为可读，**语义以序数为准**。
    ALERT_KEYGAS_DANGER = 24,  // 到达阈值梯子的第 3 级
    ALERT_KEYGAS_TRIP   = 25,  // 到达阈值梯子的第 4 级（最高级；默认全未标定）
};

inline constexpr uint32_t alertMask(uint32_t bit) { return uint32_t(1) << bit; }

// ── 阈值方向 ────────────────────────────────────────────────────────────────
enum class AlertOp { GE, GT, LE };   // >=  /  >  /  <=（油位用 LE：越低越坏）

//: AlertOp → 配置里的写法。★与 parseAlertOp 成对，且**只能有这一份实现**★
//: 复制一份出去就是第二套方向映射，而两份一旦漂移，oil_level 的 LE 会被写成
//: GE —— 油位低到底也不报警，编译干净、往返测试也可能照过。
//: 放在这里而不是 config.cpp 的 static，是因为快照序列化也要用它。
inline const char* alertOpStr(AlertOp op) {
    switch (op) {
        case AlertOp::GE: return ">=";
        case AlertOp::GT: return ">";
        case AlertOp::LE: return "<=";
    }
    return ">=";
}

// 单条规则 = 一把四级的阈值梯子：warn→1、alarm→2、danger→3、trip→4。
// ★NaN = 该级未标定★ —— 不能用一个"很大的数"当哨兵：oil_level 是 LE 方向
// （越低越坏），"很大"在那边恒成立，会让油位永远处在最高级。NaN 与方向无关，
// 是唯一安全的"没有这一级"表示法。
//
// ★trip_v 必须排在最后★ 本结构体在 AlertLimits 里全部用**位置化**聚合初始化
// （`{100, 700, AlertOp::GT, 1800}`），往中间插一个成员会让每一行的实参整体
// 错位一格 —— 编译干净通过，阈值全错。加新级只能往尾部加。
//: 「这一级未标定」。★写成常量而不是让人现敲 NaN★ —— 位置化初始化里出现一个
//  裸 0 或裸 -1 的后果是无声的（0 在 GT 方向恒成立 = 永远最高级）。
inline constexpr double kNoLevel = std::numeric_limits<double>::quiet_NaN();

struct AlertRule {
    double  warn_v;
    double  alarm_v;
    AlertOp op;
    double  danger_v = kNoLevel;
    double  trip_v   = kNoLevel;
};

// 梯子是否单调（严重度递增方向与 op 一致）。NaN 级跳过，不参与比较。
// ★为什么要有它★ 四级 + 允许中间留空，把"顺序写反"的机会翻了一倍，而这个项目
// 已经吃过一次方向反了的亏（oil_level 的 LE）。写反的表现是**静默降级**：
// GT 方向若填成 warn=300 / alarm=150，值 200 只命中 warn 不命中 alarm，
// 屏幕上写"注意"而真实严重度是"告警"。解析时调它出声，不静默接受。
inline bool alertLadderMonotonic(const AlertRule& r) {
    double prev = std::numeric_limits<double>::quiet_NaN();
    for (double v : {r.warn_v, r.alarm_v, r.danger_v, r.trip_v}) {
        if (std::isnan(v)) continue;                       // 该级未标定，跳过
        if (!std::isnan(prev)) {
            // LE 方向（越低越坏）：更严重的一级，阈值必须**更小**
            if (r.op == AlertOp::LE) { if (v > prev) return false; }
            else                     { if (v < prev) return false; }
        }
        prev = v;
    }
    return true;
}

// 一个量的本轮取值：present=本轮采到、good=质量 GOOD。ok()=可参与阈值判定。
struct AlertSignal {
    double value = 0.0;
    bool   present = false;
    bool   good    = false;
    bool ok() const { return present && good; }
};

// 报警评估输入：五种特征气体 + 六个辅助量。缺失/坏质量由各 signal 的 present/good 承载。
struct AlertInputs {
    AlertSignal h2, ch4, c2h6, c2h4, c2h2;
    AlertSignal co, co2;          // 固体绝缘（纸）指示气体
    AlertSignal micro_water, gas_content, oil_temp, oil_level, core_current, clamp_current;
};

// 全套阈值。默认与前端 dga.js 的 ALARM_RULES / GAS_LEVELS 逐条对齐
// （`test_threshold_consistency.py` ⑤ 组钉着这一条）。
struct AlertLimits {
    // ══════════════════════════════════════════════════════════════════════
    // ★关键气体四级阈值 = IEEE Std C57.104-91「关键气体浓度限值(ppm)」★
    //   （用户 2026-07-31 指定：此前"正常/注意/异常/危险"没有精准数据来区分，
    //     现在按这张表判别。来源页同时给出 TPC 现行基准，未采用 —— TPC 表按
    //     电压等级分档而本系统不存电压等级，且★那两张表根本没有 CO2 列★
    //     ——它们的第七列是 TDCG 不是 CO2。）
    //
    //   状态     H2        CH4       C2H2*   C2H4     C2H6     CO        CO2
    //   （*C2H2 一列已不采用，见下方说明；其余六种仍按此表）
    //   正常     ≤100      ≤120      ≤35     ≤50      ≤65      ≤350      ≤2500
    //   须注意   101~700   121~400   36~50   51~100   66~100   351~570   2500~4000
    //   异常     701~1800  401~1000  51~80   101~200  101~150  571~1400  4001~10000
    //   危险     >1800     >1000     >80     >200     >150     >1400     >10000
    //
    //   ★方向一律 GT★：表里"正常"含边界值（正常 100 ⇒ ≤100 正常、101 起须注意）。
    //
    //   ★★★ 乙炔不用这张表，单独收紧到 0.3/1/2/5（2026-08-11 用户定）★★★
    //   曾经照搬 IEEE 1991 的 35/50/80，实测是错的：
    //     · 拿 2321 条真实标注数据验，放电类 772 条里 **388 条（50.3%）** 的乙炔
    //       落在 35 以下 → 这一项判"正常"。低能放电的乙炔中位数是 31.1，
    //       35 这条线正好从样本中间划过去。
    //     · IEEE 自己在 **C57.104-2019** 里废除了那张关键气体表，改成按 90/95
    //       分位的三档，密封式变压器的 C2H2 90 分位基准是 **< 1 ppm**。
    //       我们照搬的是它已经撤掉的旧值。
    //     · DL/T 722-2014 表 7(a)：乙炔注意值 **5 μL/L(220kV及以下) / 1(330kV及以上)**。
    //   演变：1/5/35（08-06）→ 手册 v2 110kV 档 1/2/3/5（08-07）→
    //         **0.3/1/2/5（08-11 用户定，现行）**
    //
    //   ★上三级来自手册，warn 这一级是本项目自己压的★ 分开记，别混成一句
    //   "按手册取的"：
    //     · alarm=1  手册注意值2；也是 DL/T 722-2014 对 330kV 及以上的注意值、
    //                IEEE C57.104-2019 密封式变压器 C2H2 的 90 分位
    //     · danger=2 手册告警值
    //     · trip=5   手册停运值。★全系统第一个标定出的第 4 级★
    //                这个 5 正好等于 DL/T 722 对 ≤220kV 的**注意值** ——
    //                手册是把国标那一个数当**顶格**、下面自己细分三级，方向是收紧。
    //     · warn=0.3 ★手册里没有这个数★（手册的注意值1 是 0.5）。
    //                见下面的实测表：0.3 是我们自己按"漏报优先"压出来的。
    //   ★乙炔是手册全表唯一**不随电压等级变化**的点位★ 三档同为 0.5/1.0/2/5。
    //   所以这里不存在"选哪一档"的问题 —— 2026-08-07 我把 ≤220kV 档误抄成
    //   1/2/3/5 并据此生效了 4 天（多松一档），08-11 对着 raw/ 原件订正。
    //
    //   ★全网按 110kV 一档选，voltage_kv 仍不参与选阈★ 见
    //   limit_policy.handbook_adoption：显示层今天读不到 per-device 阈值，
    //   按台分档会造出"采集器判了告警、屏幕上是绿的"这条无声通道。
    //   乙炔这一把梯子四级都比 110kV 档更严，逐级"永不放宽"合并后就是它自己。
    //
    //   ★召回由 warn 一个数决定★ alarm/danger/trip 只影响分级，不影响漏不漏。
    //   实测（2321 条真实标注数据：放电类 772 条、正常类 740 条，只看乙炔这一项）：
    //
    //        warn   放电漏           正常误报
    //        0      98  (12.7%)     58 (7.8%)
    //        0.3    116 (15.0%)     38 (5.1%)   ← ★现行★
    //        0.5    125 (16.2%)     32 (4.3%)   （手册最严档的注意值1）
    //        1      136 (17.6%)     26 (3.5%)   （手册 110kV 档，08-07~08-11 用过）
    //        2      152 (19.7%)     21 (2.8%)
    //
    //   ★天花板在 98 条★ 漏的那些里有 98 条**乙炔恰好等于 0.0**（局放样本 61%
    //   是 0），任何阈值都抓不到，只能靠氢气与三比值。所以 warn 再往下压收益
    //   迅速衰减：0.3→0 只多抓 18 条，误报却从 5.1% 涨到 7.8%，
    //   并让 76% 的放电样本挤进最高档 —— "报警"这一级就没了区分度。
    //   ★兜底仍在★：bit0 ALERT_C2H2_DETECT 判 c2h2 > c2h2_detect(默认 0)，
    //   所以 0<c2h2≤0.3 这一段"有乙炔但未越注意值"照样置注意位，看得见。
    //
    //   ★现场调整走 stack.json 的 alert_limits★（配置驱动，不重编）。
    //   这里的默认值只在配置里没写该项时兜底。
    // ══════════════════════════════════════════════════════════════════════
    // ★氢气 = 手册 v2 110kV 档 150/300/—/700 ∘ 逐级永不放宽★
    //   warn 保留既有的 100（IEEE C57.104-2019 90 分位，比手册的 150 严）。
    //   danger 原为 1800，手册这一级写 '—'；1800 高于 trip=700 会让梯子倒挂，
    //   按 limit_policy.ladder_monotonic 置空 —— ★一行覆盖都没丢★，
    //   700 先触发第 4 级，1800 那一档本来就够不着。
    // ══════════════════════════════════════════════════════════════════════
    // ★★★ 下面这些数字是**生成的**，不要在这里改 ★★★
    //   唯一编辑入口：standards/custom_limit_policy.json 的 own_limits，
    //   改完重新 cmake 构建，本头文件 + config/stack.json + edge_web 的
    //   dga.js 三处自动同步（scripts/gen_alert_limits.py）。
    //   在这里手改的后果：下一次构建覆盖掉，而且 CI 的 --check 会先红。
    //
    //   ★为什么 include 到 struct 内部★ 这样 alert_codes.h 保留全部说理
    //   （上面那几段"为什么乙炔不用 IEEE 表"是上下文，不是逐值注释），
    //   而每个点位的**数字与出处**跟着策略文件走。生成物里带 op 与四级值，
    //   都是具名成员定义，不是位置化初始化 —— 顺序变了也不会错位。
    // ══════════════════════════════════════════════════════════════════════
#include "alert_limits.gen.h"

};

// ── 名字 → 规则 的唯一一份映射 ───────────────────────────────────────────────
// ★为什么要有它★ 同一份点位名单原本在 config.cpp 里出现三次：解析的
// applyAlertRule 调用序列、"未识别的键"告警用的 known 集合、序列化的键值对表。
// 三份就意味着加一个点位要改三处，漏一处的表现各不相同：漏解析＝改了配置不生效；
// 漏 known＝拼错键名不再告警；漏序列化＝★保存一次配置就把它抹掉★。
// 现在三处都走这一份。加点位只需在下面这张表里加一行。
//
// 返回指针而不是引用：名字不认识时返回 nullptr，让调用方自己决定是告警还是报错，
// ★不许悄悄返回某个默认规则★ —— 那会让拼错的键改到别的点位上去。
inline AlertRule* alertRuleByName(AlertLimits& a, const std::string& n) {
    if (n == "h2")            return &a.h2;
    if (n == "ch4")           return &a.ch4;
    if (n == "c2h6")          return &a.c2h6;
    if (n == "c2h4")          return &a.c2h4;
    if (n == "c2h2")          return &a.c2h2;
    if (n == "co")            return &a.co;
    if (n == "co2")           return &a.co2;
    if (n == "tdcg")          return &a.tdcg;
    if (n == "total_hc")      return &a.total_hc;
    if (n == "co_over_co2")   return &a.co_over_co2;
    if (n == "gas_content")   return &a.gas_content;
    if (n == "micro_water")   return &a.micro_water;
    if (n == "oil_temp")      return &a.oil_temp;
    if (n == "oil_level")     return &a.oil_level;
    if (n == "core_current")  return &a.core_current;
    if (n == "clamp_current") return &a.clamp_current;
    return nullptr;
}
inline const AlertRule* alertRuleByName(const AlertLimits& a, const std::string& n) {
    return alertRuleByName(const_cast<AlertLimits&>(a), n);
}

//: 全部规则型点位的名字，顺序即序列化顺序。
//  ★c2h2_detect 不在里面★ 它是个标量阈值不是 AlertRule，单独序列化。
inline const std::vector<std::string>& alertRuleNames() {
    static const std::vector<std::string> kNames = {
        "h2", "ch4", "c2h6", "c2h4", "c2h2", "co", "co2", "tdcg", "total_hc",
        "co_over_co2", "gas_content", "micro_water", "oil_temp", "oil_level",
        "core_current", "clamp_current"};
    return kNames;
}

// ── 单量电平：0 正常 / 1 / 2 / 3 / 4（数字即"到了梯子的第几级"）────────────────
// 各级的叫法随标准而异，判据只认序数：
//   IEEE C57.104-91 ：正常 / 须注意 / 异常 / 危险            （第 4 级空着）
//   手册 v2 四级    ：正常 / 注意值1 / 注意值2 / 告警值 / 停运值
// ★未标定的级一律 NaN，跳过不判★ —— 所以现在（trip_v 全 NaN）任何数据都到不了
// 第 4 级，本函数对既有阈值的输出与三级时代逐位相同。
// 此前只有两级，是因为第三级"没有精准数据来区分"；现在有了。
// 忠实移植前端 severityOf 的「方向」与「无数据不表态」：
//   · signal 不 ok（缺失或质量非 GOOD）→ 返回 0（★绝不当正常置位；缺失另由 quality_mask 承载★）
//   · 按 op 方向逐级判，先判更严重的 alarm 级（LE 时 alarm 阈更低，先判天然正确）
inline int alertLevel(const AlertSignal& s, const AlertRule& r) {
    if (!s.ok()) return 0;
    auto hit = [&](double thr) {
        switch (r.op) {
            case AlertOp::GE: return s.value >= thr;
            case AlertOp::GT: return s.value >  thr;
            case AlertOp::LE: return s.value <= thr;
        }
        return false;
    };
    // 从最严重的一级往下判（LE 方向下高级别的阈值更低，这个顺序天然正确）
    // ★四级都可以是 NaN=未标定，包括 warn/alarm★（2026-08-07，用户定的填法）
    //   梯子**从上往下填，null 留给低档**：一个点位只标到两个数时，写成
    //   {warn:null, alarm:85, danger:95} 而不是 {warn:85, alarm:95, danger:null}。
    //   ★理由是"宁可判重不可判轻"★ —— 后者让这个量**永远到不了第 3 级**，
    //   `bit24` 对它而言不存在，严重度天花板被静默封死；前者只是把同一次越限
    //   报得更重一档。越限本身两种写法都报得出来，漏不掉，差的只是分级。
    if (!std::isnan(r.trip_v)   && hit(r.trip_v))   return 4;
    if (!std::isnan(r.danger_v) && hit(r.danger_v)) return 3;
    if (!std::isnan(r.alarm_v)  && hit(r.alarm_v))  return 2;
    if (!std::isnan(r.warn_v)   && hit(r.warn_v))   return 1;
    return 0;
}

struct AlertResult { uint32_t warn = 0, alarm = 0; };

inline void alertSet(AlertResult& res, uint32_t bit, int level) {
    if (level >= 1) res.warn  |= alertMask(bit);
    if (level >= 2) res.alarm |= alertMask(bit);
    // ★第 3、第 4 级各置一个跨类别的旗子★ 双掩码只有两级，装不下更高的档。
    // ★必须同时进两条掩码★，否则破坏 alarm ⊆ warn 这条全系统依赖的不变量
    // （alert_codes_test 第 9 组、ALERT_CODES.md、center_web/display.ts 都靠它）。
    //
    // ★★★ 这里必须是两个独立的 if，不许写成 else-if ★★★
    //   第 4 级同时也是"到达了第 3 级"，两位都要置。写成 else-if 的话，
    //   最严重的那档反而把第 3 级的旗子丢了 —— 中心侧按 bit24 筛"高危"时
    //   会**恰好漏掉最该看的那些行**。这是本改动里最容易埋进去的一条漏报。
    if (level >= 3) { res.warn  |= alertMask(ALERT_KEYGAS_DANGER);
                      res.alarm |= alertMask(ALERT_KEYGAS_DANGER); }
    if (level >= 4) { res.warn  |= alertMask(ALERT_KEYGAS_TRIP);
                      res.alarm |= alertMask(ALERT_KEYGAS_TRIP); }
}

// ── 评估器（纯函数）───────────────────────────────────────────────────────────
// in → {event_warn, event_alarm}。无状态：每轮独立算当前电平（存储模型见文件头）。
inline AlertResult evaluateAlerts(const AlertInputs& in, const AlertLimits& lim) {
    AlertResult res;

    // bit0 乙炔检出：presence（c2h2 > detect），仅 warn 级——检出本身即「注意」；
    //   c2h2 越阈值(>1/2/4) 另计入 GAS_LIMIT。二者独立：可检出未越阈，也可越阈。
    if (in.c2h2.ok() && in.c2h2.value > lim.c2h2_detect)
        res.warn |= alertMask(ALERT_C2H2_DETECT);

    // bit1 特征气体越限：五种气体取最高电平（哪一种由列值可查，此处只需一个快旗）
    int gl = 0;
    gl = std::max(gl, alertLevel(in.h2,   lim.h2));
    gl = std::max(gl, alertLevel(in.ch4,  lim.ch4));
    gl = std::max(gl, alertLevel(in.c2h6, lim.c2h6));
    gl = std::max(gl, alertLevel(in.c2h4, lim.c2h4));
    gl = std::max(gl, alertLevel(in.c2h2, lim.c2h2));
    alertSet(res, ALERT_GAS_LIMIT, gl);

    // bit2 特征气体质量掉：任一特征气体本轮**有值但质量非 GOOD**（传感器可疑 = 对该气体失明）。
    //   缺失（未采到）不算——那是「无数据」，由 quality_mask 承载，不构成报警。
    auto qbad = [](const AlertSignal& s) { return s.present && !s.good; };
    if (qbad(in.h2) || qbad(in.ch4) || qbad(in.c2h6) || qbad(in.c2h4) || qbad(in.c2h2))
        res.warn |= alertMask(ALERT_GAS_QUALITY);

    // bit3 总烃越限：派生量。★组分不全则不判★（宁可不判也不用不完整的和低估——
    //   缺哪种组分已由 GAS_LIMIT/质量位/缺失分别承载，此处不重复且不冒低估风险）。
    if (in.ch4.ok() && in.c2h6.ok() && in.c2h4.ok() && in.c2h2.ok()) {
        AlertSignal thc;
        thc.present = thc.good = true;
        thc.value = in.ch4.value + in.c2h6.value + in.c2h4.value + in.c2h2.value;
        alertSet(res, ALERT_TOTAL_HC, alertLevel(thc, lim.total_hc));
    }

    // bit5 CO/CO2 越限：两者取最高电平（哪一种由列值可查，同 GAS_LIMIT 的先例）
    {
        int cl = std::max(alertLevel(in.co, lim.co), alertLevel(in.co2, lim.co2));
        alertSet(res, ALERT_CO_LIMIT, cl);
    }

    // bit6 纤维素降解：CO/CO2 比值。★方向是 CO 除以 CO2，越大越坏★（见 AlertLimits）
    //   ★co2 为 0 时不表态，绝不当正常★ —— 除不出来就是判不了；
    //   而 co2==0 且 co>0 恰恰是算术上最坏的情形，给个绿色就是屏幕上的漏报。
    //   ★不设"绝对值很低时不判比值"的抑制门★ —— 各家资料都提醒低浓度下比值噪声大，
    //   但抑制就是漏报的来源。这里照判，由界面把 CO/CO2 的绝对值摆在旁边供人折价。
    if (in.co.ok() && in.co2.ok() && in.co2.value > 0.0) {
        AlertSignal r;
        r.present = r.good = true;
        r.value = in.co.value / in.co2.value;
        alertSet(res, ALERT_CELLULOSE, alertLevel(r, lim.co_over_co2));
    }

    // bit7 TDCG：★六种可燃气之和，含 CO，与 total_hc(四种烃) 是两个量★
    //   同 total_hc 的先例：★组分不全则不判★（缺一种就少算一截，会低估 = 漏报）。
    if (in.h2.ok() && in.ch4.ok() && in.c2h6.ok() && in.c2h4.ok()
        && in.c2h2.ok() && in.co.ok()) {
        AlertSignal t;
        t.present = t.good = true;
        t.value = in.h2.value + in.ch4.value + in.c2h6.value
                + in.c2h4.value + in.c2h2.value + in.co.value;
        alertSet(res, ALERT_TDCG, alertLevel(t, lim.tdcg));
    }

    // 辅助量：各自独立一位
    alertSet(res, ALERT_GAS_CONTENT,   alertLevel(in.gas_content,   lim.gas_content));
    alertSet(res, ALERT_OIL_TEMP,      alertLevel(in.oil_temp,      lim.oil_temp));
    alertSet(res, ALERT_OIL_LEVEL,     alertLevel(in.oil_level,     lim.oil_level));
    alertSet(res, ALERT_MICRO_WATER,   alertLevel(in.micro_water,   lim.micro_water));
    alertSet(res, ALERT_CORE_CURRENT,  alertLevel(in.core_current,  lim.core_current));
    alertSet(res, ALERT_CLAMP_CURRENT, alertLevel(in.clamp_current, lim.clamp_current));

    return res;
}

} // namespace industrial
