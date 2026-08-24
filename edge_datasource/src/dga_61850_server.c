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
 *     T1 正常   —— 乙炔恒为 0，气体在正常带内小幅漂移  → 判别应为「正常」
 *     T2 局放   —— 氢气持续爬升 + 可检出乙炔            → 判别应为「复检」
 *     T3 过热   —— 乙烯偏高 + 油温偏高                  → 判别应为「复检」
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
 * ★总烃是算出来的★ 总烃 = CH4+C2H6+C2H4+C2H2，给常数会与上面四个气体自相矛盾
 * （T3 的烃类加起来约 250，若总烃写死 30，连总烃告警灯都会跟着说谎）。 */
static void pushAux(IedServer srv, DgaNode* n,
                    float ch4, float c2h6, float c2h4, float c2h2)
{
    IedServer_updateFloatAttributeValue(srv, n->co,            120.0f);
    IedServer_updateFloatAttributeValue(srv, n->co2,          1500.0f);
    IedServer_updateFloatAttributeValue(srv, n->total_hc, ch4 + c2h6 + c2h4 + c2h2);
    IedServer_updateFloatAttributeValue(srv, n->micro_water,    12.0f);
    IedServer_updateFloatAttributeValue(srv, n->o2,           6000.0f);
    IedServer_updateFloatAttributeValue(srv, n->n2,          55000.0f);
    IedServer_updateFloatAttributeValue(srv, n->gas_content,     1.2f);
    IedServer_updateFloatAttributeValue(srv, n->core_current,   15.0f);
    IedServer_updateFloatAttributeValue(srv, n->clamp_current,  12.0f);
    IedServer_updateFloatAttributeValue(srv, n->oil_level,       85.0f);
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

int main(int argc, char** argv)
{
    int tcpPort = (argc > 1) ? atoi(argv[1]) : 15638;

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
    printf("[dga61850] T1=正常  T2=局放(氢气爬升+乙炔)  T3=过热(乙烯+油温高)\n");
    fflush(stdout);

    running = 1;
    signal(SIGINT,  sigint_handler);
    signal(SIGTERM, sigint_handler);

    int k = 0;
    while (running) {
        /* 用一个缓慢的锯齿做漂移，让页面上的数字会动 */
        float w = (float)(k % 20) / 20.0f;      /* 0 → 1 循环 */

        /* T1 正常：★乙炔必须恒为 0★
         * 诊断侧 C2H2_DETECT=0.0，**任何**可检出的乙炔都算放电指纹，
         * 给个"看起来很小"的 0.1 也会被一路判进复检。 */
        push(iedServer, &t1,
             18.0f + 2.0f * w, 6.0f + 0.5f * w, 3.5f + 0.2f * w,
             2.0f + 0.1f * w, 0.0f, 55.0f + 1.5f * w);

        /* T2 局放：氢气从 60 爬到 160（越过 NORMAL_BAND 的 100），乙炔可检出 */
        push(iedServer, &t2,
             60.0f + 100.0f * w, 22.0f + 8.0f * w, 5.0f + 1.0f * w,
             4.0f + 1.0f * w, 1.5f + 0.8f * w, 58.0f + 2.0f * w);

        /* T3 过热：乙烯偏高、油温偏高，乙炔为 0（过热不产乙炔） */
        push(iedServer, &t3,
             25.0f + 5.0f * w, 90.0f + 20.0f * w, 40.0f + 10.0f * w,
             75.0f + 25.0f * w, 0.0f, 88.0f + 6.0f * w);

        Thread_sleep(1000);
        ++k;
    }

    printf("[dga61850] 正在停止…\n");
    IedServer_stop(iedServer);
    IedServer_destroy(iedServer);
    IedModel_destroy(model);
    return 0;
}
