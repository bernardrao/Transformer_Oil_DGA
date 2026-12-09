/*
 * dga_61850_server.c — 变压器油中气体(DGA) IEC 61850 测试服务端
 *
 * 为什么不用自带的 server_example_basic_io：
 *     它的静态模型只有 GGIO1.AnIn1~AnIn4 共 **4 个**浮点节点，而 DGA 需要
 *     5 种特征气体 + 油温 = 6 个。采集器侧的召回安全规则是"五种气体缺一即
 *     整条丢弃"，所以 4 个节点**物理上凑不出**一条可入库的 DGA 读数。
 *
 * 为什么不用 genmodel.jar 重新生成静态模型：
 *     本机没装 Java。libiec61850 提供**运行时动态建模** API，可直接用 C 搭
 *     出任意规模的模型，比生成 5 万行的 static_model.c 更轻、更好读。
 *
 * 模型结构（三台变压器 = 三个逻辑设备）：
 *     Transformer<T1|T2|T3>/SIML1.<H2|CH4|C2H6|C2H4|C2H2|OilTmp>.mag.f   FC=MX
 *
 *     SIML = Insulation medium supervision，IEC 61850-7-4 中用于绝缘介质
 *     (变压器油)监视的逻辑节点类，用在这里语义是对的。
 *     ★但气体数据对象名(H2/CH4/…)是**演示命名**★——现场必须以厂家 ICD/CID
 *     文件为准替换，与 config 里的 object_ref 一起改。
 *
 * 三台的演示场景（目的是让两条判别分支都能看到，不是模拟真实故障物理）：
 *     T1 正常   —— 乙炔恒为 0，气体在正常带内小幅漂移
 *     T2 局放   —— 可检出乙炔（steady 还叠了氢气爬升，tour 把氢气压在注意值以下）
 *     T3 过热   —— 乙烯偏高 + 油温偏高
 *
 * ★判别结论随场景和相位而变，别在这里写死★ steady 下 T2/T3 长期都是「复检」；
 *   tour 下两台都有**回到正常**的区间（T2 检修复原后、T3 负荷降下来之后），
 *   一轮 90 分钟里大约有 38 分钟两台都不在报警级。所以任何"T3 应该是红的"
 *   这类断言都会按相位随机失败 —— 实测现有的 C/D 两节测试里没有这种断言
 *   （soe_debounce_check 查 T2 近 6 小时跳变，对"本来就没跳变"有专门分支）。
 *
 * ═══════════════════════════════════════════════════════════════════════════
 *  两套场景：DGA_SCENARIO=steady | tour（默认 tour）
 * ═══════════════════════════════════════════════════════════════════════════
 *
 * ★为什么要加 tour：原来那套 20 秒锯齿演示起来一条报警事件都出不来★
 *   报警掩码是**按类别**编码的（bit1 = 五种气体任一越阈），所以"数字在动"
 *   跟"掩码在动"是两件事。拿 steady 实测（2026-12-09，现网 30 天归档）：
 *       T1  掩码恒 0                      —— 0 个取值变化
 *       T2  只有乙炔跨 danger=2 那一下    —— 2 个取值
 *       T3  c2h4>50 / 总烃≥150 / 油温≥85 全程恒定成立 —— 1 个取值
 *   于是 center.alert_events 整表为空，中心 SOE 页一片空白，而链路其实是通的。
 *   ★更坏的是它不报错★：页面只是"没有数据"，看不出是没事件还是链路断了。
 *
 *   steady 保留不删：它是 SOE 去抖（SOE_HOLD_SAMPLES=5）那组实测数字
 *   （乙炔在 1.58~2.18 之间贴着 danger=2 抖、6 小时 2158 条）的夹具。
 *
 * ★tour 的设计约束，改台阶表之前请先读★
 *   ① 跨阈值要**单调斜坡**，不要在阈值附近来回。贴着阈值抖就是去抖层
 *      存在的理由，用它当演示等于把那条病当成功能展示。
 *   ② 复位（CLEAR）要连续 5 拍不再置位才认账（去抖）；采集器 5 秒一拍，
 *      所以"退回阈值以下"的那一段必须 ≥25 秒 —— 台阶默认 600 秒，够。
 *      ★置位不受影响★：SET 当拍就透出，去抖从不延迟进入报警。
 *   ③ 节奏别太快。T3 若 5 分钟一个来回，一天 288 对 SET/CLEAR，会把 T2
 *      那条逐级发展的线索埋掉 —— 「天天都在告警」＝「从不告警」。
 *   ④ 气体只会累积，不会自己掉下去。所以 CLEAR 由**油温**（真能回落）产生，
 *      气体走单调上升 + 一次**标注为检修复原**的归零。
 *   ⑤ ★时间是压缩的★：一次本应几个月的发展被压进 90 分钟，气体变化**速率**
 *      没有物理意义，速率判据会被点亮、复检单会开出来 —— 那是预期行为。
 *
 * 环境变量
 *     DGA_SCENARIO=steady|tour   场景，默认 tour
 *     DGA_TOUR_STEP_SEC=600      tour 每个台阶多少秒（9 个台阶一个周期）
 *                                想快点看完：=60 → 9 分钟一轮
 *     DGA_DUMP_SEC=5400          ★只算不发★：把 N 个仿真秒的测点打成 CSV 到
 *                                stdout 后退出，**不开服务端、不占端口**。
 *                                格式正好是 alert_fixture_dump 吃的那种，于是
 *                                "这套场景到底能不能让掩码动"可以离线验证 ——
 *                                见 edge_datasource/tests/test_demo_scenario.py
 *     DGA_DUMP_STEP=5            dump 的采样间隔，默认与采集器 poll_interval 同
 *
 * 编译: bash test/iec61850_server/build.sh   （产出 dga_61850_server）
 * 运行: ./dga_61850_server 15638
 */
