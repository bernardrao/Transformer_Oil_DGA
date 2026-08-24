<script setup lang="ts">
/* 全站外壳 —— ★左侧栏布局★
 *
 * 为什么是侧栏而不是顶部标签：这套最终会有**数十个页面**（用户明确），
 * 顶部标签到十几个就排不下了，侧栏可以分组、可折叠、加得下。
 * 布局与配色参照用户指定的参考站。
 *
 * 加一个页面 = 在 src/pages/ 下加一个目录，再往 router.ts 的 NAV 里加一行。
 */
import { ref, onMounted } from 'vue';
import { scope, initScope, ApiError } from './lib/api';
import { NAV } from './router';
import { THEMES, applyTheme, currentTheme, type ThemeId } from './lib/theme';
// ★中文语言包★：按需引入模式下没有 app.use(ElementPlus)，
// 语言必须通过 el-config-provider 传，否则分页显示 "Total"、下拉显示 "Select"。
import zhCn from 'element-plus/es/locale/lang/zh-cn';

const theme = ref<ThemeId>(currentTheme());
function onTheme(id: ThemeId) { theme.value = id; applyTheme(id); }

const bootErr = ref('');
const ready = ref(false);

onMounted(async () => {
  try {
    await initScope();
    ready.value = true;
  } catch (e) {
    bootErr.value = e instanceof ApiError ? e.message : String(e);
  }
});

// 换公司 = 换作用域，整页重载最简单也最不容易漏
function onCompany() { location.reload(); }
</script>

<template>
  <el-config-provider :locale="zhCn">
  <div class="shell">
    <!-- 侧栏 -->
    <aside class="side">
      <div class="brand">
        <div class="brand-t">变压器监测中心</div>
        <div class="brand-s dim">Transformer Monitoring</div>
      </div>

      <nav class="nav">
        <router-link v-for="n in NAV" :key="n.path" :to="n.path" class="nav-i"
                     :class="{ on: $route.path === n.path }">{{ n.label }}</router-link>
      </nav>

      <!-- 主题：OpenBridge 6.1 四套（夜航模式是安全要求，不是皮肤） -->
      <div class="side-foot">
        <div class="dim lbl">主题</div>
        <div class="themes">
          <button v-for="t in THEMES" :key="t.id" class="th"
                  :class="{ on: theme === t.id }" :data-theme-btn="t.id"
                  @click="onTheme(t.id)">{{ t.label }}</button>
        </div>
      </div>

      <!-- 公司作用域：只有一家时不显示选择器，但请求照样带 -->
      <div v-if="scope.companies.length > 1" class="side-foot" style="margin-top: 0">
        <div class="dim lbl">公司</div>
        <el-select v-model="scope.company" size="small" style="width: 100%" @change="onCompany">
          <el-option v-for="c in scope.companies" :key="c.company_id"
                     :value="c.company_id" :label="`${c.company_id}（${c.total} 台）`" />
        </el-select>
      </div>
    </aside>

    <!-- 主区 -->
    <main class="main">
      <!-- ★后端出问题必须显眼★：宁可刺眼，也不要一个"看起来正常"的空页面 -->
      <el-alert v-if="bootErr" type="error" show-icon :closable="false"
                data-testid="boot-error" :title="bootErr" style="margin-bottom: 14px" />
      <router-view v-if="ready" />
      <div v-else-if="!bootErr" class="dim" style="padding: 40px 0">加载中…</div>
    </main>
  </div>
  </el-config-provider>
</template>

<style scoped>
.shell { display: flex; min-height: 100vh }

.side {
  width: var(--sidebar-w); flex: 0 0 var(--sidebar-w);
  background: var(--panel); border-right: 1px solid var(--border);
  display: flex; flex-direction: column;
}
.brand { padding: 18px 18px 16px; border-bottom: 1px solid var(--border) }
.brand-t { font-size: 16px; font-weight: 600; letter-spacing: .5px }
.brand-s { font-size: 11px; margin-top: 2px; letter-spacing: .5px }

.nav { padding: 12px 10px; display: flex; flex-direction: column; gap: 4px }
.nav-i {
  display: block; padding: 9px 14px; border-radius: 8px;
  color: var(--text-2); text-decoration: none; font-size: 14px;
}
.nav-i:hover { background: var(--panel2); color: var(--text) }
/* 激活项：参考站是主色实心胶囊 */
.nav-i.on { background: var(--primary); color: var(--on-primary); font-weight: 500 }

.side-foot { margin-top: auto; padding: 12px 14px; border-top: 1px solid var(--border) }
.lbl { font-size: 12px; margin-bottom: 6px }
.themes { display: grid; grid-template-columns: 1fr 1fr; gap: 6px }
.th {
  padding: 5px 0; font-size: 12px; cursor: pointer; border-radius: 6px;
  border: 1px solid var(--border); background: transparent; color: var(--text-2);
}
.th:hover { border-color: var(--border-hi); color: var(--text) }
.th.on { background: var(--primary); color: var(--on-primary); border-color: var(--primary) }

.main { flex: 1; min-width: 0; padding: 20px 24px }
</style>
