<script setup lang="ts">
/* 首页 —— 后端见 adv_edge_web/api/home.py
 *
 * ★综合评分刻意不做★（用户 2026-07-31："晚点再聊"）
 * 参考界面正中是"99 分 / 优秀"的仪表盘，而同屏顶部飘着红色告警条、
 * 局放两路写着"告警：干扰"。一条真实告警被压成 1 分扣减、被"优秀"盖住 ——
 * 这正是本项目「漏报清零」要挡的。所以那个位置先放**报警状态**：
 * 评分模型定下来之前，这不是占位，是更安全的默认。
 * 规则已记进 TODO：event_alarm 为真时，该区域不得出现"优秀/正常"。
 */
import { ref, onMounted, watch } from 'vue';
import { api, ApiError, scope } from '../lib/api';
import { tagText, tagType, verdictText } from '../lib/display';
import PointGrid from '../components/PointGrid.vue';
import GasBars from '../components/GasBars.vue';
import type { Home } from '../lib/types.gen';

const d = ref<Home | null>(null);
const err = ref('');

/* 契约里 diagnosis 是 any（结构由 edge_diagnose 定，不在本页的契约范围内），
   这里做一次显式收窄。★与 center_web 的 asRow 同一手法★ ——
   不要把它改成 contract.py 里的具体形状，那会让本页去约束别的模块的输出。 */
type Diag = { decision: string | null; suspected_type: string | null;
              reason: string | null; run_ts: string };
const diag = () => d.value?.diagnosis as Diag | null;

/* 首页红条只列 blocking 的缺项：型号/厂家/投运日期缺了只影响台账显示，
   一起塞进红条，值班员两天就会对这条红条脱敏。见 scope.NAMEPLATE_IMPACT。 */
const blockingGaps = () =>
  (d.value?.nameplate_gap.fields || []).filter((f) => f.severity === 'blocking' && !f.present);

/* ★四级的说法要与柱子一致★ 依 IEEE C57.104-91 原文的状态名 */
const LEVEL_WORD: Record<number, string> = {
  3: '报警：过度分解，继续运转将当机',
  2: '告警：高程度分解，故障已存在',
  1: '注意：可能出现故障，尽速建立趋势图',
  0: '正常',
};
function tdcgText() {
  const t = d.value?.tdcg;
  if (!t) return '';
  // ★组分不全就不判，绝不说"正常"★ 少一种气体就少算一截 = 低估
  return LEVEL_WORD[t.level] ?? '判不了（六种组分未齐或质量非 GOOD）';
}

/* ★三种"不是告警"的说法必须分开★ 判不了（缺 CO/CO2、质量坏、CO2 为 0）
   绝不能说成"正常"——co2=0 且 co>0 恰恰是算术上最坏却算不出来的那种。 */
function celluloseText() {
  const r = d.value?.co_over_co2;
  if (!r) return '';
  if (r.level === 2) return '可能严重过热，应立即安排检修';
  if (r.level === 1) return '纤维素在较高温度下降解';
  if (r.level === 0) return '正常（CO 占 CO₂ 一成以下）';
  return '判不了（CO/CO₂ 缺失、质量非 GOOD，或 CO₂ 为 0）';
}

const MAIN = [
  { key: 'c2h2', label: '乙炔', unit: 'μL/L' },
  { key: 'h2', label: '氢气', unit: 'μL/L' },
  { key: 'total_hc', label: '总烃(4气)', unit: 'μL/L' },
];
const SUB = [
  { key: 'ch4', label: '甲烷', unit: 'μL/L' },
  { key: 'c2h4', label: '乙烯', unit: 'μL/L' },
  { key: 'c2h6', label: '乙烷', unit: 'μL/L' },
  { key: 'co2', label: '二氧化碳', unit: 'μL/L' },
  { key: 'co', label: '一氧化碳', unit: 'μL/L' },
  { key: 'gas_content', label: '含气量', unit: '%' },
];
const AUX = [
  { key: 'oil_temp', label: '油温', unit: '℃' },
  { key: 'oil_level', label: '油位', unit: '%' },
  { key: 'micro_water', label: '微水', unit: 'mg/L' },
  { key: 'core_current', label: '铁芯接地电流', unit: 'mA' },
  { key: 'clamp_current', label: '夹件接地电流', unit: 'mA' },
];