#include "iec61850_server.h"
#include "hal_thread.h"
#include <signal.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <math.h>

static int running = 0;

static void sigint_handler(int signalId) { (void)signalId; running = 0; }

/* 一台变压器的可更新浮点属性。
 * 前 6 个是诊断真正要用的（五种特征气体 + 油温）；
 * 其余是现场装置面板上有、但本演示只给**恒定正常值**的辅助量 —— 目的是让页面
 * 不再大片显示「—」，★不是★ 在模拟真实工况，更不参与任何诊断。 */
typedef struct {
    const char*    ld_name;
    /* —— 诊断用 —— */
    DataAttribute* h2;
    DataAttribute* ch4;
    DataAttribute* c2h6;
    DataAttribute* c2h4;
    DataAttribute* c2h2;
    DataAttribute* oil_temp;
    /* —— 仅供显示的辅助量 —— */
    DataAttribute* co;
    DataAttribute* co2;
    DataAttribute* total_hc;      /* 总烃：**算出来的**，不是常数，见下 */
    DataAttribute* micro_water;
    DataAttribute* o2;
    DataAttribute* n2;
    DataAttribute* gas_content;
    DataAttribute* core_current;
    DataAttribute* clamp_current;
    DataAttribute* oil_level;
    /* —— v4 预留位中"照片上读得到"的那五个（温湿度组）——
     * ★这五个点是刻意接上模拟源的★：其余预留位（负荷五量）保持不采、恒为 NULL。
     * 理由见下面 pushEnv() 的注释。 */
    DataAttribute* oil_temp_top;
    DataAttribute* oil_temp_bottom;
    DataAttribute* winding_temp;
    DataAttribute* ambient_temp;
    DataAttribute* ambient_humidity;
} DgaNode;

/* 建一个 MV(测量值) 数据对象并取出它的 mag.f 属性。
 * 结构照抄 basic_io 里已被采集器验证可读的 AnIn1.mag.f（FC=MX）。 */
