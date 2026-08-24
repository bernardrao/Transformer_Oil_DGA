<script setup lang="ts">
/* 总览页 —— 后端见 center_web/api/overview.py
 *
 * ★读取行数 = 台数，与历史长度无关★
 * 所有数字都来自 center.current_state（每台一行），绝不扫历史表。
 *
 * ★轮询，不用 SSE★：数千台推流不现实，总览要的是"多少台在报警"这个汇总数。
 * 这与边缘侧正好相反（边缘是少量设备全量推送），别照搬那边的范式。
 *
 * ★所有筛选/分页都在服务端★：没有"取回全部再前端筛"的做法。
 */
import { ref, reactive, computed, onMounted, onUnmounted } from 'vue';
import { api, ApiError } from '../lib/api';
import { num, tagText, tagType } from '../lib/display';
import type { Overview, Stations, StationsItem, Transformers, TransformersRows }
  from '../lib/types.gen';

const POLL_MS = 10_000;

const ov = ref<Overview | null>(null);
const stations = ref<Stations>([]);
const tx = ref<Transformers>({ total: 0, limit: 100, offset: 0, rows: [] });
const err = ref('');
const f = reactive({ station: '', status: '', q: '' });

async function loadSummary() {
  try {
    ov.value = await api<Overview>('/api/overview');
    stations.value = await api<Stations>('/api/stations');
    err.value = '';
  } catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
}

async function loadTx(offset = 0) {
  try {
    tx.value = await api<Transformers>('/api/transformers', {
      limit: tx.value.limit, offset: Math.max(0, offset),
      station: f.station, status: f.status, q: f.q,
    });
    err.value = '';
  } catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
}

let timer: ReturnType<typeof setInterval>;
onMounted(() => { loadSummary(); loadTx(0); timer = setInterval(loadSummary, POLL_MS); });
onUnmounted(() => clearInterval(timer));

function filterBy(status: string) { f.status = status; loadTx(0); }
function drill(stationId: string) { f.station = stationId; loadTx(0); }

/* ★el-table 的插槽 row 恒为 DefaultRow★
   Element Plus 的表格没有对行类型做泛型化，插槽里拿不到我们的行类型 ——
   这是它类型安全的一个缺口，而且正好落在管理后台用得最多的组件上。
   用显式收窄函数把类型接回来：显式一次转换，好过整片 any。 */
const asStation = (r: unknown) => r as StationsItem;
const asTx = (r: unknown) => r as TransformersRows;

const CARDS = computed(() => [
  { n: ov.value?.total,        label: '在监变压器', cls: '',        status: '' },
  { n: ov.value?.alarm,        label: '告警(二级)', cls: 'c-red',    status: 'alarm' },
  { n: ov.value?.warn_only,    label: '注意(一级)', cls: 'c-yellow', status: 'warn' },
  { n: ov.value?.normal,       label: '正常',       cls: 'c-green',  status: 'normal' },
  { n: ov.value?.open_reviews, label: '未关复检单', cls: 'c-blue',   status: '' },
]);
</script>

