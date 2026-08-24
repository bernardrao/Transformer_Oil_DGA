import { createApp } from 'vue';
// ★不要 import ElementPlus 全量 + dist/index.css★（中心侧实测会多出 322KB gzip JS
// + 48KB CSS）。组件与样式由 unplugin-vue-components 按需引入。
import 'element-plus/theme-chalk/dark/css-vars.css';
import './theme.css';
import App from './App.vue';
import router from './router';
import * as display from './lib/display';
import { applyTheme, currentTheme } from './lib/theme';

applyTheme(currentTheme());     // 四主题：day/bright/dusk/night

// ★把召回红线函数暴露给 render_check★（不依赖任何框架内部结构）
(window as unknown as { __test__: unknown }).__test__ = display;

createApp(App).use(router).mount('#app');
