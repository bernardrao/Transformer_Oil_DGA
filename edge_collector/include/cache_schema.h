#pragma once
/**
 * cache_schema.h — cache_ring 列的**核心种子 + 校验基线**
 *
 * ═══════════════════════════════════════════════════════════════════════════
 *  ★运行期的列权威是 meta.cache_columns，不是本文件★
 * ═══════════════════════════════════════════════════════════════════════════
 *
 * 列清单分三层（见 README/TODO 的“三階段”说明）：
 *   ① 核心量：本文件 CORE_POINTS，**编译期硬编码**。含五种特征气体，漏报判据
 *      依赖它们，恒有独立列、永不进 extra。
 *   ② 配置测点：现场**调试/配置阶段**在点表里设的点，首次启动（未锁定）时
 *      按 append-only 追加成列，冻结进 meta.cache_columns。
 *   ③ 后期新增：正式运行（已锁定 schema）后才冒出来的点，统一落 extra。
 *
 * 为什么权威在 meta 而不在本数组：冻结清单**随数据一起持久化**，任何版本的
 * 二进制都用“写这行时的同一份顺序”来解码 —— 跨版本/跨升级留存的未上送行不会
 * 被错位解码。**代价是纪律**：一旦 meta.cache_columns 存在，它就是唯一的
 * 编码/解码权威；CORE_POINTS 只用于 (a) 首次播种、(b) 加载时校验前缀。
 * 任何一处改从本数组重建运行清单，就又回到了 bit 错位漏报的老路。
 *
 * ───────────────────────────────────────────────────────────────────────────
 *  ★★★ CORE_POINTS 只能在末尾追加，永不重排、永不删除 ★★★
 * ───────────────────────────────────────────────────────────────────────────
 * 下标即 quality_mask 的 bit 位。已部署的库里，旧行的 mask 正是按这个顺序写的；
 * 重排就会把某个 GOOD 点的 bit 误当成 C2H2 的质量位（C2H2 是电弧放电判据），
 * 一条不可信的 C2H2 被中心当 GOOD 收 —— 静默漏报。追加则永远安全：旧 bit 含义
 * 不变，新 bit 在旧行上恒为 0、新列在旧行上恒为 NULL，合起来=“缺失”=偏保守侧。
 *
 * 单位(unit)不入表：每点单位恒定（h2 永远 ppm），边/中心共享隐式 点名→单位 表。
 */
#include <cstdint>
#include <string>
#include <vector>

