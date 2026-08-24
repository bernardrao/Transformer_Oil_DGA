/* router.ts — ★文件路由：加一个页面 = 在 src/pages/ 下加一个目录★
 *
 * 用 Vite 原生的 import.meta.glob，**不用 unplugin-vue-router**。
 * 原因：那个插件当前只支持 vue-router 4，而本项目装的是 5，装不上。
 * 一个会因为上游大版本更新而卡住整个构建的插件，对一个生命周期以年计、
 * 1~2 人维护的系统是负债 —— 这 15 行自己写，永远不会被别人的版本节奏绑架。
 *
 * 约定（只有一条）：
 *     src/pages/<名字>/index.vue   →   路由 /<名字>
 *     src/pages/index.vue          →   路由 /
 *
 * 页面自己的后端在 center_web/api/<名字>.py（同名对应，人工核对即可）。
 */
import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router';

const modules = import.meta.glob('./pages/**/index.vue');

const routes: RouteRecordRaw[] = Object.entries(modules).map(([file, loader]) => {
  // './pages/alerts/index.vue' → '/alerts'；'./pages/index.vue' → '/'
  const path = file.replace('./pages', '').replace(/\/index\.vue$/, '') || '/';
  return { path, component: loader };
});

// 兜底：未知路径回总览，★不要显示空白页★
routes.push({ path: '/:pathMatch(.*)*', redirect: '/' });

export const NAV = [
  { path: '/', label: '总览' },
  { path: '/alerts', label: '报警事件' },
  { path: '/reviews', label: '复检工单' },
];

export default createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
});
