<script setup lang="ts">
/* 油温油位 —— 后端见 adv_edge_web/api/oil.py */
import { ref, onMounted, watch } from 'vue';
import { api, ApiError, scope } from '../../lib/api';
import { num } from '../../lib/display';
import PointGrid from '../../components/PointGrid.vue';
import TrendChart from '../../components/TrendChart.vue';
import type { Oil } from '../../lib/types.gen';

const HOURS = [
  { v: 24, label: '最近一天' }, { v: 72, label: '最近三天' },
  { v: 168, label: '最近一周' }, { v: 720, label: '最近一个月' },
];
const ITEMS = [
  { key: 'oil_temp', label: '油温', unit: '℃' },
  { key: 'oil_level', label: '油位', unit: '%' },
  { key: 'oil_temp_top', label: '顶层油温', unit: '℃' },
  { key: 'oil_temp_bottom', label: '底层油温', unit: '℃' },
  { key: 'winding_temp', label: '绕组温度', unit: '℃' },
  { key: 'ambient_temp', label: '环境温度', unit: '℃' },
  { key: 'ambient_humidity', label: '环境湿度', unit: '%RH' },
];

/* ★按单位分图★ 温度与百分比不能共用一根 y 轴：油位 0~100 会把 20~80℃
   的油温压成一条几乎水平的线，看上去像"油温非常稳定"，而那只是坐标轴的错觉。 */
const TEMPS = ITEMS.filter((i) => i.unit === '℃')
                   .map((i) => ({ key: i.key, label: i.label }));
const PCTS = [
  { key: 'oil_level', label: '油位' },
  { key: 'ambient_humidity', label: '环境湿度' },
];

const d = ref<Oil | null>(null);
const err = ref('');
const hours = ref(24);

async function load() {
  try { d.value = await api<Oil>('/api/oil', { hours: hours.value }); err.value = ''; }
  catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
}
onMounted(load);
watch(() => scope.device, load);
</script>

<template>
  <div class="page-h"><h1>油温油位</h1><div class="dim sub">油温/油位与温湿度环境量（噪声归入局放子系统）</div></div>

  <el-alert v-if="err" type="error" show-icon :closable="false" data-testid="error"
            :title="'数据获取失败：' + err" />

  <template v-if="d">
    <el-card shadow="never">
      <template #header>当前值</template>
      <PointGrid :items="ITEMS" :values="d.current as any" :bars="(d as any).bars" :digits="2" />
      <div class="dim ts">采集时刻 <span class="mono">{{ (d.current as any)?.ts || '—' }}</span></div>
    </el-card>

    <el-card shadow="never">
      <template #header>
        <div class="hdr"><span>历史趋势</span>
          <el-select v-model="hours" size="small" style="width: 140px"
                     data-testid="hours" @change="load">
            <el-option v-for="h in HOURS" :key="h.v" :value="h.v" :label="h.label" />
          </el-select>
        </div>
      </template>
      <!-- ★曲线断开处 = 那段没有数据★，不是温度掉到 0 -->
      <div class="chart-lbl dim">温度（℃）</div>
      <TrendChart :rows="(d.trend as any).rows" :series="TEMPS" :height="230" unit="℃" />
      <div class="chart-lbl dim">油位与湿度（%）—— 同为百分比，但不是同一种量</div>
      <TrendChart :rows="(d.trend as any).rows" :series="PCTS" :height="180" unit="%" />

      <!-- ★桶内全 NULL 就是 NULL★ 表格里显示 —，不补 0 -->
      <el-table :data="(d.trend as any).rows" size="small" max-height="36vh"
                data-testid="trend-rows">
        <el-table-column label="时刻" width="180">
          <template #default="{ row }"><span class="mono dim">{{ row.ts }}</span></template>
        </el-table-column>
        <el-table-column v-for="it in ITEMS" :key="it.key" :label="it.label" min-width="110">
          <template #default="{ row }">{{ num(row[it.key], 2) }}</template>
        </el-table-column>
      </el-table>
      <div class="dim ts">
        桶宽 {{ (d.trend as any).bucket_sec }} 秒 · 共 {{ (d.trend as any).rows.length }} 桶
      </div>
    </el-card>
  </template>
</template>

<style scoped>
.page-h h1 { margin: 0; font-size: 20px; font-weight: 600 }
.page-h .sub { font-size: 12px; margin-top: 4px }
.hdr { display: flex; align-items: center; justify-content: space-between }
.ts { font-size: 11px; margin-top: 10px }
.chart-lbl { font-size: 12px; margin: 8px 0 4px }
</style>
