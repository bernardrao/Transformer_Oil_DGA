<script setup lang="ts">
/* 负荷 —— 后端见 adv_edge_web/api/load.py
 * ★与局放/振动不同：数据库列已经留好了，缺的只是采集点位★
 * 而且这几个点名是**推定**的（没有「负荷」页的照片），所以刻意不接模拟源 ——
 * 接一组编出来的值，页面就会显示一套看起来很真的负荷数据。
 */
import { ref, onMounted } from 'vue';
import { apiNoScope, ApiError } from '../../lib/api';
import Unavailable from '../../components/Unavailable.vue';
import type { Load } from '../../lib/types.gen';

const d = ref<Load | null>(null);
const err = ref('');
onMounted(async () => {
  try { d.value = await apiNoScope<Load>('/api/load'); }
  catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
});
</script>

<template>
  <div class="page-h"><h1>负荷</h1>
    <div class="dim sub">负荷电流 / 有功 / 负载率</div></div>

  <el-alert v-if="err" type="error" show-icon :closable="false" data-testid="error"
            :title="'数据获取失败：' + err" />

  <Unavailable v-if="d && !d.available" :subsystem="d.subsystem" :reason="d.reason">
    <div class="cols">
      <div class="ct dim">数据库已预留的列</div>
      <span v-for="c in (d.reserved_columns as any[])" :key="c" class="col mono">{{ c }}</span>
    </div>
  </Unavailable>
</template>

<style scoped>
.page-h h1 { margin: 0; font-size: 20px; font-weight: 600 }
.page-h .sub { font-size: 12px; margin-top: 4px }
.cols { margin-top: 18px }
.ct { font-size: 12px; margin-bottom: 8px }
.col { display: inline-block; margin: 3px; padding: 5px 10px; font-size: 12px;
       border-radius: 4px; background: var(--panel2); border: 1px dashed var(--border) }
</style>
