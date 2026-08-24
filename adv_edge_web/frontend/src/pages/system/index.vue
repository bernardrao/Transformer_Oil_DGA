<script setup lang="ts">
/* 系统 —— 后端见 adv_edge_web/api/system.py
 *
 * ★这一页是"北向有没有在走"的唯一可视化入口★
 * 环头 seq 与 upload_cursor 的差值 = 还没上送到中心的条数。
 * 它一直涨说明北向堵了 —— 而采集器、页面、broker 全都"看起来正常"，
 * 这正是已修的那次 MQTT 静默中断的表现（见 TODO）。
 */
import { ref, onMounted } from 'vue';
import { apiNoScope, ApiError } from '../../lib/api';
import { tagText, tagType } from '../../lib/display';
import type { System } from '../../lib/types.gen';

const d = ref<System | null>(null);
const err = ref('');

/* ★el-table 的插槽 row 是 DefaultRow，标不上具体类型★
   Element Plus 没有把行类型泛型化，所以要显式收窄 —— 与 center_web 同一手法。 */
type DevRow = { device_id: string; ts: string | null;
                event_warn: number; event_alarm: number };
const asDev = (r: unknown) => r as DevRow;
onMounted(async () => {
  try { d.value = await apiNoScope<System>('/api/system'); }
  catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
});
</script>

<template>
  <div class="page-h"><h1>系统</h1><div class="dim sub">采集通道与北向水位</div></div>

  <el-alert v-if="err" type="error" show-icon :closable="false" data-testid="error"
            :title="'数据获取失败：' + err" />

  <template v-if="d">
    <el-card shadow="never">
      <template #header>采集通道</template>
      <el-table :data="(d.devices as any[])" size="small" data-testid="dev-rows">
        <el-table-column prop="device_id" label="设备" min-width="180" />
        <el-table-column label="最近上报" min-width="180">
          <template #default="{ row }"><span class="mono dim">{{ asDev(row).ts || '—' }}</span></template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <!-- ★disable-transitions★ 见 pages/index.vue 里的长注释：
                 el-zoom-in-center 的 CSS 没进包，不加这个标签永远 opacity:0 -->
            <el-tag :type="tagType(asDev(row))" size="small" effect="dark" disable-transitions
              >{{ tagText(asDev(row)) }}</el-tag>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <el-card shadow="never">
      <template #header>北向水位</template>
      <div class="kv">
        <div><span class="dim">环头 seq</span><b class="mono">{{ d.ring_head_seq ?? '—' }}</b></div>
        <div v-for="(v, k) in (d.upload_cursor as any)" :key="k">
          <span class="dim">已上送 {{ k }}</span><b class="mono">{{ v }}</b>
        </div>
      </div>
      <div class="dim note">
        ★环头与游标的差值持续变大 = 北向堵了★，而各进程都会显示正常。
      </div>
    </el-card>

    <el-card shadow="never">
      <template #header>缓存 schema</template>
      <div class="kv">
        <div><span class="dim">版本</span><b class="mono">{{ (d.meta as any).cache_schema_version }}</b></div>
      </div>
      <!-- 冻结列清单是该盒子的解码权威，排查错位问题时要看它 -->
      <pre class="cols mono">{{ (d.meta as any).cache_columns }}</pre>
    </el-card>
  </template>
</template>

<style scoped>
.page-h h1 { margin: 0; font-size: 20px; font-weight: 600 }
.page-h .sub { font-size: 12px; margin-top: 4px }
.kv { display: flex; flex-wrap: wrap; gap: 10px 22px; font-size: 13px }
.kv b { margin-left: 8px }
.note { font-size: 11px; margin-top: 10px }
.cols { margin: 10px 0 0; padding: 10px; font-size: 11px; line-height: 1.6;
        white-space: pre-wrap; word-break: break-all;
        background: var(--panel2); border: 1px solid var(--border); border-radius: 4px }
</style>