<template>
  <div class="page-h">
    <h1>总览</h1>
    <div class="dim sub">全部在监变压器的当前状态 · 数据时刻
      <span class="mono">{{ ov?.latest_ts ?? '—' }}</span></div>
  </div>

  <el-alert v-if="err" type="error" show-icon :closable="false" data-testid="error"
            :title="'数据获取失败：' + err" style="margin-bottom: 14px" />

  <!-- 汇总卡片 -->
  <div class="cards" data-testid="cards">
    <el-card v-for="c in CARDS" :key="c.label" shadow="hover" class="card"
             @click="c.status && filterBy(c.status)">
      <div class="num mono" :class="c.cls" data-testid="card-num">{{ c.n ?? '—' }}</div>
      <div class="lab dim">{{ c.label }}</div>
    </el-card>
  </div>


  <!-- 站点 -->
  <el-card shadow="never" style="margin-bottom: 14px">
    <template #header><span>站点</span></template>
    <el-table :data="stations" size="small" @row-click="(r: unknown) => drill(asStation(r).station_id)">
      <el-table-column prop="company_id" label="公司" width="160" />
      <el-table-column prop="station_id" label="站点" width="160" />
      <el-table-column prop="total" label="台数" width="100" align="right" />
      <el-table-column label="告警" width="100" align="right">
        <template #default="{ row }"><span class="c-red">{{ asStation(row).alarm || '—' }}</span></template>
      </el-table-column>
      <el-table-column label="注意" width="100" align="right">
        <!-- ★字段是 warn_only 不是 warn★（alarm 是 warn 的子集，这里是"仅注意"） -->
        <template #default="{ row }"><span class="c-yellow">{{ asStation(row).warn_only || '—' }}</span></template>
      </el-table-column>
      <el-table-column />
    </el-table>
  </el-card>

  <!-- 变压器（服务端分页） -->
  <el-card shadow="never">
    <template #header>
      <div class="hdr">
        <span>变压器</span>
        <div class="filters">
          <el-tag v-if="f.station" closable size="small" disable-transitions
                  @close="f.station = ''; loadTx(0)">
            站点 {{ f.station }}
          </el-tag>
          <el-select v-model="f.status" size="small" style="width: 120px"
                     placeholder="全部状态" @change="loadTx(0)">
            <el-option value="" label="全部状态" />
            <el-option value="alarm" label="仅告警" />
            <el-option value="warn" label="仅注意" />
            <el-option value="normal" label="仅正常" />
          </el-select>
          <el-input v-model="f.q" size="small" style="width: 150px" placeholder="变压器编号"
                    clearable @keyup.enter="loadTx(0)" @clear="loadTx(0)" />
        </div>
      </div>
    </template>

    <el-table :data="tx.rows" size="small" max-height="46vh" data-testid="tx-rows">
      <el-table-column prop="station_id" label="站点" width="120" />
      <el-table-column prop="transformer_id" label="变压器" width="110" />
      <el-table-column label="状态" width="90">
        <template #default="{ row }">
          <el-tag :type="tagType(asTx(row))" size="small" effect="dark" disable-transitions
            >{{ tagText(asTx(row)) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="H₂" width="110" align="right">
        <template #default="{ row }"><span class="mono">{{ num(asTx(row).h2) }}</span></template>
      </el-table-column>
      <!-- ★乙炔单列★：最关键的单一指标，不能埋进弹窗 -->
      <el-table-column label="C₂H₂" width="110" align="right">
        <template #default="{ row }">
          <span class="mono" :class="{ 'c-red': asTx(row).c2h2 }">{{ num(asTx(row).c2h2) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="油温" width="100" align="right">
        <template #default="{ row }"><span class="mono">{{ num(asTx(row).oil_temp, 1) }}</span></template>
      </el-table-column>
      <el-table-column label="时刻" min-width="220">
        <template #default="{ row }"><span class="mono dim">{{ asTx(row).ts }}</span></template>
      </el-table-column>
    </el-table>

    <div class="pager">
      <el-pagination background layout="total, prev, next" :total="tx.total"
                     :page-size="tx.limit" :current-page="Math.floor(tx.offset / tx.limit) + 1"
                     @current-change="(p: number) => loadTx((p - 1) * tx.limit)" />
    </div>
  </el-card>
</template>

<style scoped>
.page-h { margin-bottom: 18px }
.page-h h1 { margin: 0; font-size: 22px; font-weight: 600; letter-spacing: .5px }
.page-h .sub { font-size: 12px; margin-top: 4px }
.cards { display: grid; grid-template-columns: repeat(5, 1fr); gap: 14px; margin-bottom: 16px }
.card { cursor: pointer; transition: border-color .15s }
.card:hover { border-color: var(--border-hi) !important }
.num { font-size: 30px; font-weight: 600; line-height: 1.1 }
.lab { font-size: 12px; margin-top: 6px }
.c-red { color: var(--red) } .c-yellow { color: var(--yellow) }
.c-green { color: var(--green) } .c-blue { color: var(--blue) }
.hdr { display: flex; align-items: center }
.filters { margin-left: auto; display: flex; gap: 8px; align-items: center }
.pager { display: flex; justify-content: flex-end; padding-top: 10px }
</style>
