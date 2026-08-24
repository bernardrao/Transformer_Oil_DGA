<script setup lang="ts">
/* Clock.vue — 底栏的系统时间
 *
 * ★为什么要单独一个组件★
 * 这个时间 1 秒跳一次。放在 App.vue 的模板里，就等于**整个外壳每秒重渲染一次**
 * —— 顶部导航、设备切换器、铭牌栏全部跟着走一遍 patch。
 * 后果不只是浪费：实测 Playwright 点设备切换器时会反复撞上重渲染，
 * 断言时好时坏（render_check 连着两次一次失败一次通过）。
 * ★一个时好时坏的测试比没有测试更糟★ —— 它守着的是作用域/铭牌/柱子颜色
 * 那几组断言，人一旦学会"重跑一次就好了"，真失败也会被当成 flaky 放过去。
 *
 * 现场屏上是同一个道理：值班员按住下拉框的那一秒，不该有东西在底下重排。
 * 把 tick 关进自己的组件，重渲染范围就只剩这一个文本节点。
 */
import { onBeforeUnmount, onMounted, ref } from 'vue';

const now = ref('');
let timer: ReturnType<typeof setInterval> | undefined;

function tick() {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, '0');
  now.value = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} `
            + `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

onMounted(() => { tick(); timer = setInterval(tick, 1000); });
onBeforeUnmount(() => { if (timer) clearInterval(timer); });
</script>

<template>
  <span data-testid="clock">{{ now }}</span>
</template>
