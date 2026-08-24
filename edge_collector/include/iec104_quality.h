#pragma once
/**
 * iec104_quality.h — IEC104 质量决策（纯函数，无 socket / 无 sleep，可确定性单测）
 *
 * ★为什么单独抽出来★ 断链后 readAll() 若继续拿旧缓存当 GOOD 返回，就是「稳定伪造
 * 健康数据」= 漏报（详见 iec104_collector.cpp readAll 注释）。质量决策是这条漏报通道
 * 的闸门，抽成纯函数后可脱离真实 socket / 定时器做确定性回归（test/iec104_quality_test.cpp）。
 */
#include "types.h"
#include <chrono>
#include <cstdint>

namespace industrial {

// IEC104 质量描述符 → Quality：IV(0x80)无效→BAD；NT(0x10)非当前→UNCERTAIN；否则 GOOD。
inline Quality iec104FlagsToQuality(uint8_t flags) {
    if (flags & 0x80) return Quality::BAD;
    if (flags & 0x10) return Quality::UNCERTAIN;
    return Quality::GOOD;
}

/**
 * 只有同时满足「链路存活 + 有该点缓存 + 本轮刷新过」才按 flags 判质量，否则一律 BAD。
 * 绝不因为拿得到旧值就给 GOOD —— 那是把过时/离线数据当健康上报，等于漏报。
 *
 * @param hit         cache_ 是否命中该 IOA
 * @param flags       命中时的质量描述符
 * @param linkAlive   recvLoop 是否还活着（断链/发送失败即 false）
 * @param ts          该缓存条目最后一次被收到的时刻（steady_clock）
 * @param freshCutoff 新鲜度下限：上一轮 GI 时刻（→ 给一轮宽限，避免响应恰落在读窗后抖动）
 */
inline Quality iec104DecideQuality(bool hit, uint8_t flags, bool linkAlive,
        std::chrono::steady_clock::time_point ts,
        std::chrono::steady_clock::time_point freshCutoff) {
    if (!linkAlive)        return Quality::BAD;   // 链路已死：绝不供旧值当健康
    if (!hit)              return Quality::BAD;   // 无此点数据
    if (ts < freshCutoff)  return Quality::BAD;   // 本轮（含一轮宽限）未刷新 = 陈旧
    return iec104FlagsToQuality(flags);           // 真正新鲜 → 才按 flags 判
}

} // namespace industrial