async function load() {
  try { d.value = await api<Home>('/api/home'); err.value = ''; }
  catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
}
onMounted(load);
watch(() => scope.device, load);
</script>

<template>
  <el-alert v-if="err" type="error" show-icon :closable="false" data-testid="error"
            :title="'数据获取失败：' + err" />

  <!-- ★铭牌缺项：直接在首页报错★（2026-08-14 用户提）
       为什么非要放在首页最上面：这两件事在别处**都只表现为"看起来正常"** ——
         · 缺 voltage_kv → 阈值按最严档判，这一台比同类多报，久了被当噪声忽略；
         · 缺油量/油密度 → 绝对产气速率整条判不了，页面上是一格灰色"不可判"，
           混在一屏绿色里没有人会注意，而★「不可判」不是「合格」★。
       ★只列 blocking，不列 info★ 型号/厂家/投运日期缺了只影响台账显示，
       把它们一起塞进红条，值班员两天就会对这条红条脱敏 —— 与"单元长期停在
       failed"是同一个道理：一个长期亮着的红灯等于没有红灯。 -->
  <el-alert v-if="d && !d.nameplate_gap.ok" type="error" show-icon :closable="false"
            data-testid="nameplate-gap" class="np-gap"
            :title="(d.nameplate_gap.configured ? '铭牌缺项' : '★本台铭牌一项都没填★')
                    + ' —— 有 ' + blockingGaps().length + ' 项会改变判级结果'">
    <ul class="gap-list">
      <li v-for="b in blockingGaps()" :key="b.field">
        <code>{{ b.field }}</code> {{ b.why }}
      </li>
    </ul>
    <div class="gap-fix dim">填在 <code>stack.json</code> 的 <code>devices[].nameplate</code> 里
      —— ★不要编占位值★，编出来的数会让判据算出一个看起来合理的错结果。</div>
  </el-alert>

  <!-- ★首页是全站唯一的双列页★（用户 2026-07-31 要求，参照现场屏）
       左列＝结论区（评分占位 + 智能决策），右列＝数据区（气体 + 油质接地）。
       其余页仍是单列 —— UI_REFERENCE 那条"竖屏必须单列"的硬约束依然有效，
       首页是显式例外：这两列都不宽，1080 下不会被压成碎片。
       ★窄于 820px 自动退回单列★ 现场屏虽然固定 1080，但调试/远程看板会更窄，
       两列硬撑的结果是数字换行成两三行，扫一眼读不出来。 -->
  <div v-if="d" class="home-grid">
    <div class="col">
    <!-- ★评分本该在的位置，放的是报警状态★ -->
    <el-card shadow="never" data-testid="status-card">
      <div class="status">
        <!-- ★disable-transitions 不是嫌它花哨，是它本来就不可能播出来★
             el-tag 默认套一层 `el-zoom-in-center` 过渡，而这套过渡的 CSS
             **根本没进包**（按需引入只带了组件自己的样式）。实测
             `animationName: none`、元素永远停在 `enter-from`：opacity 0、
             width 0 —— DOM 在、innerText 也对，**屏幕上就是没有**。
             首页改双列后左列变窄才暴露出来，但它一直是个哑弹。
             这块显示的是报警/正常，是整页最不能悄悄消失的东西，
             不给它留任何依赖"动画能不能播"的余地。-->
        <el-tag :type="tagType(d)" size="large" effect="dark" disable-transitions
                data-testid="status-tag">
          {{ tagText(d) }}
        </el-tag>
        <div class="st-meta">
          <div class="dim">采集时刻 <span class="mono">{{ d.ts || '—' }}</span></div>
          <div class="dim">未关闭复检工单
            <b :class="{ warn: d.open_reviews > 0 }">{{ d.open_reviews }}</b> 张
          </div>
        </div>
      </div>
      <div class="dim score-note">
        综合评分未实现（模型待定）。★告警活跃时此处不得显示"优秀/正常"★
      </div>
    </el-card>

    <!-- 智能决策 -->
    <el-card shadow="never">
      <template #header>智能决策</template>
      <!-- ★没有结论显示"暂无结论"，绝不显示"正常"★ 没判过 ≠ 判过且正常 -->
      <div class="verdict" data-testid="verdict">
        {{ verdictText(diag()?.decision ?? null) }}
      </div>
      <div v-if="diag()" class="dim vd-detail">
        <div>疑似类型：{{ diag()?.suspected_type || '—' }}</div>
        <div>依据：{{ diag()?.reason || '—' }}</div>
        <div class="mono">{{ diag()?.run_ts }}</div>
      </div>
    </el-card>
    </div>

    <div class="col">
    <el-card shadow="never">
      <template #header>
        <div class="hdr"><span>特征气体</span>
          <span class="dim lg">柱长 = 占危险阈的比例 · 两条竖线 = 注意 / 异常阈</span>
        </div>
      </template>
      <!-- ★掩码对账不一致必须喊出来★ 界面按 alert_limits 重算的电平与采集器
           写进这一行的报警掩码对不上，说明两套口径漂移了，柱子颜色不可信。
           悄悄以界面为准 = 屏幕和系统各说各话，而没人知道。 -->
      <el-alert v-if="d.mask_check.agrees === false" type="warning" show-icon
                :closable="false" data-testid="mask-drift"
                :title="'报警口径不一致：' + (d.mask_check.reason || '')" />
      <GasBars :items="MAIN" :bars="d.bars as any" />
      <div class="gap" />
      <GasBars :items="SUB" :bars="d.bars as any" />

      <!-- ★纸绝缘判据★ IEC 60599 三比值法刻意只用烃类和氢，它判的是**油**的分解，
           判不了纸是否参与。CO/CO2 比值补的正是这个盲区 ——"放电涉及纸绝缘"与
           "同样的放电只在油里"严重程度差一个量级。
           ★分子是 CO，越大越坏★（写成 CO2/CO 判据完全颠倒，见 alert_codes.h）
           绝对值一并列出：低浓度下比值噪声大，但我们**不抑制判定**（抑制正是
           漏报的来源），把 CO/CO2 摆在旁边让人自己折价。 -->
      <!-- ★TDCG 不是总烃★ TDCG = H2+CH4+C2H6+C2H4+C2H2+CO（六种可燃气，含 CO 与 H2），
           总烃只有四种烃。拿四气之和去比 IEEE 的 720/1920/4630 会系统性低估 = 漏报。
           两行并排且都标了气体数，就是为了不让人把它们看成同一个量。 -->
      <div class="ratio" data-testid="tdcg" :data-level="d.tdcg.level"
           :class="'lv-' + d.tdcg.level">
        <span class="r-name">TDCG(可燃气之和)</span>
        <span class="r-val mono">
          {{ d.tdcg.value === null ? '—' : d.tdcg.value.toFixed(1) }}
        </span>
        <span class="r-verdict">{{ tdcgText() }}</span>
        <span class="r-abs dim mono">
          H₂+CH₄+C₂H₆+C₂H₄+C₂H₂+CO · 阈 &gt;{{ d.tdcg.warn }} /
          &gt;{{ d.tdcg.alarm }} / &gt;{{ d.tdcg.danger }}<template
            v-if="d.tdcg.trip != null"> / &gt;{{ d.tdcg.trip }}</template>
        </span>
      </div>

      <div class="ratio" data-testid="cellulose"
           :data-level="d.co_over_co2.level"
           :class="'lv-' + d.co_over_co2.level">
        <span class="r-name">纸绝缘判据 CO/CO<sub>2</sub></span>
        <span class="r-val mono">
          {{ d.co_over_co2.value === null ? '—' : d.co_over_co2.value.toFixed(3) }}
        </span>
        <span class="r-verdict">{{ celluloseText() }}</span>
        <span class="r-abs dim mono">
          CO {{ d.co_over_co2.co ?? '—' }} · CO<sub>2</sub> {{ d.co_over_co2.co2 ?? '—' }}
          · 阈 &gt;{{ d.co_over_co2.warn }} / &gt;{{ d.co_over_co2.alarm }}
        </span>
      </div>
    </el-card>

    <el-card shadow="never">
      <template #header>油质与接地电流</template>
      <!-- ★bars 必须传★ 不传的话每一格都不上色，越限在这块方格里完全看不见 -->
      <PointGrid :items="AUX" :values="d.current as any" :bars="d.bars as any" />
    </el-card>
    </div>
  </div>
