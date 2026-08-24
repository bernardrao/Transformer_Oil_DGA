<script setup lang="ts">
/* 铁芯夹件 —— 后端见 adv_edge_web/api/core.py */
import { ref, onMounted, watch } from 'vue';
import { api, ApiError, scope } from '../../lib/api';
import { num } from '../../lib/display';
import PointGrid from '../../components/PointGrid.vue';
import TrendChart from '../../components/TrendChart.vue';
import type { Core } from '../../lib/types.gen';

const HOURS = [
  { v: 24, label: '最近一天' }, { v: 72, label: '最近三天' },
  { v: 168, label: '最近一周' }, { v: 720, label: '最近一个月' },
];
const ITEMS = [
  { key: 'core_current', label: '铁芯接地电流', unit: 'mA' },
  { key: 'clamp_current', label: '夹件接地电流', unit: 'mA' },
];

/* 两条都是 mA，可以共用一根 y 轴 */
const SERIES = ITEMS.map((i) => ({ key: i.key, label: i.label }));

const d = ref<Core | null>(null);
const err = ref('');
const hours = ref(24);

async function load() {
  try { d.value = await api<Core>('/api/core', { hours: hours.value }); err.value = ''; }
  catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
}
onMounted(load);
watch(() => scope.device, load);
</script>

<template>
  <div class="page-h"><h1>铁芯夹件</h1><div class="dim sub">接地电流监测 · 参考现场此两路常未接线，未接即显示 —</div></div>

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
      <!-- ★曲线断开处 = 那段没有数据★，不是接地电流降到 0 —— 后者是好事，
           前者是传感器掉线，把它画成 0 等于把一次失联显示成"一切正常" -->
      <TrendChart :rows="(d.trend as any).rows" :series="SERIES" :height="240" unit="mA" />

      <!-- ★桶内全 NULL 就是 NULL★ 表格里显示 —，不补 0 -->
      <el-table :data="(d.trend as any).rows" size="small" max-height="40vh"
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
</style>
