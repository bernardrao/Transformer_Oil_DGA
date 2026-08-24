#pragma once
/**
 * dga_throttle.h — readings 落库节流决策（纯函数，无 I/O / 无 sleep，可确定性单测）
 *
 * 背景：readings 设计是 15 分钟稀疏采样，实际被每 5s 采集淹没成 180×。直接按定时器
 * 节流会漏报（15 分钟窗口内的突变进不了库、诊断看不到）。这里做**事件感知节流**：
 * 平稳期 15 分钟心跳一行，异动（乙炔出现 / 气体越 deadband）当拍即写。
 *
 * ★召回安全的结构性保证★ 首条与心跳在事件函数**之前**直接 return——即便事件判定
 * 有 bug，心跳(≤15min)仍会落行，最坏只是延迟，绝不会无限不写（=漏报）。事件判定只
 * 负责"更早写"，不负责"是否写得成"。deadband 参照的是**上次已写入**那行（调用方保证），
 * 故累积漂移超过 deadband 也会触发，而非逐样本比较漏掉缓变。
 */
#include <cmath>

namespace industrial {

// 五种特征气体快照（ppm）。节流只看这五个（诊断判据气体）。
struct DgaGasSnapshot {
    double h2 = 0, ch4 = 0, c2h6 = 0, c2h4 = 0, c2h2 = 0;
};

// 默认节流参数（召回不依赖其精确值——心跳兜底；可后续挪入配置）。
constexpr double DGA_HEARTBEAT_SEC = 900.0;  // 15 分钟基线心跳
constexpr double DGA_REL_TOL       = 0.05;   // 任一气体相对变化 > 5%
constexpr double DGA_ABS_TOL       = 2.0;    // 或绝对变化 > 2 ppm
constexpr double DGA_C2H2_DETECT   = 0.0;    // 乙炔检出阈（与 dga_params.c2h2_detect 一致）

// 仅判「事件触发」：乙炔从检不出→检出，或任一气体越 deadband。
// 不含心跳/首条——那两条由 dgaShouldWrite 在调用本函数之前独立保证。
inline bool dgaGasEventTrigger(const DgaGasSnapshot& cur, const DgaGasSnapshot& last,
                               double rel_tol = DGA_REL_TOL,
                               double abs_tol = DGA_ABS_TOL,
                               double c2h2_detect = DGA_C2H2_DETECT) {
    if (last.c2h2 <= c2h2_detect && cur.c2h2 > c2h2_detect) return true;  // 放电强指纹
    auto moved = [&](double c, double l) {
        double d = std::fabs(c - l);
        return d > abs_tol || d > rel_tol * std::fabs(l);
    };
    return moved(cur.h2,   last.h2)
        || moved(cur.ch4,  last.ch4)
        || moved(cur.c2h6, last.c2h6)
        || moved(cur.c2h4, last.c2h4)
        || moved(cur.c2h2, last.c2h2);
}

/**
 * 是否要把这条（已过召回检查的）读数落 readings。★fail-open★
 * @param has_last          是否有「上次已写入」参照（false=首条，必写）
 * @param secs_since_write  距上次写入的秒数
 * @param heartbeat_sec     心跳周期
 * @param cur/last          当前 / 上次已写入 的气体快照
 */
inline bool dgaShouldWrite(bool has_last, double secs_since_write, double heartbeat_sec,
                           const DgaGasSnapshot& cur, const DgaGasSnapshot& last,
                           double rel_tol = DGA_REL_TOL,
                           double abs_tol = DGA_ABS_TOL,
                           double c2h2_detect = DGA_C2H2_DETECT) {
    if (!has_last)                        return true;   // 首条：无从比较 → 写
    if (secs_since_write >= heartbeat_sec) return true;  // 心跳：无条件（bug 也压不住）
    return dgaGasEventTrigger(cur, last, rel_tol, abs_tol, c2h2_detect);
}

} // namespace industrial