</template>

<style scoped>
/* 左列窄、右列宽：左边是结论（短文本），右边是方格阵（要宽度才排得开）。
   align-items:start 让两列各自按内容高度收，不互相拉长。 */
.home-grid { display: grid; grid-template-columns: minmax(300px, 34%) 1fr;
             gap: 12px; align-items: start }
.col { display: flex; flex-direction: column; gap: 12px; min-width: 0 }
@media (max-width: 820px) { .home-grid { grid-template-columns: 1fr } }

.status { display: flex; gap: 16px; align-items: center; flex-wrap: wrap }
/* ★状态标签绝不能被挤没★ flex 默认允许收缩，左列变窄后它被压成 width:0 ——
   标签还在 DOM 里、文字也对，屏幕上就是看不见。这块显示的是报警/正常，
   是整页最不能悄悄消失的东西。render_check [L] 断言它的实际宽度。 */
.status > .el-tag { flex: 0 0 auto }
.st-meta { font-size: 12px; line-height: 1.8; min-width: 0 }
.warn { color: var(--red) }
.score-note { font-size: 11px; margin-top: 10px; line-height: 1.6 }
.verdict { font-size: 18px; font-weight: 600 }
.vd-detail { font-size: 12px; line-height: 1.8; margin-top: 8px }
.gap { height: 10px }
.hdr { display: flex; align-items: baseline; justify-content: space-between; gap: 10px }
.lg { font-size: 11px; white-space: nowrap }

