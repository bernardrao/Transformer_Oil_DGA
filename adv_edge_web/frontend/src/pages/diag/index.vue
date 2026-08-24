<script setup lang="ts">
/* 诊断 —— 三比值 + 产气速率 + 最近结论 + 未关闭复检单。后端见 api/diag.py
 *
 * ★这一页全是"判过没有"的问题，所以每个格子都必须能表达三种状态★
 *   ① 判过、超了      → 语义色 + 具体数
 *   ② 判过、没超      → 绿 / "正常"
 *   ③ ★没判★         → 灰 + **说明为什么**（缺气体 / 没有基线 / 缺铭牌油量）
 * ③ 渲染成 ② 就是漏报，而且是这一页最容易犯的错：一屏"正常"里混着几个
 * 其实没算的格子，没有人看得出来。所以后端每个不可判的点都带 reason，
 * 这里**逐条把 reason 显示出来**，不折叠、不省略。
 *
 * ★"比值法未给出倾向" ≠ 正常★
 * `code` 为 null 的含义是三个比值落不进 IEC 60599 表里任何一条规则 ——
 * 低浓度时非常常见（现网三台此刻就是）。写成"正常"是把"没判过"说成"合格"。
 */
import { ref, onMounted, watch } from 'vue';
import { api, ApiError, scope } from '../../lib/api';
import type { Diag } from '../../lib/types.gen';

const d = ref<Diag | null>(null);
const err = ref('');

async function load() {
  try { d.value = await api<Diag>('/api/diag'); err.value = ''; }
  catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
}
onMounted(load);
watch(() => scope.device, load);

/* 四个窗口。★不是同一个量的四种写法★（见 rate_baseline.py 顶部）：
   浓度增长率只除时间；相对产气速率再除一次基线浓度；绝对产气速率再乘一次
   该台油体积，把浓度换算成真实产气量。所以四张表并排、各自标单位与出处。 */
const WINDOWS = [
  { key: 'daily', label: '日增速', src: 'IEEE C57.104' },
  { key: 'monthly', label: '月增速', src: 'IEEE C57.104' },
  { key: 'relative_monthly', label: '相对产气速率', src: 'DL/T 722-2014' },
  { key: 'absolute_gas', label: '绝对产气速率', src: 'DL/T 722-2014 · ★按台算，要铭牌油量★' },
] as const;

const GAS_LABEL: Record<string, string> = {
  h2: '氢气', ch4: '甲烷', c2h6: '乙烷', c2h4: '乙烯', c2h2: '乙炔',
  co: '一氧化碳', co2: '二氧化碳', tdcg: 'TDCG(6气)', total_hc: '总烃(4气)',
};

/* 电平 → 类名。★与 GasBars 同一套四级色★ —— 同一个"注意"在柱子上是橙、
   在这里是黄的话，值班员会以为是两种状态。-1 是"不可判"，灰。 */
const LV: Record<number, string> = { 2: 'lv-alarm', 1: 'lv-warn', 0: 'lv-ok', [-1]: 'lv-none' };
const lvClass = (n: number | null | undefined) =>
  n === null || n === undefined ? 'lv-none' : (LV[n] ?? 'lv-alarm');
const LV_WORD: Record<number, string> = { 2: '告警', 1: '注意', 0: '正常', [-1]: '不可判' };

const rows = (w: string) => {
  const o = ((d.value?.rates as any) || {})[w] || {};
  return Object.keys(o).sort().map((k) => ({ key: k, ...o[k] }));
};
const worst = (w: string) => ((d.value?.rates as any) || {})[w + '_worst'] ?? -1;

