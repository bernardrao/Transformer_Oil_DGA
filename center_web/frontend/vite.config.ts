import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import Components from 'unplugin-vue-components/vite';
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers';

// 构建产物直接落到 center_web/frontend/dist，由 Flask(:15690) 伺服。
// ★中心侧运行时不需要 Node★ —— Node 只在构建时用。
export default defineConfig({
  plugins: [
    vue(),
    // 按需引入 Element Plus：只打进真正用到的组件，不是整包
    Components({ resolvers: [ElementPlusResolver()], dts: 'src/components.d.ts' }),
  ],
  base: '/',
  build: { outDir: 'dist', emptyOutDir: true },
  server: {
    // 开发期直接打真实 Flask，★不做 mock★ —— 免得上线才发现字段对不上
    proxy: { '/api': { target: 'http://127.0.0.1:15690', changeOrigin: true } },
  },
});
