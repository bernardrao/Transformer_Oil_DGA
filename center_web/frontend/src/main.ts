import { createApp } from 'vue';
// ★不要 import ElementPlus 全量 + dist/index.css★
// 那样会把整个组件库和 360KB 的 CSS 全打进首屏（实测 322KB gzip JS + 48KB CSS）。
// 组件与其样式由 unplugin-vue-components 的 ElementPlusResolver 按需引入，
// 这里只保留暗色主题的 CSS 变量。
import 'element-plus/theme-chalk/dark/css-vars.css';
import './theme.css';
import App from './App.vue';
import router from './router';
import * as display from './lib/display';
import { applyTheme, currentTheme } from './lib/theme';

applyTheme(currentTheme());     // 四主题：day/bright/dusk/night，见 lib/theme.ts

// ★把召回红线函数暴露给 render_check★
// 测试因此不依赖任何框架内部结构（Alpine 的 _x_dataStack、Vue 的组件实例都不碰），
// 将来再换框架，render_check 的钩子一行都不用改。
(window as unknown as { __test__: unknown }).__test__ = display;

createApp(App).use(router).mount('#app');
