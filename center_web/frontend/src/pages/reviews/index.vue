<script setup lang="ts">
/* 复检工单 —— 后端见 center_web/api/reviews.py
 *
 * ★中心侧只读，没有关单按钮★
 * 目标形态是四步双向审批（边缘申请 → 中心通过 → 边缘执行/申请关闭 → 中心通过），
 * 但当前系统不做审批，用户拍板简化成"边缘侧填报数据后自行关闭"。
 * 所以中心不引南向通道，单一事实源仍在边缘 SQLite，两侧状态不会分叉。
 *
 * ⚠️ 已知缺口：**今天全系统没有任何界面能关单** —— acknowledge() 只存在于
 * edge_diagnose/pipeline/storage.py。见 TODO.md「复检工单的闭环流程」。
 * 这个提示要显式写在页面上，否则运维会以为"这里没按钮是我没权限"。
 *
 * ★排序键是 last_ingest_ts（UTC）不是 last_edge_id★
 * edge_id 是每个边缘各自的自增序列，多边缘不可比 —— 排错了"最近未关工单"
 * 第一页就是错的，而复检工单正是漏报的最后一道兜底。
 */
import { ref, onMounted } from 'vue';
import { api, ApiError } from '../../lib/api';
import type { Reviews, ReviewsRows } from '../../lib/types.gen';

const rv = ref<Reviews>({ total: 0, limit: 100, offset: 0, rows: [] });
const err = ref('');

const asRow = (r: unknown) => r as ReviewsRows;

async function load(offset = 0) {
  try {
    rv.value = await api<Reviews>('/api/reviews',
      { limit: rv.value.limit, offset: Math.max(0, offset) });
    err.value = '';
  } catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
}

onMounted(() => load(0));
</script>

<template>
  <div class="page-h">
    <h1>复检工单</h1>
    <div class="dim sub">未关闭的复检项 · 共 {{ rv.total }} 张</div>
  </div>

  <el-alert v-if="err" type="error" show-icon :closable="false" data-testid="error"
            :title="'数据获取失败：' + err" style="margin-bottom: 14px" />

  <!-- ★把"为什么没有关单按钮"直说★，否则会被当成权限问题 -->
  <el-alert type="info" show-icon :closable="false" style="margin-bottom: 14px"
            title="中心侧只读：关单在边缘侧完成（填报数据后关闭）。目前全系统尚无关单界面，
                   需在边缘盒子上调用 acknowledge()，详见 TODO.md「复检工单的闭环流程」。" />

  <el-card shadow="never">
    <el-table :data="rv.rows" size="small" max-height="62vh" data-testid="review-rows">
      <el-table-column prop="station_id" label="站点" width="110" />
      <el-table-column prop="transformer_id" label="变压器" width="110" />
      <el-table-column label="状态" width="100">
        <template #default="{ row }">
          <el-tag type="danger" size="small" effect="dark" disable-transitions
            >{{ asRow(row).status }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="复检项" min-width="300">
        <template #default="{ row }"><span class="mono">{{ asRow(row).item_id }}</span></template>
      </el-table-column>
      <el-table-column label="触发时刻" width="190">
        <!-- ★这是边缘 Python 写的本地时间字符串，只作展示，不用于排序★ -->
        <template #default="{ row }">
          <span class="mono dim">{{ asRow(row).last_event_ts }}</span></template>
      </el-table-column>
      <el-table-column label="中心接收(UTC)" width="200">
        <template #default="{ row }">
          <span class="mono dim">{{ asRow(row).last_ingest_ts }}</span></template>
      </el-table-column>
    </el-table>

    <div class="pager">
      <el-pagination background layout="total, prev, next" :total="rv.total"
                     :page-size="rv.limit" :current-page="Math.floor(rv.offset / rv.limit) + 1"
                     @current-change="(p: number) => load((p - 1) * rv.limit)" />
    </div>
  </el-card>
</template>

<style scoped>
.page-h { margin-bottom: 18px }
.page-h h1 { margin: 0; font-size: 22px; font-weight: 600; letter-spacing: .5px }
.page-h .sub { font-size: 12px; margin-top: 4px }
.pager { display: flex; justify-content: flex-end; padding-top: 10px }
</style>
