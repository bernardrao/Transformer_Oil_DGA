/* router.ts — ★文件路由：加一个页面 = 在 src/pages/ 下加一个目录★
 *
 * 与 center_web 同一套（Vite 原生 import.meta.glob，不用 unplugin-vue-router，
 * 那个插件当前只支持 vue-router 4 而本项目装的是 5）。
 *
 *     src/pages/<名字>/index.vue   →   /<名字>
 *     src/pages/index.vue          →   /
 *
 * 页面的后端在 adv_edge_web/api/<名字>.py（同名对应）。
 */
import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router';

const modules = import.meta.glob('./pages/**/index.vue');

const routes: RouteRecordRaw[] = Object.entries(modules).map(([file, loader]) => {
  const path = file.replace('./pages', '').replace(/\/index\.vue$/, '') || '/';
  return { path, component: loader };
});

// 兜底：未知路径回首页，★不要显示空白页★
routes.push({ path: '/:pathMatch(.*)*', redirect: '/' });

/** 顶部胶囊导航 —— 顺序与参考界面一致。
 *  `pending` 标出"子系统未接入"，界面据此加一个视觉标记，
 *  ★让"还没做"看得见★，而不是点进去才发现是空的。 */
export const NAV = [
  { path: '/',       label: '首页' },
  { path: '/gas',    label: '油中气体' },
  { path: '/pd',     label: '局放',    pending: true },
  { path: '/core',   label: '铁芯夹件' },
  // ★诊断放在油中气体之后★：它的输入全部来自那一页的五种特征气体，
  // 顺序反过来的话，值班员会先看到结论、再找依据。
  { path: '/diag',   label: '诊断' },
  { path: '/load',   label: '负荷',    pending: true },
  { path: '/oil',    label: '油温油位' },
  { path: '/vib',    label: '振动',    pending: true },
  { path: '/system', label: '系统' },
];

export default createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
});
