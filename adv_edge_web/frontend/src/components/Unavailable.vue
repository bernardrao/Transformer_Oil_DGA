<script setup lang="ts">
/* Unavailable.vue — ★"子系统未接入"的统一呈现★
 *
 * 关键在于它**不是**一张空表格。空表格会把三种状态渲染成同一个样子：
 *   ① 子系统未接入（今天的真实状态）
 *   ② 已接入但通信中断 / 本轮无数据
 *   ③ 后端挂了
 * ③ 走 503 由 el-alert 报错，①② 必须靠后端返回的 available + reason 区分。
 * 今天全是 ①，无害；等局放真接上、某天链路断了，如果这里还是一句笼统的
 * "暂无数据"，就没有人会去查 —— 那是我们亲手造的静默失效通道。
 */
defineProps<{ subsystem: string; reason: string }>();
</script>

<template>
  <el-card shadow="never" class="unav" data-testid="unavailable">
    <div class="tag">未接入</div>
    <h2>{{ subsystem }}</h2>
    <p class="reason">{{ reason }}</p>
    <p class="note dim">
      这不是"暂时没有数据"。该子系统的采集通道尚未接线，
      接入进度见 <span class="mono">TODO.md</span> 与
      <span class="mono">adv_edge_web/UI_REFERENCE.md §4</span>。
    </p>
    <slot />
  </el-card>
</template>

<style scoped>
.unav { text-align: center; padding: 18px 6px }
.tag { display: inline-block; padding: 3px 12px; border-radius: 999px;
       font-size: 12px; color: #1F1F1F; background: var(--yellow) }
h2 { margin: 12px 0 6px; font-size: 20px; font-weight: 600 }
.reason { margin: 0 auto; max-width: 44em; line-height: 1.7; color: var(--text-2) }
.note { margin: 14px auto 0; max-width: 44em; font-size: 12px; line-height: 1.7 }
</style>
