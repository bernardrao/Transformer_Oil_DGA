// test/iec104_quality_test.cpp
//
// IEC104 质量决策单元测试 —— 守住「断链/陈旧绝不当健康」这条漏报闸门。
//
// 被测的是纯函数 iec104DecideQuality / iec104FlagsToQuality（iec104_quality.h），
// 不碰真实 socket、不 sleep，可确定性运行。回归的核心断言：
//   · 链路已断（linkAlive=false）→ 即便有旧缓存也必须 BAD（不供旧 GOOD = 不伪造健康）
//   · 链路在、但该点本轮未刷新（ts < freshCutoff）→ 陈旧 = BAD
//   · 只有「活 + 命中 + 新鲜」才按 flags 判 GOOD/UNCERTAIN/BAD
//
// 编译（无任何采集器/网络依赖）：
//   g++-9 -std=c++17 -Iinclude test/iec104_quality_test.cpp -o /tmp/iec104_q_test
//   /tmp/iec104_q_test
// 或： cd build && make iec104_quality_test && ./iec104_quality_test

#include "iec104_quality.h"

#include <chrono>
#include <cstdio>

using namespace industrial;
using clk = std::chrono::steady_clock;

static int g_fail = 0;
#define CHECK(cond, msg) do { \
    if (cond) { printf("  ✓ %s\n", msg); } \
    else      { printf("  ✗ FAIL: %s  (%s:%d)\n", msg, __FILE__, __LINE__); ++g_fail; } \
} while (0)

int main() {
    printf("IEC104 质量决策测试\n");

    const auto cutoff = clk::now();                 // 新鲜度下限（上一轮 GI）
    const auto fresh  = cutoff + std::chrono::seconds(1);   // 本轮刷新过：ts >= cutoff
    const auto stale  = cutoff - std::chrono::seconds(1);   // 上上轮之前：ts < cutoff
    const uint8_t GOODF = 0x00, IV = 0x80, NT = 0x10;

    printf("\n[flags → Quality]\n");
    CHECK(iec104FlagsToQuality(GOODF)     == Quality::GOOD,      "0x00 → GOOD");
    CHECK(iec104FlagsToQuality(IV)        == Quality::BAD,       "IV(0x80) → BAD");
    CHECK(iec104FlagsToQuality(NT)        == Quality::UNCERTAIN, "NT(0x10) → UNCERTAIN");
    CHECK(iec104FlagsToQuality(IV | NT)   == Quality::BAD,       "IV+NT → BAD（无效优先）");

    printf("\n[正常：活 + 命中 + 新鲜 → 按 flags]\n");
    CHECK(iec104DecideQuality(true, GOODF, true, fresh, cutoff) == Quality::GOOD,
          "活+命中+新鲜+好位 → GOOD");
    CHECK(iec104DecideQuality(true, NT, true, fresh, cutoff) == Quality::UNCERTAIN,
          "活+命中+新鲜+NT → UNCERTAIN");
    CHECK(iec104DecideQuality(true, IV, true, fresh, cutoff) == Quality::BAD,
          "活+命中+新鲜+IV → BAD");
    CHECK(iec104DecideQuality(true, GOODF, true, cutoff, cutoff) == Quality::GOOD,
          "ts==cutoff 视为新鲜（一轮宽限的下边界）→ GOOD");

    printf("\n[★漏报闸门：断链 / 陈旧 一律 BAD★]\n");
    CHECK(iec104DecideQuality(true, GOODF, false, fresh, cutoff) == Quality::BAD,
          "断链(linkAlive=false)+旧值好位 → BAD（绝不供旧 GOOD）");
    CHECK(iec104DecideQuality(true, GOODF, true, stale, cutoff) == Quality::BAD,
          "链路在但本轮未刷新(ts<cutoff) → BAD（陈旧）");
    CHECK(iec104DecideQuality(false, GOODF, true, fresh, cutoff) == Quality::BAD,
          "未命中该点 → BAD");
    CHECK(iec104DecideQuality(false, GOODF, false, stale, cutoff) == Quality::BAD,
          "断链+未命中+陈旧 → BAD");

    printf("\n%s（失败 %d）\n", g_fail ? "有测试失败 ✗" : "全部通过 ✓", g_fail);
    return g_fail ? 1 : 0;
}