static DataAttribute* addGas(LogicalNode* ln, const char* name)
{
    DataObject* dobj = CDC_MV_create(name, (ModelNode*)ln, 0, false);
    DataAttribute* mag_f =
        (DataAttribute*)ModelNode_getChild((ModelNode*)dobj, "mag.f");
    if (mag_f == NULL)
        printf("[dga61850] 警告: %s.mag.f 创建失败\n", name);
    return mag_f;
}

static void buildTransformer(IedModel* model, DgaNode* out, const char* ldName)
{
    LogicalDevice* ld = LogicalDevice_create(ldName, model);

    /* LLN0 是每个逻辑设备的必备节点 */
    LogicalNode* lln0 = LogicalNode_create("LLN0", ld);
    CDC_ENS_create("Mod",    (ModelNode*)lln0, 0);
    CDC_ENS_create("Beh",    (ModelNode*)lln0, 0);
    CDC_ENS_create("Health", (ModelNode*)lln0, 0);

    /* SIML1：绝缘介质(油)监视 */
    LogicalNode* siml1 = LogicalNode_create("SIML1", ld);
    out->ld_name  = ldName;
    out->h2       = addGas(siml1, "H2");
    out->ch4      = addGas(siml1, "CH4");
    out->c2h6     = addGas(siml1, "C2H6");
    out->c2h4     = addGas(siml1, "C2H4");
    out->c2h2     = addGas(siml1, "C2H2");
    out->oil_temp = addGas(siml1, "OilTmp");

    /* 辅助量（恒定正常值，仅为让面板显示完整） */
    out->co            = addGas(siml1, "CO");
    out->co2           = addGas(siml1, "CO2");
    out->total_hc      = addGas(siml1, "TotalHC");
    out->micro_water   = addGas(siml1, "H2O");
    out->o2            = addGas(siml1, "O2");
    out->n2            = addGas(siml1, "N2");
    out->gas_content   = addGas(siml1, "GasCnt");
    out->core_current  = addGas(siml1, "CoreA");
    out->clamp_current = addGas(siml1, "ClampA");
    out->oil_level     = addGas(siml1, "OilLev");

    /* v4 温湿度组 */
    out->oil_temp_top     = addGas(siml1, "OilTmpTop");
    out->oil_temp_bottom  = addGas(siml1, "OilTmpBot");
    out->winding_temp     = addGas(siml1, "WdgTmp");
    out->ambient_temp     = addGas(siml1, "EnvTmp");
    out->ambient_humidity = addGas(siml1, "EnvHum");
}

/* 辅助量：三台一律给同一组**恒定正常值**（都落在页面一级阈值以内 → 绿框）。
 *
 * ★★★ 只有这一份，pushAux() 和 dumpCsv() 都读它 ★★★
 * 这几个数虽然恒定、一个报警位都不置，但它们**参与**判定：
 *   · CO/CO2 = 120/1500 = 0.08，而 co_over_co2 的 alarm 是 0.1 ——
 *     ★只差 0.02★。把 CO2 调到 1100 就越线，现场 bit6（纤维素降解）永久置位。
 *   · TDCG 含 CO（不是总烃），改 CO 会动 bit7。
 * 所以若 dump 侧另抄一份，改了 pushAux 而测试照样 17 项全过 ——
 * 验证通过、现场多一个永久报警位，没有任何东西会报出来。
 */
enum { A_CO = 0, A_CO2, A_H2O, A_O2, A_N2, A_GASCNT,
       A_CORE, A_CLAMP, A_OILLEV, A_N };
static const float AUX[A_N] = {
    /* CO            */   120.0f,
    /* CO2           */  1500.0f,
    /* micro_water   */    12.0f,
    /* O2            */  6000.0f,
    /* N2            */ 55000.0f,
    /* gas_content   */     1.2f,
    /* core_current  */    15.0f,
    /* clamp_current */    12.0f,
    /* oil_level     */    85.0f,
};

/* ★总烃是算出来的★ 总烃 = CH4+C2H6+C2H4+C2H2，给常数会与上面四个气体自相矛盾
 * （T3 的烃类加起来约 250，若总烃写死 30，连总烃告警灯都会跟着说谎）。 */
