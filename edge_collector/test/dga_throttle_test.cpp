// test/dga_throttle_test.cpp
//
// readings 事件感知节流的决策单元测试 —— 守住「节流不得漏报」。
// 被测纯函数 dgaShouldWrite / dgaGasEventTrigger（dga_throttle.h），无 I/O、无 sleep。
//
// 核心断言（★=召回关键）：
//   ★ 首条(无参照) → 必写；   ★ 心跳到点 → 必写（即便无变化）；
//   ★ 乙炔从检不出→检出 → 必写；  任一气体越 deadband → 写；  平稳且心跳未到 → 不写。
//
// 编译： g++-9 -std=c++17 -Iinclude test/dga_throttle_test.cpp -o /tmp/dga_thr_test
//        /tmp/dga_thr_test
// 或： cd build && make dga_throttle_test && ./dga_throttle_test

#include "dga_throttle.h"
#include <cstdio>

using namespace industrial;

static int g_fail = 0;
#define CHECK(cond, msg) do { \
    if (cond) { printf("  ✓ %s\n", msg); } \
    else      { printf("  ✗ FAIL: %s  (%s:%d)\n", msg, __FILE__, __LINE__); ++g_fail; } \
} while (0)

int main() {
    printf("readings 节流决策测试\n");
    const double HB = DGA_HEARTBEAT_SEC;   // 900
    // 一个"平稳基线"快照
    DgaGasSnapshot base{ 50, 60, 30, 20, 0 };   // h2,ch4,c2h6,c2h4,c2h2

    printf("\n[★ fail-open：首条 / 心跳 无条件写]\n");
    CHECK(dgaShouldWrite(false, 0,   HB, base, {})   == true, "首条(has_last=false) → 写");
    CHECK(dgaShouldWrite(false, 0,   HB, {},   {})   == true, "首条即便全 0 → 写");
    CHECK(dgaShouldWrite(true,  HB,  HB, base, base) == true, "心跳到点(secs==HB)+无变化 → 写");
    CHECK(dgaShouldWrite(true,  HB+1,HB, base, base) == true, "超过心跳+无变化 → 写");

    printf("\n[平稳期：心跳未到 + 无显著变化 → 不写]\n");
    CHECK(dgaShouldWrite(true, 10, HB, base, base) == false, "完全无变化 → 不写");
    DgaGasSnapshot tiny = base; tiny.h2 = 50.5;   // +0.5ppm，<2ppm 且 <5%
    CHECK(dgaShouldWrite(true, 10, HB, tiny, base) == false, "微变(+0.5ppm)在 deadband 内 → 不写");

    printf("\n[★ 乙炔从检不出 → 检出：立即写]\n");
    DgaGasSnapshot c2h2app = base; c2h2app.c2h2 = 0.3;   // 0 → 0.3
    CHECK(dgaShouldWrite(true, 10, HB, c2h2app, base) == true, "c2h2 0→0.3 → 写(放电指纹)");
    CHECK(dgaGasEventTrigger(c2h2app, base) == true, "事件函数:乙炔出现 → true");

    printf("\n[任一气体越 deadband → 写]\n");
    DgaGasSnapshot jumpAbs = base; jumpAbs.ch4 = 63;      // +3ppm > 2ppm
    CHECK(dgaShouldWrite(true, 10, HB, jumpAbs, base) == true, "ch4 +3ppm(>abs 2) → 写");
    DgaGasSnapshot jumpRel = base; jumpRel.c2h4 = 21.1;   // +1.1/20 = 5.5% > 5%
    CHECK(dgaShouldWrite(true, 10, HB, jumpRel, base) == true, "c2h4 +5.5%(>rel 5%) → 写");
    DgaGasSnapshot small = base; small.c2h4 = 20.5;       // +0.5/20=2.5%<5% 且 <2ppm
    CHECK(dgaShouldWrite(true, 10, HB, small, base) == false, "c2h4 +2.5% 且 <2ppm → 不写");

    printf("\n[deadband 参照的是上次**写入**：累积漂移也能触发]\n");
    // 每步 +1ppm(<2) 单看不触发，但相对"上次写入 base=50"累积到 +3 就触发
    DgaGasSnapshot drift = base; drift.h2 = 53;           // 相对 base 已 +3ppm
    CHECK(dgaShouldWrite(true, 10, HB, drift, base) == true, "相对上次写入累计 +3ppm → 写");

    printf("\n%s（失败 %d）\n", g_fail ? "有测试失败 ✗" : "全部通过 ✓", g_fail);
    return g_fail ? 1 : 0;
}
