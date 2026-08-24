// alert_codes_test.cpp — evaluateAlerts 纯函数回归（无 socket / 无 DB）
// 编译：见 CMakeLists.txt 的 alert_codes_test 目标（make alert_codes_test）
#include "alert_codes.h"
#include <cstdio>
#include <cstdint>

using namespace industrial;

static int fails = 0;
#define CHECK(cond) do { if (!(cond)) { \
    std::printf("  FAIL[%d]: %s\n", __LINE__, #cond); ++fails; } } while (0)

// 便捷：构造一个 ok 的信号 / 一个坏质量信号 / 一个缺失信号
static AlertSignal good(double v) { AlertSignal s; s.value = v; s.present = true; s.good = true;  return s; }
static AlertSignal bad(double v)  { AlertSignal s; s.value = v; s.present = true; s.good = false; return s; }
static AlertSignal miss()         { return AlertSignal{}; }   // present=false

static bool warnHas(const AlertResult& r, uint32_t bit)  { return r.warn  & alertMask(bit); }
static bool alarmHas(const AlertResult& r, uint32_t bit) { return r.alarm & alertMask(bit); }

int main() {
    const AlertLimits L;   // 前端默认阈值

    // 1) 全部正常（低于一级阈）→ 零掩码
    {
        AlertInputs in;
        in.h2 = good(10); in.ch4 = good(10); in.c2h6 = good(10);
        in.c2h4 = good(10); in.c2h2 = good(0);
        auto r = evaluateAlerts(in, L);
        CHECK(r.warn == 0);
        CHECK(r.alarm == 0);
    }

    // 2) ★检出位与越限位是两回事★ 0.2 ppm：有乙炔（bit0 置位），
    //    但未越 c2h2 的注意值 0.3（bit1 不置）。这一段正是 detect 兜底的价值 ——
    //    没有 bit0 的话，0<c2h2≤0.3 这一档在屏幕上与"完全没有乙炔"一模一样。
    {
        AlertInputs in;
        in.h2 = good(10); in.ch4 = good(10); in.c2h6 = good(10);
        //   ★2026-08-11 warn 由 1 收到 0.3，这个取样点必须跟着往下挪★
        //   原来用的 0.5 现在已经越过注意值了，留着就变成在验"越限"而不是
        //   在验"未越限时 bit0 兜底" —— 断言还在，验的东西悄悄换了。
        in.c2h4 = good(10); in.c2h2 = good(0.2);
        auto r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_C2H2_DETECT));
        CHECK(!alarmHas(r, ALERT_C2H2_DETECT));   // ★检出位永远不进 alarm★
        CHECK(!warnHas(r, ALERT_GAS_LIMIT));      // 0.2 ≤ warn(0.3)，未越注意值
    }

    // 3) ★乙炔四级：0.3 / 1 / 2 / 5（2026-08-11 定稿，见 alert_codes.h 的长注释）★
    //    原来照搬 IEEE C57.104-1991 的 35/50/80，实测在 2321 条真实数据上会让
    //    **50.3% 的放电样本**在这一项判"正常"；IEEE 自己在 2019 版已废除该表。
    //    上三级 1/2/5 取自手册 v2 的 330~750kV 档；warn=0.3 手册里没有这个数，
    //    是本项目按实测压的（1→0.3：放电漏 136→116 条，正常误报 3.5%→5.1%）。
    //    这一组钉四个电平各一个代表值 —— ★阈值一动就会在这里当场失败★。
    {
        AlertInputs in;
        in.h2 = good(10); in.ch4 = good(10); in.c2h6 = good(10);
        in.c2h4 = good(10); in.c2h2 = good(0.0);   // 恰好 0：GT 方向下不越阈
        auto r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_C2H2_DETECT));     // 0 不算检出
        CHECK(!warnHas(r, ALERT_GAS_LIMIT));       // 电平 0

        // ★2026-08-11 起乙炔梯子是 0.3/1/2/5（08-07~08-11 是 1/2/3/5）★
        // 全系统第一个四级都标定过的点位 —— 下面四档一档不落地走一遍。
        in.c2h2 = good(0.5);                       // 注意（>0.3，≤1）
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_C2H2_DETECT));      // ★检出兜底仍在★
        CHECK(warnHas(r, ALERT_GAS_LIMIT) && !alarmHas(r, ALERT_GAS_LIMIT));

        in.c2h2 = good(1.5);                       // 告警（>1，≤2）
        r = evaluateAlerts(in, L);
        CHECK(alarmHas(r, ALERT_GAS_LIMIT));
        CHECK(!warnHas(r, ALERT_KEYGAS_DANGER));   // 还没到三级

        in.c2h2 = good(3);                         // 报警（>2，≤5）
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_KEYGAS_DANGER));
        CHECK(alarmHas(r, ALERT_KEYGAS_DANGER));   // ★必须同时进两条掩码★
        CHECK(!warnHas(r, ALERT_KEYGAS_TRIP));     // 还没到四级

        in.c2h2 = good(10);                        // 停运（>5）★现网第一个可达的第 4 级★
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_KEYGAS_TRIP) && alarmHas(r, ALERT_KEYGAS_TRIP));
        CHECK(warnHas(r, ALERT_KEYGAS_DANGER));    // ★第 4 级 ⇒ 第 3 级仍置位★
    }

    // 4) ★氢气四级★（手册 v2 110kV 档 ∘ 永不放宽 = 100/300/**空**/700）
    //   danger 这一格是**故意空着的**：手册在这一级写 '—'，而既有的 1800 高于
    //   trip=700，留着会让梯子倒挂。空掉之后 700 先触发第 4 级 ——
    //   ★这一组要钉的就是"空掉一级不等于少一级覆盖"★：701 照样置 bit24。
    {
        AlertInputs in;
        in.ch4 = good(10); in.c2h6 = good(10); in.c2h4 = good(10); in.c2h2 = good(0);

        in.h2 = good(100);                       // GT：正好等于上限仍是正常
        auto r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_GAS_LIMIT));
        CHECK(!warnHas(r, ALERT_C2H2_DETECT));   // c2h2=0 未检出

        in.h2 = good(250);                       // 注意（>100，≤300）
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_GAS_LIMIT));
        CHECK(!alarmHas(r, ALERT_GAS_LIMIT));

        in.h2 = good(400);                       // 告警（>300，≤700）
        r = evaluateAlerts(in, L);
        CHECK(alarmHas(r, ALERT_GAS_LIMIT));
        CHECK(!warnHas(r, ALERT_KEYGAS_DANGER)); // 第 3 级空着 → 这一段最高就是第 2 级

        in.h2 = good(701);                       // 停运（>700）★直接跳到第 4 级★
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_KEYGAS_TRIP) && alarmHas(r, ALERT_KEYGAS_TRIP));
        // ★第 3 级空着，但第 4 级仍然要把 bit24 一起置上★ ——
        // 中心侧按 bit24 筛高危，丢了它就恰好漏掉最该看的那些行。
        CHECK(warnHas(r, ALERT_KEYGAS_DANGER) && alarmHas(r, ALERT_KEYGAS_DANGER));

        in.h2 = good(1801);                      // 原来的 danger 阈；现在同属第 4 级
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_KEYGAS_DANGER) && alarmHas(r, ALERT_KEYGAS_DANGER));
        CHECK(warnHas(r, ALERT_KEYGAS_TRIP));    // ★覆盖没丢，只是升了一级★
    }

    // 5) ★召回安全：缺失/坏质量绝不当正常，也绝不误置越限★
    {
        AlertInputs in;
        in.h2 = miss(); in.ch4 = miss(); in.c2h6 = miss();
        in.c2h4 = miss(); in.c2h2 = miss();
        auto r = evaluateAlerts(in, L);
        CHECK(r.warn == 0 && r.alarm == 0);     // 全缺 → 无报警（缺失由 quality_mask 承载）

        // 有值但坏质量：不进阈值判定，但置「质量掉」位
        in.h2 = bad(9999);                       // 极大但质量坏 → 不得触发 GAS_LIMIT
        auto r2 = evaluateAlerts(in, L);
        CHECK(!warnHas(r2, ALERT_GAS_LIMIT));
        CHECK(!alarmHas(r2, ALERT_GAS_LIMIT));
        CHECK(warnHas(r2, ALERT_GAS_QUALITY));   // 传感器可疑 → 报
    }

    // 6) 油位 LE 方向：低于阈为坏。★2026-08-07 起梯子从上往下填★
    //    {warn:null, alarm:10, danger:5} —— 12 正常 / 8 告警(<=10) / 3 报警(<=5)。
    //    ★油位没有"注意"级是有意的★：这个量只有两个标定数，按 danger>alarm>warn
    //    的顺序放在高两档。同一次越限照样报，只是分级上移一档，而最高级可达
    //    （原来 {10,5,null} 时油位见底也只能到"告警"，bit24 对它形同不存在）。
    {
        AlertInputs in; in.oil_level = good(12);
        CHECK(evaluateAlerts(in, L).warn == 0);
        in.oil_level = good(8);
        auto r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_OIL_LEVEL));     // 电平≥1 → warn 位照置
        CHECK(alarmHas(r, ALERT_OIL_LEVEL));    // ★现在是第 2 级★
        CHECK(!warnHas(r, ALERT_KEYGAS_DANGER));
        in.oil_level = good(3);
        r = evaluateAlerts(in, L);
        CHECK(alarmHas(r, ALERT_OIL_LEVEL));
        CHECK(warnHas(r, ALERT_KEYGAS_DANGER)   // ★第 3 级，油位终于够得着最高档★
              && alarmHas(r, ALERT_KEYGAS_DANGER));
    }

    // 7) 总烃派生：组分齐→按和判；缺一组分→不判（不低估）
    {
        AlertInputs in;
        in.h2 = good(1);
        in.ch4 = good(60); in.c2h6 = good(60); in.c2h4 = good(60); in.c2h2 = good(0);
        // 和=180 >=150(warn) 但 <300(alarm)
        auto r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_TOTAL_HC));
        CHECK(!alarmHas(r, ALERT_TOTAL_HC));
        // 缺 c2h4 → 总烃不判（即便其余很大）
        in.c2h4 = miss();
        r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_TOTAL_HC));
    }

    // 8) 辅助量各自独立。★梯子从上往下填之后★油温是 {null, 85, 95}：
    //    90→告警(第2级)、100→报警(第3级，置 bit24)；铁芯 {null,100,300}，500→报警。
    {
        AlertInputs in;
        in.oil_temp = good(90);
        CHECK(alarmHas(evaluateAlerts(in, L), ALERT_OIL_TEMP));
        CHECK(!warnHas(evaluateAlerts(in, L), ALERT_KEYGAS_DANGER));
        in.oil_temp = good(100);
        CHECK(alarmHas(evaluateAlerts(in, L), ALERT_OIL_TEMP));
        CHECK(warnHas(evaluateAlerts(in, L), ALERT_KEYGAS_DANGER));

        AlertInputs in2; in2.core_current = good(500);
        auto r = evaluateAlerts(in2, L);
        CHECK(warnHas(r, ALERT_CORE_CURRENT));
        CHECK(alarmHas(r, ALERT_CORE_CURRENT));
        CHECK(warnHas(r, ALERT_KEYGAS_DANGER));   // 500 > 300 = 第 3 级
    }

    // 9) alarm 位必是 warn 子集（同一位布局）——多量混合抽检
    {
        AlertInputs in;
        in.h2 = good(250); in.ch4 = good(10); in.c2h6 = good(10);
        in.c2h4 = good(10); in.c2h2 = good(3);
        in.oil_temp = good(100); in.core_current = good(500);
        auto r = evaluateAlerts(in, L);
        CHECK((r.alarm & ~r.warn) == 0);   // 每个 alarm 位都在 warn 里
    }

    // ══ CO / CO2（2026-07-31 追加）═══════════════════════════════════════════

    // 10) CO / CO2 四级（IEEE）：CO 350/570/1400、CO2 2500/4000/10000，共用 bit5
    {
        AlertInputs in;
        in.co = good(350); in.co2 = good(2500);       // GT：正好等于上限仍是正常
        auto r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_CO_LIMIT));

        in.co = good(351);
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_CO_LIMIT) && !alarmHas(r, ALERT_CO_LIMIT));

        in.co = good(571);
        r = evaluateAlerts(in, L);
        CHECK(alarmHas(r, ALERT_CO_LIMIT));
        CHECK(!warnHas(r, ALERT_KEYGAS_DANGER));

        in.co = good(1401);                           // 危险
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_KEYGAS_DANGER) && alarmHas(r, ALERT_KEYGAS_DANGER));

        in.co = good(10); in.co2 = good(4001);        // 只有 CO2 到异常也要置位
        r = evaluateAlerts(in, L);
        CHECK(alarmHas(r, ALERT_CO_LIMIT));
    }

    // 10b) ★TDCG 不是总烃★ TDCG = H2+CH4+C2H6+C2H4+C2H2+CO（六种可燃气，含 CO）
    //      拿四种烃之和去比 720 会系统性低估 —— 这一组就是钉住"含 CO"这件事：
    //      四种烃之和只有 100，加上 CO 700 才越过 720。
    {
        AlertInputs in;
        in.h2 = good(10); in.ch4 = good(30); in.c2h6 = good(30);
        in.c2h4 = good(20); in.c2h2 = good(10);       // 四烃和=90，六气和(不含CO)=100
        in.co = good(600);                            // 合计 700 ≤720 → 正常
        auto r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_TDCG));

        in.co = good(700);                            // 合计 800 >720 → 须注意
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_TDCG) && !alarmHas(r, ALERT_TDCG));

        in.co = good(1300);                           // 合计 1400 —— CO 自己也异常了
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_TDCG));

        // ★组分不全则不判★ 缺一种就少算一截 = 低估 = 漏报，宁可不判
        in.co = miss();
        r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_TDCG));
        in.co = bad(1300);                            // 质量非 GOOD 同理
        r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_TDCG));
    }

    // 10c) ★未标定的级不会被误当成 0 或极大值★
    //   现网每个点位的 danger 都填上了（2026-08-07 起从上往下填），所以拿
    //   **trip** 来验这条：它是现在唯一全部未标定的一级。
    {
        AlertLimits N;                  // 全部 trip_v = NaN
        AlertInputs in;
        in.oil_temp = good(1e9);        // 油温离谱地高，但它没有第 4 级
        auto r = evaluateAlerts(in, N);
        CHECK(alarmHas(r, ALERT_OIL_TEMP));
        CHECK(warnHas(r, ALERT_KEYGAS_DANGER));    // 第 3 级到了
        CHECK(!warnHas(r, ALERT_KEYGAS_TRIP));     // ★第 4 级未标定 → 绝不置★
        // oil_level 是 LE 方向：若拿"极大值"当未标定哨兵，油位**任何**值都会
        // 踩中最高级。NaN 与方向无关，这就是唯一安全的表示法。
        AlertInputs in2;
        in2.oil_level = good(50);       // 正常油位
        r = evaluateAlerts(in2, N);
        CHECK(!warnHas(r, ALERT_OIL_LEVEL));
        CHECK(!warnHas(r, ALERT_KEYGAS_DANGER));
        CHECK(!warnHas(r, ALERT_KEYGAS_TRIP));
    }

    // 11) ★CO/CO2 比值的方向★ —— 分子是 CO，越大越坏。
    //     ★这一条就是防"写成 CO2/CO"的★：下面这组数据在写反时会得到
    //     完全相反的结论（CO/CO2=0.5 告警 ↔ CO2/CO=2 也告警但语义相反），
    //     所以同时钉住"高比值告警"和"低比值不报"两侧。
    {
        AlertInputs in;
        in.co = good(100); in.co2 = good(2000);       // 0.05 —— 正常
        auto r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_CELLULOSE));

        // ★比值也按"从上往下填"：{null, 0.10, 0.33}★ 所以 0.15 是第 2 级不是第 1 级
        in.co = good(300);                            // 0.15 > 0.10 —— 第 2 级
        r = evaluateAlerts(in, L);
        CHECK(warnHas(r, ALERT_CELLULOSE) && alarmHas(r, ALERT_CELLULOSE));
        CHECK(!warnHas(r, ALERT_KEYGAS_DANGER));

        in.co = good(800);                            // 0.40 > 0.33 —— 第 3 级
        r = evaluateAlerts(in, L);
        CHECK(alarmHas(r, ALERT_CELLULOSE));
        CHECK(warnHas(r, ALERT_KEYGAS_DANGER) && alarmHas(r, ALERT_KEYGAS_DANGER));

        // ★方向断言★：CO 远小于 CO2（比值极小）必须**不报**。
        // 若有人把分子分母写反，这里的 CO2/CO = 100 会踩到 0.33 的告警阈。
        in.co = good(20); in.co2 = good(2000);        // CO/CO2 = 0.01
        r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_CELLULOSE));
    }

    // 12) ★比值的退化情形一律不表态，绝不当正常★
    {
        AlertInputs in;
        in.co = good(500); in.co2 = good(0);          // 除零：算术上最坏，但判不了
        auto r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_CELLULOSE));
        CHECK(!alarmHas(r, ALERT_CELLULOSE));

        in.co = good(500); in.co2 = miss();           // CO2 没采到
        r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_CELLULOSE));

        in.co = good(500); in.co2 = bad(1000);        // CO2 质量非 GOOD
        r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_CELLULOSE));

        in.co = miss(); in.co2 = good(1000);          // CO 没采到
        r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_CELLULOSE));
        // ★"不表态"不等于"没事"★ 这四种情况下 bit6 为 0 的含义是"判不了"，
        // 缺数据本身由 quality_mask 承载 —— 界面必须把它与"判过且正常"分开画。
    }

    // 13) CO/CO2 不得污染特征气体那一位（bit1 只管五种烃/氢）
    {
        AlertInputs in;
        in.h2 = good(10); in.ch4 = good(10); in.c2h6 = good(10);
        in.c2h4 = good(10); in.c2h2 = good(0);
        in.co = good(5000); in.co2 = good(50000);
        auto r = evaluateAlerts(in, L);
        CHECK(!warnHas(r, ALERT_GAS_LIMIT));
        CHECK(warnHas(r, ALERT_CO_LIMIT));
        CHECK((r.alarm & ~r.warn) == 0);
    }

    // ═══════════════════════════════════════════════════════════════════════
    // 14) ★第 4 级（trip）与 bit25★ —— 手册 v2 四级改造（2026-08-07）
    // ═══════════════════════════════════════════════════════════════════════
    // 现网所有 trip_v 都是 NaN（未标定），所以这一组必须自己造一把标定过的梯子，
    // 否则第 4 级就是永远跑不到的死代码 —— 而死代码里的漏报是看不见的。
    {
        // 14a) trip_v 未标定的点位，第 4 级不存在：多高都到不了 bit25。
        //   ★2026-08-07 起 h2/c2h2/co/total_hc/micro_water 都标定了 trip★，
        //   所以这一组不能再拿特征气体来验 —— 连 CH4/C2H6/C2H4 也不行：
        //   它们三个一大，**派生量 total_hc 跟着大**，而 total_hc 的 trip=700
        //   已经标定，bit25 照样会置上。这不是 bug，是派生量的正常传导，
        //   但它会让 14a 验错东西（第一版就掉进去了）。
        //   改用含气量：手册没有这一项，梯子仍是 2/3/5 + trip 空。
        {
            AlertInputs in;
            in.h2 = good(0); in.ch4 = good(0); in.c2h6 = good(0);
            in.c2h4 = good(0); in.c2h2 = good(0);
            in.gas_content = good(1e9);
            auto r = evaluateAlerts(in, L);
            CHECK(warnHas(r, ALERT_KEYGAS_DANGER));      // 第 3 级到了
            CHECK(!warnHas(r, ALERT_KEYGAS_TRIP));       // ★第 4 级未标定 → 不置★
            CHECK(!alarmHas(r, ALERT_KEYGAS_TRIP));
        }

        // 14b) 标定第 4 级后，四档逐级递进，且 ★到第 4 级时 bit24 必须仍然置位★。
        //   这一条钉的是 alertSet 里那两个**独立的 if**：写成 else-if 的话，
        //   最严重的那档反而丢掉第 3 级的旗子，中心按 bit24 筛高危会恰好漏掉
        //   最该看的行。是本次改造里最容易埋进去的漏报。
        {
            AlertLimits T;                     // GT 方向，四级都标定
            T.h2 = AlertRule{100, 700, AlertOp::GT, 1800, 4000};
            AlertInputs in;
            in.ch4 = good(0); in.c2h6 = good(0); in.c2h4 = good(0); in.c2h2 = good(0);

            in.h2 = good(50);                                  // 第 0 级
            auto r = evaluateAlerts(in, T);
            CHECK(!warnHas(r, ALERT_GAS_LIMIT));
            CHECK(!warnHas(r, ALERT_KEYGAS_DANGER) && !warnHas(r, ALERT_KEYGAS_TRIP));

            in.h2 = good(200);                                 // 第 1 级
            r = evaluateAlerts(in, T);
            CHECK(warnHas(r, ALERT_GAS_LIMIT) && !alarmHas(r, ALERT_GAS_LIMIT));
            CHECK(!warnHas(r, ALERT_KEYGAS_DANGER) && !warnHas(r, ALERT_KEYGAS_TRIP));

            in.h2 = good(1000);                                // 第 2 级
            r = evaluateAlerts(in, T);
            CHECK(alarmHas(r, ALERT_GAS_LIMIT));
            CHECK(!warnHas(r, ALERT_KEYGAS_DANGER) && !warnHas(r, ALERT_KEYGAS_TRIP));

            in.h2 = good(2000);                                // 第 3 级
            r = evaluateAlerts(in, T);
            CHECK(warnHas(r, ALERT_KEYGAS_DANGER) && alarmHas(r, ALERT_KEYGAS_DANGER));
            CHECK(!warnHas(r, ALERT_KEYGAS_TRIP));

            in.h2 = good(5000);                                // 第 4 级
            r = evaluateAlerts(in, T);
            CHECK(warnHas(r, ALERT_KEYGAS_TRIP) && alarmHas(r, ALERT_KEYGAS_TRIP));
            CHECK(warnHas(r, ALERT_KEYGAS_DANGER));            // ★第 4 级 ⇒ 第 3 级★
            CHECK(alarmHas(r, ALERT_KEYGAS_DANGER));
            CHECK((r.alarm & ~r.warn) == 0);                   // alarm ⊆ warn 仍成立
        }

        // 14c) ★LE 方向（油位，越低越坏）第 4 级的阈值必须更小★
        //   NaN 哨兵那条老教训的四级版：拿"极大值"当未标定哨兵会让油位永远停运。
        {
            AlertLimits T;
            T.oil_level = AlertRule{10, 5, AlertOp::LE, 3, 1};
            AlertInputs in;
            in.oil_level = good(4);                            // ≤5 不 ≤3 → 第 2 级
            auto r = evaluateAlerts(in, T);
            CHECK(alarmHas(r, ALERT_OIL_LEVEL));
            CHECK(!warnHas(r, ALERT_KEYGAS_DANGER) && !warnHas(r, ALERT_KEYGAS_TRIP));

            in.oil_level = good(0.5);                          // ≤1 → 第 4 级
            r = evaluateAlerts(in, T);
            CHECK(warnHas(r, ALERT_KEYGAS_TRIP) && warnHas(r, ALERT_KEYGAS_DANGER));
        }

        // 14d) 梯子单调性检查（alertLadderMonotonic）
        {
            CHECK(alertLadderMonotonic(AlertRule{100, 700, AlertOp::GT, 1800, 4000}));
            CHECK(alertLadderMonotonic(AlertRule{100, 700, AlertOp::GT}));       // 3/4 级空
            CHECK(alertLadderMonotonic(AlertRule{150, 300, AlertOp::GE, std::nan(""), 900}));
            CHECK(alertLadderMonotonic(AlertRule{10, 5, AlertOp::LE, 3, 1}));    // LE 递减
            // ★写反 = 静默降级★：GT 方向 alarm 比 warn 还低，值 200 只报"注意"
            CHECK(!alertLadderMonotonic(AlertRule{300, 150, AlertOp::GT}));
            CHECK(!alertLadderMonotonic(AlertRule{100, 700, AlertOp::GT, 400}));
            CHECK(!alertLadderMonotonic(AlertRule{100, 700, AlertOp::GT, 1800, 900}));
            CHECK(!alertLadderMonotonic(AlertRule{10, 5, AlertOp::LE, 20}));     // LE 反了
            // 中间留空不影响：warn→trip 直接比
            CHECK(!alertLadderMonotonic(AlertRule{100, std::nan(""), AlertOp::GT,
                                                 std::nan(""), 50}));
        }
    }

    if (fails == 0) std::printf("alert_codes_test: ALL PASS\n");
    else            std::printf("alert_codes_test: %d FAIL\n", fails);
    return fails ? 1 : 0;
}
