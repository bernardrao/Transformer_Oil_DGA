<script setup lang="ts">
/* App.vue — ★竖屏外壳★：顶部胶囊导航 + 单列内容 + 固定铭牌底栏
 *
 * 这是与 center_web 差别最大的一块。中心是横屏侧边栏，现场屏是 1080×1920 竖屏，
 * 侧边栏会在 1080 宽下吃掉三分之一的横向空间，卡片被压成碎片。
 * ★工程结构照搬中心，页面骨架必须重写★ —— 见 README.md 顶部。
 */
import { onMounted, ref } from 'vue';
import Clock from './components/Clock.vue';
import { NAV } from './router';
import { initScope, scope, ApiError } from './lib/api';
import { THEMES, applyTheme, currentTheme, type ThemeId } from './lib/theme';

const theme = ref<ThemeId>(currentTheme());
const themeLabel = () => THEMES.find((t) => t.id === theme.value)?.label ?? '';
const bootErr = ref('');

function setTheme(id: ThemeId) { theme.value = id; applyTheme(id); }

/** 当前选中的那台（底栏铭牌用）。找不到时返回 undefined —— 不要退化成
 *  devices[0]，那会在设备列表与选中值不一致时把别的变压器的铭牌显示出来。 */
const cur = () => scope.devices.find((d) => d.device_id === scope.device);
const np = () => cur()?.nameplate;

onMounted(async () => {
  // ★作用域没拿到就不要放页面进去★ —— 页面会各自打无作用域的请求拿 400，
  // 满屏红字，真正的原因（设备列表取不到）反而被淹没。
  try { await initScope(); } catch (e) {
    bootErr.value = e instanceof ApiError ? e.message : String(e);
  }
});
</script>