static void pushAux(IedServer srv, DgaNode* n,
                    float ch4, float c2h6, float c2h4, float c2h2)
{
    IedServer_updateFloatAttributeValue(srv, n->co,            AUX[A_CO]);
    IedServer_updateFloatAttributeValue(srv, n->co2,           AUX[A_CO2]);
    IedServer_updateFloatAttributeValue(srv, n->total_hc, ch4 + c2h6 + c2h4 + c2h2);
    IedServer_updateFloatAttributeValue(srv, n->micro_water,   AUX[A_H2O]);
    IedServer_updateFloatAttributeValue(srv, n->o2,            AUX[A_O2]);
    IedServer_updateFloatAttributeValue(srv, n->n2,            AUX[A_N2]);
    IedServer_updateFloatAttributeValue(srv, n->gas_content,   AUX[A_GASCNT]);
    IedServer_updateFloatAttributeValue(srv, n->core_current,  AUX[A_CORE]);
    IedServer_updateFloatAttributeValue(srv, n->clamp_current, AUX[A_CLAMP]);
    IedServer_updateFloatAttributeValue(srv, n->oil_level,     AUX[A_OILLEV]);
}

/* v4 预留位里的温湿度组：接上模拟源，让这条路径**永远被走到**。
 *
 * ★为什么必须有一个预留位是真的有值的★
 * 预留位的正常状态是 NULL，于是"链路断了"和"现场没接传感器"长得一模一样 ——
 * 表建了、列有了、测试全绿，而值一个也过不来，没有任何东西会报出来。
 * （中间那条链上至少有两处可以静默吃掉新点：history_consumer 的 NUMERIC_COLS，
 *   和物化视图那个建视图时就固定的 SELECT。）
 * 所以这五个点长期接着，等于给"边缘→环→中心→当前状态"四跳装了一个活体探针。
 *
 * ★负荷那五量刻意不接★：它们是**推定**的点名（没有「负荷」页的照片），
 * 保持 NULL 才诚实。等拿到实际点表再接。
 * 值取自参考照片的量级（顶层 62 / 底层 48 / 绕组 71 / 环境 26.6℃ 74.5%RH）。 */
static void pushEnv(IedServer srv, DgaNode* n)
{
    IedServer_updateFloatAttributeValue(srv, n->oil_temp_top,     62.0f);
    IedServer_updateFloatAttributeValue(srv, n->oil_temp_bottom,  48.0f);
    IedServer_updateFloatAttributeValue(srv, n->winding_temp,     71.0f);
    IedServer_updateFloatAttributeValue(srv, n->ambient_temp,     26.6f);
    IedServer_updateFloatAttributeValue(srv, n->ambient_humidity, 74.5f);
}

static void push(IedServer srv, DgaNode* n,
                 float h2, float ch4, float c2h6, float c2h4,
                 float c2h2, float oil_temp)
{
    IedServer_updateFloatAttributeValue(srv, n->h2,       h2);
    IedServer_updateFloatAttributeValue(srv, n->ch4,      ch4);
    IedServer_updateFloatAttributeValue(srv, n->c2h6,     c2h6);
    IedServer_updateFloatAttributeValue(srv, n->c2h4,     c2h4);
    IedServer_updateFloatAttributeValue(srv, n->c2h2,     c2h2);
    IedServer_updateFloatAttributeValue(srv, n->oil_temp, oil_temp);
    /* 辅助量跟着一起刷，总烃用本轮的烃类实时求和 */
    pushAux(srv, n, ch4, c2h6, c2h4, c2h2);
    /* v4 温湿度组：预留位的活体探针，见 pushEnv() 注释 */
    pushEnv(srv, n);
}

/* ══════════════════════════════════════════════════════════════════════════
 *  场景
 * ══════════════════════════════════════════════════════════════════════════ */
typedef enum { SCN_STEADY = 0, SCN_TOUR = 1 } Scenario;