namespace industrial {

// ── 编译期核心：五种特征气体（bit 0..4）必须在最前，召回逻辑依赖之 ──────────
inline constexpr const char* CORE_POINTS[] = {
    // bit 0..4  五种特征气体（漏报判据核心，位置固定）
    "h2", "ch4", "c2h6", "c2h4", "c2h2",
    // bit 5..9  其余气体
    "co", "co2", "total_hc", "o2", "n2",
    // bit 10..13 油/微水/含气
    "micro_water", "gas_content", "oil_temp", "oil_level",
    // bit 14..15 高频电气量
    "core_current", "clamp_current",
    // —— 核心量新增只能加在这一行下面 ——
    // bit 16..17 油温细分（参考界面「油温油位」页：顶层/底层分开显示，
    //            与既有 oil_temp 并存，oil_temp 仍是报警判据用的那一个）
    "oil_temp_top", "oil_temp_bottom",
    // bit 18..20 温湿度环境量（参考界面首页底栏）
    "winding_temp", "ambient_temp", "ambient_humidity",
    // bit 21..25 负荷量
    //   ★这一组是按常规变压器负荷监测推定的，不是从参考界面读出来的★
    //   ——「负荷」页没有截图。等拿到实际页面，缺的量（电压、无功、功率因数…）
    //   继续往下追加即可：append 永远安全，见文件头。多留的列恒为 NULL，
    //   SQLite 里不占空间、ClickHouse 里全 NULL 列压缩后近乎为零，
    //   所以**宁可多留，不可漏留** —— 漏留的代价是现场采到了却没地方放。
    "load_current_a", "load_current_b", "load_current_c",
    "load_active_power", "load_rate",
};
inline constexpr int CORE_N = sizeof(CORE_POINTS) / sizeof(CORE_POINTS[0]);

// quality_mask 上限：63 位有符号整数。核心 + 配置追加的总列数不得超过它，
// 运行期在 freeze 时检查（不再是 static_assert，因为总数是运行期才定的）。
inline constexpr int CACHE_MAX_COLS = 63;

// 五种特征气体，加载校验用：冻结清单的 bit 0..4 必须**正好**是它们。
inline constexpr const char* RECALL_GASES[] = { "h2", "ch4", "c2h6", "c2h4", "c2h2" };
inline constexpr int RECALL_GASES_N = 5;

// quality_mask 里 bit=1 的含义：该点**存在且质量为 GOOD**。
//   bit=0 有两种，靠 value 列区分（回读据此重建，绝不补 0）：
//     value NULL → 该点这轮没采到（缺失）；  value 非 NULL → 有值但质量非 GOOD。
inline constexpr int64_t qualityBit(int idx) { return int64_t(1) << idx; }

// 核心量作为播种/校验基线的 vector 形式
inline std::vector<std::string> coreColumns() {
    return std::vector<std::string>(CORE_POINTS, CORE_POINTS + CORE_N);
}

// schema 版本：写进 meta。目前的演进都靠“末尾追加 + ALTER ADD COLUMN”无损完成。
//   1 = 旧 JSON blob；2 = 多列（各点一 REAL 列 + quality_mask + extra）；
//   3 = 加 event_warn/event_alarm 两列（装置级报警双掩码，见 alert_codes.h）。
//       老库 ALTER 补两列，旧行为 NULL；中心按 0（无报警）处理——升级前本就无报警可漏。
//   4 = 核心量追加 10 个「预留位」：顶/底层油温、绕组温度、环境温湿度、负荷五量。
//       现场没接这些传感器时值恒为 NULL —— ★这是刻意的★，见下。
inline constexpr int CACHE_SCHEMA_VERSION = 4;

// ═══════════════════════════════════════════════════════════════════════════
//  ★为什么「没数据的点」也要占一个核心位★（v4 的设计前提）
// ═══════════════════════════════════════════════════════════════════════════
// 三层列模型里，只有 ① 核心量是**每个盒子无条件都有的列**：
//   · ② 配置测点只在该盒子的点表里配了、且 schema 尚未锁定时才会成列；
//   · 已锁定的盒子上新冒出来的点一律落 extra，**没有独立列**。
// 所以"留个位置、没数据置 NULL"这个要求，只有放进 ① 才成立。
//
// 代价是这些点变成"全网所有盒子都有的列"，哪怕现场压根没装绕组温度传感器。
// 这个代价是可接受的：NULL 的 REAL 列在 SQLite 里不占行空间，
// 在 ClickHouse 里全 NULL 列压缩后近乎为零。
//
// ★升级路径已验证★（data_cache.cpp ensureRingSchema_locked）：
//   已部署盒子的冻结清单短于 CORE_POINTS 时，第 3 步只校验 bit 0..4 五种气体，
//   随后 `if (!inCols(...)) cols_.push_back(...)` 把缺的核心量**补到清单末尾**，
//   第 6 步 ALTER TABLE ADD COLUMN 建出真实列，第 7 步写回 meta。
//   既不会拒绝启动，新列也不会静默丢失。
//
// ★但由此产生一条纪律：CORE_POINTS 的下标 ≠ 该盒子上的 bit 位★
//   如果某盒子在升级前已按 ② 追加过配置测点，新核心量会排在那些点**后面**，
//   bit 位比全新盒子上的大。这没问题（解码权威始终是该盒子自己的 meta），
//   但任何"核心量 X 固定在 bit N"的硬编码都会错。全仓目前只有 bit 0..4 的
//   五种特征气体做了这种假设，并已由 RECALL_GASES 显式守卫。★别再新增第二处★

} // namespace industrial