<template>
  <div class="shell">
    <!-- ── 顶部胶囊导航 ─────────────────────────────────────────── -->
    <header class="topbar">
      <nav class="pills">
        <RouterLink v-for="n in NAV" :key="n.path" :to="n.path"
                    class="pill" :class="{ pending: n.pending }">
          {{ n.label }}
          <!-- ★"未接入"要在导航上就看得见★，不是点进去才发现是空页 -->
          <span v-if="n.pending" class="dot" title="子系统未接入" />
        </RouterLink>
      </nav>
      <div class="tools">
        <el-select v-if="scope.devices.length > 1" v-model="scope.device"
                   size="small" style="width: 150px" data-testid="device-switch">
          <el-option v-for="d in scope.devices" :key="d.device_id"
                     :value="d.device_id" :label="d.transformer_id || d.device_id" />
        </el-select>
        <!-- 主题：图标 + 悬停弹出。★不用下拉框★ ——
             现场是壁挂触摸屏，胶囊导航已经占了两行，再放一个 92px 的下拉
             会把设备切换器挤下去。图标只占一格，选项按需弹出。
             ★悬停弹出必须同时支持点击★：触摸屏上没有 hover，
             el-popover 的 hover 触发在 touch 设备上会退化成点击，所以两种都能用。 -->
        <el-popover placement="bottom-end" trigger="hover" :width="132"
                    :show-arrow="false" :offset="6" popper-class="theme-pop">
          <template #reference>
            <button class="icon-btn" data-testid="theme-switch"
                    :title="'主题：' + themeLabel()" :aria-label="'主题：' + themeLabel()">
              <!-- 半明半暗的圆：明暗主题的通用记号，不依赖字体图标 -->
              <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor"
                        stroke-width="1.8" />
                <path d="M12 3a9 9 0 0 0 0 18z" fill="currentColor" />
              </svg>
            </button>
          </template>
          <div class="theme-menu" data-testid="theme-menu">
            <button v-for="t in THEMES" :key="t.id" class="theme-item"
                    :class="{ on: t.id === theme }" :data-theme-opt="t.id"
                    @click="setTheme(t.id)">
              <span class="sw" :class="'sw-' + t.id" />
              <span class="tl">{{ t.label }}</span>
              <span v-if="t.id === theme" class="tick">✓</span>
            </button>
          </div>
        </el-popover>
      </div>
    </header>

    <el-alert v-if="bootErr" type="error" show-icon :closable="false"
              data-testid="boot-error" class="boot-err"
              :title="'无法确定当前设备：' + bootErr" />

    <!-- ── 单列内容 ─────────────────────────────────────────────── -->
    <main class="body">
      <RouterView v-if="!bootErr" />
    </main>

    <!-- ── 固定铭牌底栏 ─────────────────────────────────────────── -->
    <!-- ★台账来自 stack.json 的 nameplate 块，不是采集数据★
         没填就显示"—"，★不许编造占位值★；一项都没填则整栏明说"铭牌未配置"，
         而不是排出四个"—"—— 那与"填了但缺某几项"在屏幕上分不出来。
         ★跟着当前选中的那台走，不是 devices[0]★ 底栏写的是"这一台"的铭牌，
         切了设备底栏不跟着变，就是把 T1 的铭牌挂在 T3 的数据下面。 -->
    <footer class="nameplate">
      <div class="np-left">
        <div class="np-org">变压器在线监测</div>
        <div class="np-sub dim">{{ cur()?.company_id || '—' }}</div>
      </div>
      <div class="np-mid">
        <!-- ★底栏必须写明这是哪一台★（2026-08-14，用户提）
             此前只有 公司 / 站点，没有变压器 —— 一个盒子挂 N 台时，底栏在描述
             "当前这一台"却不说是哪一台。同型号机群上尤其致命：三台的型号/容量/
             电压/油量逐字相同，底栏看起来完全一样，切没切台**在屏幕上没有任何痕迹**。
             ★identity 放在 configured 分支外面★：铭牌没配也必须知道自己在看谁，
             那正是最需要看清的时候。 -->
        <div class="np-station">
          {{ cur()?.station_id || '—' }}
          <span class="np-tx" data-testid="np-transformer">{{ cur()?.transformer_id || '—' }}</span>
        </div>
        <!-- ★时钟必须是独立组件★ 放在这里会让整个外壳每秒重渲染一次，
             连带把设备切换器的交互打断。见 components/Clock.vue 顶部。 -->
        <div class="np-sub dim">系统时间：<Clock /></div>
      </div>
      <div class="np-right dim" data-testid="nameplate">
        <template v-if="np()?.configured">
          <span>型号 {{ np()?.model || '—' }}</span>
          <!-- ★电压等级只作台账显示，不参与选阈★ DL/T 722 的注意值按电压等级
               分档（乙炔 ≤220kV 5 / ≥330kV 1），但我们的 warn 一律取最严那档(1)：
               按电压放宽只会让 ≤220kV 的机器少报，与「漏报优先」相反。 -->
          <span>电压 {{ np()?.voltage_kv ? np()!.voltage_kv + ' kV' : '—' }}</span>
          <span>容量 {{ np()?.capacity_kva ? np()!.capacity_kva + ' kVA' : '—' }}</span>
          <span>厂家 {{ np()?.manufacturer || '—' }}</span>
          <span>投运 {{ np()?.commissioned_on || np()?.made_on || '—' }}</span>
          <!-- ★总油量/油密度不是装饰★ DL/T 722 的绝对产气速率靠它们把浓度
               换算成真实产气量；没填的那台，那条判据显示"未标定"而不是"正常"。 -->
          <span>油量 {{ np()?.oil_mass_kg ? np()!.oil_mass_kg + ' kg' : '—' }}</span>
          <span>油密度 {{ np()?.oil_density_kg_per_l ? np()!.oil_density_kg_per_l + ' kg/L' : '—' }}</span>
        </template>
        <span v-else class="np-unset" data-testid="nameplate-unset">
          铭牌未配置（填 stack.json 的 nameplate）
        </span>
      </div>
    </footer>
  </div>
</template>