/* 测点下标。★顺序与下面台阶表的行一一对应★，插一行要同时改这里。 */
enum { P_H2 = 0, P_CH4, P_C2H6, P_C2H4, P_C2H2, P_OILTMP, P_N };

#define TOUR_KNOTS 9

/* tour 的台阶表：[测点][台阶]。台阶之间线性过渡，最后一个台阶线性回到第一个
 * （那一段就是 T2 的「检修复原」/ T3 的「降负荷」）。
 *
 * ★阈值在 standards/custom_limit_policy.json，不在这里★ 本表只放"走到哪"，
 * 不抄任何一个阈值数字 —— 抄一遍就是第五份口径。这套台阶**确实跨过**了哪些
 * 阈值，由 test_demo_scenario.py 拿采集器自己的评估器算出来对账。 */

/* T1 正常基线：全程贴地，掩码恒 0。★乙炔必须恒为 0★ —— 诊断侧
 * C2H2_DETECT=0.0，任何可检出的乙炔都是放电指纹，给个"看起来很小"的 0.1
 * 也会被一路判进复检，那就不是"正常台"了。 */
static const double TOUR_T1[P_N][TOUR_KNOTS] = {
    /* h2       */ { 18.0, 19.0, 20.0, 21.0, 21.0, 20.0, 19.0, 18.0, 18.0 },
    /* ch4      */ {  6.0,  6.2,  6.5,  6.8,  6.8,  6.5,  6.2,  6.0,  6.0 },
    /* c2h6     */ {  3.5,  3.6,  3.7,  3.8,  3.8,  3.7,  3.6,  3.5,  3.5 },
    /* c2h4     */ {  2.0,  2.1,  2.2,  2.3,  2.3,  2.2,  2.1,  2.0,  2.0 },
    /* c2h2     */ {  0.0,  0.0,  0.0,  0.0,  0.0,  0.0,  0.0,  0.0,  0.0 },
    /* oil_temp */ { 52.0, 54.0, 56.0, 58.0, 58.0, 56.0, 54.0, 52.0, 52.0 },
};

/* T2 局放逐级发展 → 检修复原。
 * ★整条严重度梯子由乙炔一个量驱动★，氢气刻意停在注意值以下（最高 95）。
 * 理由：掩码按类别编码，bit1 取五种气体的**最高电平**；若氢气先跨了自己的
 * 注意值，乙炔随后跨 0.3 就不再产生任何新的掩码取值 —— 事件数凭空少一个，
 * 而两个量的曲线都在动，看不出少了。让一个量独占梯子，每一级都对应一次事件。
 * 乙炔 0 → 0.15(检出) → 0.5 → 1.5 → 3.0 → 6.0，逐级跨完四级阈值。 */
static const double TOUR_T2[P_N][TOUR_KNOTS] = {
    /* h2       */ { 60.0, 65.0, 72.0, 80.0, 88.0, 95.0, 95.0, 70.0, 60.0 },
    /* ch4      */ { 22.0, 23.0, 24.0, 26.0, 28.0, 30.0, 30.0, 24.0, 22.0 },
    /* c2h6     */ {  5.0,  5.5,  6.0,  6.5,  7.0,  8.0,  8.0,  6.0,  5.0 },
    /* c2h4     */ {  4.0,  4.5,  5.0,  6.0,  7.0,  8.0,  8.0,  5.0,  4.0 },
    /* c2h2     */ {  0.0, 0.15,  0.5,  1.5,  3.0,  6.0,  6.0,  0.0,  0.0 },
    /*            ↑ 台阶6→7 这一段是**检修复原**（脱气/换油），不是传感器抖动。 */
    /* oil_temp */ { 58.0, 58.5, 59.0, 60.0, 61.0, 62.0, 62.0, 59.0, 58.0 },
};

