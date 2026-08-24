<script setup lang="ts">
/* 油中气体 —— 后端见 adv_edge_web/api/gas.py */
import { computed, ref, onMounted, watch } from 'vue';
import { api, ApiError, scope } from '../../lib/api';
import { num } from '../../lib/display';
import PointGrid from '../../components/PointGrid.vue';
import TrendChart from '../../components/TrendChart.vue';
import type { Gas } from '../../lib/types.gen';

const HOURS = [
  { v: 24, label: '最近一天' }, { v: 72, label: '最近三天' },
  { v: 168, label: '最近一周' }, { v: 720, label: '最近一个月' },
];
const ITEMS = [
  { key: 'h2', label: '氢气', unit: 'μL/L' },
  { key: 'ch4', label: '甲烷', unit: 'μL/L' },
  { key: 'c2h6', label: '乙烷', unit: 'μL/L' },
  { key: 'c2h4', label: '乙烯', unit: 'μL/L' },
  { key: 'c2h2', label: '乙炔', unit: 'μL/L' },
  { key: 'total_hc', label: '总烃', unit: 'μL/L' },
  { key: 'co', label: '一氧化碳', unit: 'μL/L' },
  { key: 'co2', label: '二氧化碳', unit: 'μL/L' },
  { key: 'o2', label: '氧气', unit: 'μL/L' },
  { key: 'n2', label: '氮气', unit: 'μL/L' },
  { key: 'micro_water', label: '微水', unit: 'mg/L' },
  { key: 'gas_content', label: '含气量', unit: '%' },
];

/* 曲线只画 μL/L 这一组。★不同单位不许共用一根 y 轴★ ——
   微水(mg/L)、含气量(%) 与气体浓度画在一起，纵坐标就没有任何含义了，
   而图看上去完全正常。它们的数值在下面的表里，一个不少。 */
const PLOTTABLE = ITEMS.filter((i) => i.unit === 'μL/L');
/* 默认这五条：IEC 60599 三比值用到的那几个特征气体 + 总烃。
   不默认全选 —— 十条曲线叠在 1080 宽的竖屏上谁也看不清。 */
const DEFAULT_SERIES = ['h2', 'ch4', 'c2h4', 'c2h2', 'total_hc'];

const d = ref<Gas | null>(null);
const err = ref('');
const hours = ref(24);
const picked = ref<string[]>([...DEFAULT_SERIES]);
const chartSeries = computed(() =>
  PLOTTABLE.filter((i) => picked.value.includes(i.key))
           .map((i) => ({ key: i.key, label: i.label })));

async function load() {
  try { d.value = await api<Gas>('/api/gas', { hours: hours.value }); err.value = ''; }
  catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
}
onMounted(load);
watch(() => scope.device, load);
</script>

<template>
  <div class="page-h"><h1>油中气体</h1><div class="dim sub">特征气体与油质在线监测</div></div>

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
      <div class="pick">
        <el-select v-model="picked" multiple collapse-tags collapse-tags-tooltip
                   size="small" style="width: 100%" placeholder="选择曲线"
                   data-testid="series-pick">
          <el-option v-for="it in PLOTTABLE" :key="it.key"
                     :value="it.key" :label="it.label" />
        </el-select>
      </div>
      <!-- ★曲线断开处 = 那段没有数据★，不是浓度掉到 0。见 TrendChart 文件头 -->
      <TrendChart v-if="chartSeries.length" :rows="(d.trend as any).rows"
                  :series="chartSeries" :height="260" unit="μL/L" />
      <div v-else class="dim ts">未选择曲线</div>
      <div class="dim ts">
        微水(mg/L)、含气量(%) 单位不同，未画进曲线，数值见下表。
      </div>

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
.pick { margin-bottom: 10px }
</style>
