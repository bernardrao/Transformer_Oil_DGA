<script setup lang="ts">
/* 局放（含噪声）—— 后端见 adv_edge_web/api/pd.py
 * ★未接入★：把 16 路通道的骨架画出来并逐路标注，而不是一片空白，
 * 这样"参考界面有这些通道、我们还没接"这件事在页面上是看得见的。
 */
import { ref, onMounted } from 'vue';
import { apiNoScope, ApiError } from '../../lib/api';
import Unavailable from '../../components/Unavailable.vue';
import type { Pd } from '../../lib/types.gen';

const d = ref<Pd | null>(null);
const err = ref('');
onMounted(async () => {
  try { d.value = await apiNoScope<Pd>('/api/pd'); }
  catch (e) { err.value = e instanceof ApiError ? e.message : String(e); }
});
</script>

<template>
  <div class="page-h"><h1>局放</h1>
    <div class="dim sub">超声波 8 路 · 特高频 4 路 · 高频 4 路 · 噪声</div></div>

  <el-alert v-if="err" type="error" show-icon :closable="false" data-testid="error"
            :title="'数据获取失败：' + err" />

  <Unavailable v-if="d && !d.available" :subsystem="d.subsystem" :reason="d.reason">
    <div class="groups">
      <div v-for="g in (d.layout as any[])" :key="g.subsystem" class="grp">
        <div class="grp-t">{{ g.label }}</div>
        <div class="chs">
          <span v-for="c in g.channels" :key="c" class="ch">通道 {{ c }}</span>
        </div>
      </div>
    </div>
  </Unavailable>
</template>

<style scoped>
.page-h h1 { margin: 0; font-size: 20px; font-weight: 600 }
.page-h .sub { font-size: 12px; margin-top: 4px }
.groups { margin-top: 18px; display: flex; flex-direction: column; gap: 12px }
.grp-t { font-size: 12px; color: var(--dim); margin-bottom: 6px }
.chs { display: grid; gap: 6px; grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)) }
.ch { padding: 8px 4px; font-size: 12px; border-radius: 4px;
      color: var(--dim); background: var(--panel2);
      border: 1px dashed var(--border) }
</style>