/* T3 过热 + 一次负荷高峰。
 * 烃类全程偏高且**恒定越一级**（乙烯一直在 50 以上、总烃一直在 150 以上），
 * 于是 bit1/bit3 常置 —— 这本身是要演示的东西：常置的位不会反复产生事件。
 * 会动的只有油温：72 → 97 → 72。★CLEAR 事件全靠它★，因为油温是这套测点里
 * 唯一**物理上真能回落**的量（负荷降下来就降），气体不会自己变少。 */
static const double TOUR_T3[P_N][TOUR_KNOTS] = {
    /* h2       */ { 25.0, 26.0, 28.0, 30.0, 32.0, 32.0, 30.0, 27.0, 25.0 },
    /* ch4      */ { 90.0, 95.0,100.0,108.0,115.0,115.0,105.0, 95.0, 90.0 },
    /* c2h6     */ { 40.0, 42.0, 45.0, 48.0, 52.0, 52.0, 47.0, 43.0, 40.0 },
    /* c2h4     */ { 75.0, 78.0, 82.0, 88.0, 92.0, 95.0, 90.0, 80.0, 76.0 },
    /* c2h2     */ {  0.0,  0.0,  0.0,  0.0,  0.0,  0.0,  0.0,  0.0,  0.0 },
    /* oil_temp */ { 72.0, 79.0, 86.0, 97.0, 97.0, 88.0, 80.0, 72.0, 72.0 },
};

/* 分段线性插值。★单调的斜坡，不是抖动★：相邻台阶之间只走一个方向，
 * 所以每条阈值线每个方向只被跨过一次，不会制造贴线抖动。 */
static double tourRamp(const double* knots, double step, double t)
{
    double x = fmod(t, step * TOUR_KNOTS) / step;     /* 0 .. TOUR_KNOTS */
    int    i = (int)x;
    double f = x - (double)i;
    if (i < 0) { i = 0; f = 0.0; }                    /* t<0 不该发生，兜住 */
    if (i >= TOUR_KNOTS) { i = TOUR_KNOTS - 1; f = 1.0; }
    return knots[i] * (1.0 - f) + knots[(i + 1) % TOUR_KNOTS] * f;
}

/* ★实跑和 dump 必须共用这一个函数★
 * 若 dump 自己再算一遍，验的就是那份副本，而现场跑的是另一份 ——
 * 那种测试改了代码照样通过，等于没有。 */
static void scenarioValues(Scenario scn, int tx, double t, double step,
                           float out[P_N])
{
    if (scn == SCN_STEADY) {
        /* ★原样保留 2026-08 那套 20 秒锯齿★ 它是 SOE 去抖实测数字的夹具，
         * 改一个系数那些记录就全部作废。 */
        double w = (double)(((long)t) % 20) / 20.0;
        switch (tx) {
            case 1:  /* T1 正常 */
                out[P_H2]=18.0f+2.0f*(float)w;  out[P_CH4]=6.0f+0.5f*(float)w;
                out[P_C2H6]=3.5f+0.2f*(float)w; out[P_C2H4]=2.0f+0.1f*(float)w;
                out[P_C2H2]=0.0f;               out[P_OILTMP]=55.0f+1.5f*(float)w;
                break;
            case 2:  /* T2 局放：氢气 60→160，乙炔贴着 danger=2 抖 */
                out[P_H2]=60.0f+100.0f*(float)w; out[P_CH4]=22.0f+8.0f*(float)w;
                out[P_C2H6]=5.0f+1.0f*(float)w;  out[P_C2H4]=4.0f+1.0f*(float)w;
                out[P_C2H2]=1.5f+0.8f*(float)w;  out[P_OILTMP]=58.0f+2.0f*(float)w;
                break;
            default: /* T3 过热 */
                out[P_H2]=25.0f+5.0f*(float)w;   out[P_CH4]=90.0f+20.0f*(float)w;
                out[P_C2H6]=40.0f+10.0f*(float)w;out[P_C2H4]=75.0f+25.0f*(float)w;
                out[P_C2H2]=0.0f;                out[P_OILTMP]=88.0f+6.0f*(float)w;
                break;
        }
        return;
    }
    /* tour */
    const double (*tbl)[TOUR_KNOTS] = (tx == 1) ? TOUR_T1
                                    : (tx == 2) ? TOUR_T2 : TOUR_T3;
    for (int p = 0; p < P_N; ++p)
        out[p] = (float)tourRamp(tbl[p], step, t);
}

