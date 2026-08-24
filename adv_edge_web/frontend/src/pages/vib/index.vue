<script setup lang="ts">
/* 振动 —— 后端见 adv_edge_web/api/vib.py。★未接入★，理由同局放页 */
import { ref, onMounted } from 'vue';
import { apiNoScope, ApiError } from '../../lib/api';
import Unavailable from '../../components/Unavailable.vue';
import type { Vib } from '../../lib/types.gen';

const d = ref<Vib | null>(null);
const err = ref('');
onMounted(async () => {
  try { d.value = await apiNoScope<Vib>('/api/vib'); }
  catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
});
</script>

<template>
  <div class="page-h"><h1>振动</h1>
    <div class="dim sub">6 通道加速度 · 实时/历史波形与图谱</div></div>

  <el-alert v-if="err" type="error" show-icon :closable="false" data-testid="error"
            :title="'数据获取失败：' + err" />

  <Unavailable v-if="d && !d.available" :subsystem="d.subsystem" :reason="d.reason">
    <div class="chs">
      <span v-for="c in (d.layout as any[])" :key="c" class="ch">通道 {{ c }}</span>
    </div>
  </Unavailable>
</template>

<style scoped>
.page-h h1 { margin: 0; font-size: 20px; font-weight: 600 }
.page-h .sub { font-size: 12px; margin-top: 4px }
.chs { margin-top: 18px; display: grid; gap: 6px;
       grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)) }
.ch { padding: 8px 4px; font-size: 12px; border-radius: 4px;
      color: var(--dim); background: var(--panel2);
      border: 1px dashed var(--border) }
</style>