/* 纸绝缘判据行：颜色与柱子同一套报警语义色 */
.ratio { margin-top: 12px; padding: 8px 10px; border-radius: 6px;
         display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap;
         background: var(--panel2); border: 1px solid var(--border) }
.r-name { font-size: 12px }
.r-val { font-size: 17px; font-weight: 600 }
.r-verdict { font-size: 12px }
.r-abs { font-size: 11px; margin-left: auto }
/* ★与 GasBars 同一套四级四色★ TDCG 与 CO/CO2 是特征气体的派生量，
   用的是同一条电平刻度。两处配色若不一致，同一台设备的同一个电平会在屏幕上
   出现两种颜色 —— 值班员会以为是两回事。 */
.ratio.lv-1 { border-color: var(--orange) }
.ratio.lv-1 .r-val, .ratio.lv-1 .r-verdict { color: var(--orange) }
.ratio.lv-2 { border-color: var(--red) }
.ratio.lv-2 .r-val, .ratio.lv-2 .r-verdict { color: var(--red) }
.ratio.lv-3 { border-color: var(--purple); border-width: 2px }
.ratio.lv-3 .r-val, .ratio.lv-3 .r-verdict { color: var(--purple); font-weight: 700 }
/* ★判不了：灰虚线，与"判过且正常"分开★ */
.ratio[data-level="-1"] { border-style: dashed; border-color: var(--disabled) }
.ratio[data-level="-1"] .r-val, .ratio[data-level="-1"] .r-verdict { color: var(--dim) }

/* 铭牌缺项红条 */
.np-gap { margin-bottom: 12px }
.gap-list { margin: 4px 0 0; padding-left: 18px; font-size: 12px; line-height: 1.8 }
.gap-list code, .gap-fix code { font-family: ui-monospace, Menlo, Consolas, monospace }
.gap-fix { font-size: 11px; margin-top: 6px; line-height: 1.7 }
</style>