/* ── dump 模式：只算不发 ────────────────────────────────────────────────────
 * 列名与 alert_fixture_dump 对得上，于是可以直接
 *     DGA_DUMP_SEC=5400 ./dga_61850_server | ./alert_limits... alert_fixture_dump
 * 让**采集器自己那份评估器**算掩码，而不是在 Python 里再写一遍判据。
 * ★辅助量必须一起打★：它们虽然恒定、一个位都不置，但少打一列就变成
 * present=false（"没采到"），评估器对 TDCG/纤维素比值会改成"不表态" ——
 * 算出来的掩码就不是现场那个掩码了。常数直接读 AUX[]，★不另抄一份★。
 * （O2/N2 不打：评估器里没有这两个量，打了也没有对应的列可读。） */
static void dumpCsv(Scenario scn, double seconds, double sample, double step)
{
    printf("H2,CH4,C2H6,C2H4,C2H2,oil_temp,CO,CO2,"
           "micro_water,gas_content,core_current,clamp_current,oil_level,故障类型\n");
    const char* scn_name = (scn == SCN_TOUR) ? "tour" : "steady";
    for (double t = 0.0; t < seconds; t += sample) {
        for (int tx = 1; tx <= 3; ++tx) {
            float v[P_N];
            scenarioValues(scn, tx, t, step, v);
            printf("%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,"
                   "%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,"
                   "补充-%s-T%d-t=%08.1f\n",
                   v[P_H2], v[P_CH4], v[P_C2H6], v[P_C2H4], v[P_C2H2],
                   v[P_OILTMP],
                   AUX[A_CO], AUX[A_CO2], AUX[A_H2O], AUX[A_GASCNT],
                   AUX[A_CORE], AUX[A_CLAMP], AUX[A_OILLEV],
                   scn_name, tx, t);
        }
    }
}