<style scoped>
.shell { min-height: 100vh; display: flex; flex-direction: column;
         background: var(--bg); color: var(--text) }

/* 顶部导航：胶囊按钮一排，窄屏自动换行（1080 宽下 8 项正好两行） */
.topbar { position: sticky; top: 0; z-index: 10; display: flex; gap: 10px;
          align-items: center; flex-wrap: wrap;
          padding: 10px 14px; background: var(--panel);
          border-bottom: 1px solid var(--border) }
.pills { display: flex; gap: 8px; flex-wrap: wrap; flex: 1 }
.pill { position: relative; padding: 7px 15px; border-radius: 999px;
        font-size: 14px; text-decoration: none; white-space: nowrap;
        color: var(--dim); background: var(--bg);
        border: 1px solid var(--border) }
.pill.router-link-active { color: var(--on-primary); background: var(--primary);
                           border-color: var(--primary) }
.pill .dot { position: absolute; top: 4px; right: 6px; width: 6px; height: 6px;
             border-radius: 50%; background: var(--yellow) }
.tools { display: flex; gap: 8px; align-items: center }

/* 主题图标按钮 */
.icon-btn { display: flex; align-items: center; justify-content: center;
            width: 32px; height: 32px; padding: 0; cursor: pointer;
            border-radius: 999px; color: var(--text-2);
            background: var(--bg); border: 1px solid var(--border) }
.icon-btn:hover { color: var(--text); border-color: var(--border-hi) }

.boot-err { margin: 12px 14px 0 }
.body { flex: 1; padding: 14px; display: flex; flex-direction: column; gap: 14px }

/* 未配置铭牌：用警示色而不是灰色 —— 灰色会被当成"和其它'—'一样正常" */
.np-unset { color: var(--yellow) }

/* 铭牌底栏 */
.nameplate { display: flex; gap: 16px; align-items: center; flex-wrap: wrap;
             padding: 10px 14px; background: var(--panel);
             border-top: 1px solid var(--border); font-size: 12px }
.np-org { font-weight: 600; font-size: 14px }
.np-station { font-weight: 600 }
/* ★变压器号要比站点显眼★ 它是"我现在在看哪一台"的唯一答案；
   用主色 + 边框做成一枚标牌，扫一眼就能确认，不必去读设备切换器。 */
.np-tx { margin-left: 8px; padding: 1px 8px; border-radius: 4px;
         border: 1px solid var(--primary); color: var(--primary);
         font-size: 12px; letter-spacing: .5px }
.np-mid { flex: 1 }
.np-right { display: flex; gap: 14px; flex-wrap: wrap }
.np-sub { font-size: 11px }
</style>

<!-- ★popover 的内容渲染在 body 下（teleport），scoped 样式够不着★
     所以这段必须是非 scoped 的，否则弹出层完全没有样式。 -->
<style>
.theme-pop { padding: 6px !important; min-width: 132px !important }
.theme-menu { display: flex; flex-direction: column; gap: 2px }
.theme-item { display: flex; align-items: center; gap: 8px; width: 100%;
              padding: 7px 9px; font-size: 13px; cursor: pointer; text-align: left;
              color: var(--text); background: transparent; border: 0;
              border-radius: 4px }
.theme-item:hover { background: var(--panel2) }
.theme-item.on { color: var(--primary); font-weight: 600 }
.theme-item .tl { flex: 1 }
.theme-item .tick { font-size: 12px }
/* 每个主题一小块底色预览，选之前就知道大概长什么样 */
.theme-item .sw { width: 14px; height: 14px; border-radius: 3px;
                  border: 1px solid var(--border-hi) }
.sw-day    { background: #F7F7F7 }
.sw-bright { background: #FCFCFC }
.sw-dusk   { background: #1F1F1F }
/* ★night 是夜航模式★ 纯黑 + 琥珀，护暗适应视力，不是"更暗的皮肤" */
.sw-night  { background: #000; box-shadow: inset 0 0 0 3px #C08A00 }
</style>