const fx = (v: number | null | undefined, n = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? '—' : Number(v).toFixed(n);
</script>

<template>
  <div class="page-h">
    <h1>诊断</h1>
    <div class="dim sub">IEC 60599 三比值 · 四窗口产气速率 · 复检单</div>
  </div>

  <el-alert v-if="err" type="error" show-icon :closable="false" data-testid="error"
            :title="'数据获取失败：' + err" />

  <template v-if="d">
    <!-- ── 最近一次判别结论 ───────────────────────────────────────────── -->
    <el-card shadow="never" data-testid="latest-diagnosis">
      <template #header>最近一次判别</template>
      <!-- ★没有结论时说"暂无"，绝不留白也绝不写"正常"★ -->
      <div v-if="!d.latest_diagnosis" class="none-note dim" data-testid="diag-none">
        暂无判别结论 —— 判别服务可能尚未对这台跑过。★这不等于"正常"★
      </div>
      <div v-else class="kv">
        <div><span class="k dim">结论</span>
          <span class="v" :class="(d.latest_diagnosis as any).decision === 'NORMAL' ? 'lv-ok' : 'lv-warn'">
            {{ (d.latest_diagnosis as any).decision === 'NORMAL' ? '正常' : '需复检' }}</span></div>
        <div><span class="k dim">分支</span><span class="v mono">{{ (d.latest_diagnosis as any).route || '—' }}</span></div>
        <div><span class="k dim">嫌疑类型</span><span class="v">{{ (d.latest_diagnosis as any).suspected_type || '—' }}</span></div>
        <div><span class="k dim">任务</span><span class="v mono">{{ (d.latest_diagnosis as any).job_type }}</span></div>
        <div class="wide"><span class="k dim">依据</span><span class="v">{{ (d.latest_diagnosis as any).reason || '—' }}</span></div>
        <div class="wide"><span class="k dim">运行时刻</span>
          <span class="v mono">{{ (d.latest_diagnosis as any).run_ts }}</span>
          <span class="dim">（依据采样 {{ (d.latest_diagnosis as any).reading_ts || '—' }}）</span></div>
      </div>
    </el-card>

    <!-- ── 三比值 ─────────────────────────────────────────────────────── -->
    <el-card shadow="never" data-testid="ratios">
      <template #header>IEC 60599 三比值</template>
      <div v-if="!(d.ratios as any).available" class="none-note dim" data-testid="ratio-unavail">
        不可判：{{ (d.ratios as any).reason }}
      </div>
      <template v-else>
        <div class="ratios">
          <div class="r"><span class="rn dim">C₂H₂ / C₂H₄</span><span class="rv mono">{{ fx((d.ratios as any).r1, 3) }}</span></div>
          <div class="r"><span class="rn dim">CH₄ / H₂</span><span class="rv mono">{{ fx((d.ratios as any).r2, 3) }}</span></div>
          <div class="r"><span class="rn dim">C₂H₄ / C₂H₆</span><span class="rv mono">{{ fx((d.ratios as any).r3, 3) }}</span></div>
        </div>
        <!-- ★落不进表里 ≠ 正常★ 见文件头 -->
        <div v-if="!(d.ratios as any).code" class="verdict lv-none" data-testid="ratio-nocode">
          比值法未给出倾向 —— 三个比值不落在 IEC 60599 表的任何一条规则上
          （低浓度时常见）。<b>这不是"正常"</b>，只是这一种方法没有结论。
        </div>
        <div v-else class="verdict lv-warn" data-testid="ratio-code">
          倾向：<b class="mono">{{ (d.ratios as any).code }}</b> {{ (d.ratios as any).name }}
        </div>
      </template>
    </el-card>

    <!-- ── 产气速率：四个窗口 ─────────────────────────────────────────── -->
    <el-card v-if="(d.rates as any).available === false" shadow="never">
      <template #header>产气速率</template>
      <div class="none-note dim" data-testid="rates-unavail">不可判：{{ (d.rates as any).reason }}</div>
    </el-card>
    <el-card v-for="w in WINDOWS" v-else :key="w.key" shadow="never"
             :data-testid="'rate-' + w.key">
      <template #header>
        <span>{{ w.label }}</span>
        <span class="dim src">{{ w.src }}</span>
        <span class="badge" :class="lvClass(worst(w.key))">{{ LV_WORD[worst(w.key)] ?? '告警' }}</span>
      </template>
      <table class="rt">
        <thead><tr><th>点位</th><th>本窗速率</th><th>注意</th><th>告警</th><th>状态</th><th>说明</th></tr></thead>
        <tbody>
          <tr v-for="r in rows(w.key)" :key="r.key" :data-point="r.key" :data-level="r.level">
            <td>{{ GAS_LABEL[r.key] || r.key }}</td>
            <td class="mono num" :class="lvClass(r.level)">
              {{ fx(r.shown, 3) }}<span class="dim u">{{ r.unit }}</span>
            </td>
            <td class="mono num dim">{{ fx(r.warn, 3) }}</td>
            <td class="mono num dim">{{ fx(r.alarm, 3) }}</td>
            <td><span class="badge" :class="lvClass(r.level)">{{ LV_WORD[r.level] ?? '告警' }}</span></td>
            <!-- ★不可判的原因必须逐条露出来★ 折叠起来就等于把"没算"伪装成"没超" -->
            <td class="why dim">{{ r.reason }}</td>
          </tr>
        </tbody>
      </table>
    </el-card>

    <!-- ── 复检单 ─────────────────────────────────────────────────────── -->
    <el-card shadow="never" data-testid="reviews">
      <template #header>
        未关闭复检单
        <span class="badge" :class="(d.open_reviews as any).length ? 'lv-warn' : 'lv-ok'">
          {{ (d.open_reviews as any).length }}
        </span>
      </template>
      <!-- ★速率判据的结论只在这里露头★ 它不占报警掩码的位（采集器无状态，
           算不了速率），所以这张表是速率结论唯一的出口。见 rate_baseline.py -->
      <div v-if="!(d.open_reviews as any).length" class="dim">当前没有未关闭的复检单。</div>
      <table v-else class="rt">
        <thead><tr><th>单号</th><th>项</th><th>时刻</th><th>状态</th><th>备注</th></tr></thead>
        <tbody>
          <tr v-for="r in (d.open_reviews as any)" :key="r.id">
            <td class="mono">{{ r.id }}</td>
            <td class="mono">{{ r.item_id }}</td>
            <td class="mono">{{ r.event_ts }}</td>
            <td><span class="badge lv-warn">{{ r.status }}</span></td>
            <td class="why dim">{{ r.note || '—' }}</td>
          </tr>
        </tbody>
      </table>
    </el-card>

    <div class="dim ts">采集时刻 <span class="mono">{{ d.reading_ts || '—' }}</span></div>
  </template>
</template>

<style scoped>
.el-card { margin-bottom: 12px }
.src { font-size: 11px; margin-left: 8px }
.ts { font-size: 11px; margin-top: 6px }
.none-note { font-size: 13px; line-height: 1.7 }

.kv { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 14px }
.kv .wide { grid-column: 1 / -1 }
.k { display: inline-block; width: 68px; font-size: 12px }
.v { font-size: 13px }

.ratios { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px }
.r { display: flex; flex-direction: column; gap: 2px; padding: 8px 10px;
     border-radius: 6px; background: var(--panel2) }
.rn { font-size: 11px }
.rv { font-size: 18px; font-weight: 600 }
.verdict { margin-top: 10px; padding: 8px 10px; border-radius: 6px;
           font-size: 13px; line-height: 1.7; border: 1px solid var(--border) }

.rt { width: 100%; border-collapse: collapse; font-size: 12px }
.rt th { text-align: left; font-weight: 500; color: var(--text-2);
         border-bottom: 1px solid var(--border); padding: 5px 6px }
.rt td { padding: 5px 6px; border-bottom: 1px solid var(--border) }
.rt .num { text-align: right; white-space: nowrap }
.rt .u { font-size: 10px; margin-left: 3px }
.why { font-size: 11px; line-height: 1.5 }

.badge { display: inline-block; padding: 1px 7px; border-radius: 999px;
         font-size: 11px; margin-left: 6px; border: 1px solid currentColor }
/* ★与 GasBars 同一套四级色★ 同一个电平在两处不同色 = 值班员当成两回事 */
.lv-ok    { color: var(--green) }
.lv-warn  { color: var(--orange) }
.lv-alarm { color: var(--red) }
/* ★不可判是灰，绝不是绿★ 绿的含义是"判过且合格" */
.lv-none  { color: var(--dim) }

@media (max-width: 700px) {
  .kv { grid-template-columns: 1fr }
  .ratios { grid-template-columns: 1fr }
}
</style>