int main(int argc, char** argv)
{
    int tcpPort = (argc > 1) ? atoi(argv[1]) : 15638;

    /* ★默认 tour★ 这个程序只有一个用途 —— 演示/测试数据源，现场从不运行它。
     * 默认给"演示起来有东西可看"的那套；steady 要显式要。 */
    const char* scn_env = getenv("DGA_SCENARIO");
    Scenario scn = SCN_TOUR;
    if (scn_env != NULL && *scn_env != '\0') {
        if      (strcmp(scn_env, "steady") == 0) scn = SCN_STEADY;
        else if (strcmp(scn_env, "tour")   == 0) scn = SCN_TOUR;
        else {
            /* ★拼错不许静默兜底★ 兜底成 tour 的话，想用 steady 复现去抖
             * 那组数字的人会拿到一份完全不同的数据，而且没有任何提示。 */
            fprintf(stderr, "[dga61850] DGA_SCENARIO=%s 不认识"
                            "（只能是 steady 或 tour）\n", scn_env);
            return 2;
        }
    }
    double step = 600.0;
    const char* s = getenv("DGA_TOUR_STEP_SEC");
    if (s != NULL && *s != '\0') {
        step = atof(s);
        if (step <= 0.0) {
            fprintf(stderr, "[dga61850] DGA_TOUR_STEP_SEC 必须 > 0\n");
            return 2;
        }
        /* 采集器 5 秒一拍、复位要连续 5 拍 = 25 秒。台阶短于这个数，
         * CLEAR 永远不会认账，而"事件只有一半"是看不出来的。 */
        if (step < 30.0)
            fprintf(stderr, "[dga61850] ★警告★ 台阶 %.0f 秒 < 30 秒："
                            "去抖需要连续 5 拍(约 25 秒)，CLEAR 可能永不产生\n", step);
    }

    const char* d = getenv("DGA_DUMP_SEC");
    if (d != NULL && *d != '\0') {
        const char* ds = getenv("DGA_DUMP_STEP");
        double sample = (ds != NULL && *ds != '\0') ? atof(ds) : 5.0;
        if (sample <= 0.0) {
            fprintf(stderr, "[dga61850] DGA_DUMP_STEP 必须 > 0\n");
            return 2;
        }
        dumpCsv(scn, atof(d), sample, step);
        return 0;      /* ★不开服务端、不占端口★ */
    }

    IedModel* model = IedModel_create("Transformer");

    DgaNode t1, t2, t3;
    memset(&t1, 0, sizeof(t1));
    memset(&t2, 0, sizeof(t2));
    memset(&t3, 0, sizeof(t3));
    buildTransformer(model, &t1, "T1");
    buildTransformer(model, &t2, "T2");
    buildTransformer(model, &t3, "T3");

    IedServer iedServer = IedServer_create(model);
    IedServer_start(iedServer, tcpPort);

    if (!IedServer_isRunning(iedServer)) {
        printf("[dga61850] 启动失败(端口 %d 可能被占用)\n", tcpPort);
        IedServer_destroy(iedServer);
        return 1;
    }

    printf("[dga61850] 服务端就绪 :%d\n", tcpPort);
    printf("[dga61850] 对象引用形如 TransformerT1/SIML1.H2.mag.f (FC=MX)\n");
    if (scn == SCN_TOUR) {
        printf("[dga61850] 场景 tour：台阶 %.0f 秒 × %d = 一轮 %.0f 分钟\n",
               step, TOUR_KNOTS, step * TOUR_KNOTS / 60.0);
        printf("[dga61850] T1=正常(掩码恒 0)  "
               "T2=局放逐级发展→检修复原  T3=过热+一次负荷高峰(油温 72→97→72)\n");
        printf("[dga61850] ★时间是压缩的★：几个月的发展压进 %.0f 分钟，"
               "气体变化速率无物理意义，速率判据会被点亮\n",
               step * TOUR_KNOTS / 60.0);
    } else {
        printf("[dga61850] 场景 steady：20 秒锯齿（去抖实测夹具）\n");
        printf("[dga61850] T1=正常  T2=局放(氢气爬升+乙炔)  T3=过热(乙烯+油温高)\n");
        printf("[dga61850] ★注意★ 这套场景的报警掩码几乎不变化，"
               "中心 SOE 页会是空的 —— 想看事件请用 DGA_SCENARIO=tour\n");
    }
    fflush(stdout);

    running = 1;
    signal(SIGINT,  sigint_handler);
    signal(SIGTERM, sigint_handler);

    /* ★用进程内累计秒数，不用 wall clock★ 取 time(NULL) 的话，重启一次
     * 相位就跳到别处去，而 tour 的看点正是"按顺序逐级发展"。 */
    double t = 0.0;
    while (running) {
        float v[P_N];
        /* 三台都走同一个 scenarioValues() —— ★与 dump 模式同一份实现★ */
        scenarioValues(scn, 1, t, step, v);
        push(iedServer, &t1, v[P_H2], v[P_CH4], v[P_C2H6],
             v[P_C2H4], v[P_C2H2], v[P_OILTMP]);
        scenarioValues(scn, 2, t, step, v);
        push(iedServer, &t2, v[P_H2], v[P_CH4], v[P_C2H6],
             v[P_C2H4], v[P_C2H2], v[P_OILTMP]);
        scenarioValues(scn, 3, t, step, v);
        push(iedServer, &t3, v[P_H2], v[P_CH4], v[P_C2H6],
             v[P_C2H4], v[P_C2H2], v[P_OILTMP]);

        Thread_sleep(1000);
        t += 1.0;
    }

    printf("[dga61850] 正在停止…\n");
    IedServer_stop(iedServer);
    IedServer_destroy(iedServer);
    IedModel_destroy(model);
    return 0;
}
