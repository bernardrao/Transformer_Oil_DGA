// app.js — 全局装配（路由 / 子页懒加载 / SSE / 共享 store('rt') / API）。
// ★这里只放"跨子页共用"的东西★ 监控页的网格/趋势/信息盒子在 monitor.js、DGA 在
//   dga.js、配置在 config.js+device-modal.js —— 各自随片段由 ensurePage 懒加载。

// ── Alpine store 注册助手 ─────────────────────────────────────────────────────
// 懒加载的子页 JS 在 Alpine start 之后才执行，用不了 alpine:init（已派发过）；
// 助手：Alpine 已起就直接注册，否则挂 alpine:init。app.js 早于 alpine.js → 走后者。
window.defineStore = function (name, def) {
  if (window.Alpine) Alpine.store(name, def);
  else document.addEventListener('alpine:init', () => Alpine.store(name, def));
};

// ── 共享数据 store('rt') ──────────────────────────────────────────────────────
// 原始实时数据（SSE 灌入）+ 顶栏/统计页用的派生 getter。★devices 是全局的★——主页
// 油中气体(DGA) 与趋势弹窗都读它，所以 SSE→devices 的推送必须留在本文件。
defineStore('rt', {
  devices: window.allDeviceData || {},   // SSE 灌入；DGA 面板 + 趋势弹窗读它
  // ★每台的生效阈值，随快照一起来★（2026-08-14，按台分档）
  // 空对象 = 采集器还没送过 → dga.js 退回编译期那份**全网**梯子，
  // 并在页面上明说（退回对高电压等级的机器方向是放宽 = 漏报，不能默默退）。
  limits: {},
  status: window._lastStatus || {},
  logs: window._lastLogs || [],
  sseOk: true,                     // SSE 连接正常？onerror/refresh 失败置 false
  sysinfo: {},                     // /api/sysinfo 后台线灌入（CPU/内存/DB/磁盘的展示串），统计页用

  get dotOk()    { const s = this.status; return this.sseOk && s.running && !s.paused; },
  get devCount() { return Object.keys(this.status.devices || {}).length; },
  get gTotal()   { return this.status.total_polls ?? '—'; },
  get gErr()     { return this.status.total_errors ?? '—'; },
  get gPub()     { return this.status.mqtt_published ?? '—'; },
  get broker()   { return this.status.broker || '—'; },
});

// ── 页面路由 + 子页懒加载 ─────────────────────────────────────────────────────
// ★约定★ ensurePage(name)：先 await 加载该页 JS（PAGE_JS[name]，注册 store/helpers/
//   函数），再注入 /pages/<name>.html —— 顺序确定：绑定求值时依赖已就位，子页不会
//   首点空白。片段/脚本失败一律显式报错（复用 #boot-error），不静默留空壳。
const PAGE_JS = {
  dga:     ['/assets/dga.js', '/assets/trend.js'],   // 主页：DGA 面板 + 趋势弹窗
  stats:   [],                                       // 统计页纯响应式（读 store('rt')），无专属 JS
  config:  ['/assets/config.js', '/assets/device-modal.js'],
  logs:    [],                                       // 日志页纯响应式，无专属 JS
};
const PAGE_HTML_EXTRA = {
  dga:    ['/pages/trend-modal.html'],       // 点击气体行弹出的趋势弹窗，挂 body
  config: ['/pages/device-modal.html'],      // 设备编辑 Modal 挂 body
};
window.pageInits = {};   // 子页可注册一次性初始化钩子：pageInits[name] = fn（附加监听/首屏结构）

function loadScript(src) {
  return new Promise((res, rej) => {
    const s = document.createElement('script');
    s.src = src; s.onload = res;
    s.onerror = () => rej(new Error(`脚本加载失败 ${src}`));
    document.body.appendChild(s);
  });
}

// ★并发去重★ 后台预取正在装某页(dga.js 还在加载、page-dga 尚未入 DOM)时,用户又点了
//   同一页 → 两个 ensurePage 都越过 getElementById 守卫,各自 loadScript 一次 → 脚本被执行
//   两遍(dga.js 顶层 const DGA_DEVICES 重复声明报错)。用在途 Promise 缓存:同名并发共享
//   同一次加载;成功后由 getElementById 守卫兜底,失败则清缓存允许重试。
const _ensuring = {};
function ensurePage(name) {
  if (document.getElementById('page-' + name)) return Promise.resolve(true);   // 已装过
  if (_ensuring[name]) return _ensuring[name];                                 // 在途,复用
  const p = (async () => {
    try {
      for (const src of (PAGE_JS[name] || [])) await loadScript(src);   // 1) 先 JS
      const wrap = document.querySelector('.content-wrapper');          // 2) 再 HTML
      const r = await fetch(`/pages/${name}.html`, { cache: 'no-cache' });
      if (!r.ok) throw new Error(`/pages/${name}.html -> HTTP ${r.status}`);
      wrap.insertAdjacentHTML('beforeend', await r.text());
      for (const extra of (PAGE_HTML_EXTRA[name] || [])) {             // 3) 附加片段
        const m = await fetch(extra, { cache: 'no-cache' });
        if (!m.ok) throw new Error(`${extra} -> HTTP ${m.status}`);
        document.body.insertAdjacentHTML('beforeend', await m.text());
      }
      if (typeof window.pageInits[name] === 'function') window.pageInits[name]();  // 4) 一次性初始化
      return true;
    } catch (e) {
      delete _ensuring[name];   // 失败清缓存 → 允许重试
      const be = document.getElementById('boot-error');
      if (be) { document.getElementById('boot-error-msg').textContent = e.message; be.style.display = 'block'; }
      console.error('[lazy]', e.message);
      return false;
    }
  })();
  _ensuring[name] = p;
  return p;
}

async function showPage(name, el) {
  // ★纯结构切换，绝不在此读任何数据★ 前端与数据是两条独立线：切页只管加载/显示
  // 结构，数据各走自己的后台线（app.js 的 SSE、dga.js 的结论轮询、config.js 的
  // pageInits.config），由绑定异步注入。导航路径上没有 fetch 数据 → 不会每次停顿。
  document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
  if (el) el.classList.add('active');
  if (!(await ensurePage(name))) return;   // 首访拉结构（HTML/JS，可能微停顿）；失败已显式报错
  document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
  const pg = document.getElementById('page-' + name);
  if (pg) pg.classList.add('active');
}

function switchTab(el, groupId) {
  const group = document.getElementById(groupId);
  group.querySelectorAll('.tab-nav-item').forEach(t => t.classList.remove('active'));
  el.classList.add('active');
  const tabId = el.dataset.tab;
  const container = el.closest('.card-body') || el.closest('.cfg-layout') || el.closest('.modal-body') || document;
  container.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
  const pane = document.getElementById(tabId);
  if (pane) pane.classList.add('active');
}

// ── 进度条 ────────────────────────────────────────────────────────────────────
function showBar() {
  const b = document.getElementById('rbar');
  b.style.width = '60%';
  setTimeout(() => b.style.width = '100%', 200);
  setTimeout(() => { b.style.transition = 'none'; b.style.width = '0';
    setTimeout(() => b.style.transition = 'width .3s', 50); }, 600);
}

// ── 实时数据入口 ──────────────────────────────────────────────────────────────
// SSE/refresh 拿到 {points,status,logs} → 推给 store('rt')（网格/侧栏/信息盒子/日志/
// DGA 全靠绑定自动更新），再驱动监控页原生的下拉/趋势（若 monitor.js 已加载）。
function pushRealtime(d) {
  const S = window.Alpine && Alpine.store('rt');
  if (S) {
    if (d.points) S.devices = d.points;
    if (d.alert_limits) S.limits = d.alert_limits;
    if (d.status) { S.status = d.status; S.sseOk = true; }
    if (d.logs)   S.logs = d.logs;
  } else {   // Alpine 未起：兜底到 window，供 store 初始化读取
    if (d.points) window.allDeviceData = d.points;
    if (d.status) window._lastStatus = d.status;
    if (d.logs)   window._lastLogs = d.logs;
  }
  // 趋势历史累计（趋势弹窗）——仅当 trend.js 已加载（随主页 DGA 装入）
  if (typeof window.onRtTick === 'function') window.onRtTick();
}

// ── API ───────────────────────────────────────────────────────────────────────
let _refreshing = false;

async function fetchJ(url) {
  const ctrl = new AbortController();
  const tid  = setTimeout(() => ctrl.abort(), 5000);   // 5s 超时，避免挂 30s
  try {
    const r = await fetch(url, { cache: 'no-store', signal: ctrl.signal });
    if (!r.ok) throw new Error(r.status);
    return r.json();
  } finally {
    clearTimeout(tid);
  }
}

async function refresh() {
  if (_refreshing) return;
  _refreshing = true;
  showBar();
  try {
    pushRealtime(await fetchJ('/api/all?n=80'));
  } catch (e) {
    const S = window.Alpine && Alpine.store('rt'); if (S) S.sseOk = false;
  } finally {
    _refreshing = false;
  }
}

async function ctrl(action) {
  await fetch('/api/control', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action }) });
  setTimeout(refresh, 300);
}

// ── SSE 实时推送 ──────────────────────────────────────────────────────────────
let _sse = null;

function startSSE() {
  if (_sse) { _sse.close(); _sse = null; }
  const es = new EventSource('/api/stream');
  es.onmessage = (e) => { try { pushRealtime(JSON.parse(e.data)); } catch (_) {} };
  es.onerror = () => { const S = window.Alpine && Alpine.store('rt'); if (S) S.sseOk = false; };
  _sse = es;
}

startSSE();   // ★数据线立刻开跑★ app.js 在 <head> async，最先执行 → SSE 尽早连上，
              //   首帧数据早到；与下方结构线（boot）并行，互不等待。

// ── 服务器资源数据线（统计页 CPU/内存/DB/磁盘）───────────────────────────────
// ★后台数据线★ 轮询 /api/sysinfo，格式化成展示串灌入 store('rt').sysinfo；
//   统计页只读 store（绑定异步显示），不在导航/渲染路径 fetch。旧固件无此接口→
//   fetchJ 抛错被吞，sysinfo 保持空对象 → 页面显示 '—'，不报错、不降级成假数据。
//   只在统计页首次装载(pageInits.stats)时起轮询，不必要时不打扰后端。
function fmtBytes(n) {
  if (n == null || n < 0 || isNaN(n)) return '—';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0; let v = Number(n);
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (v >= 100 || i === 0 ? v.toFixed(0) : v.toFixed(1)) + ' ' + u[i];
}
async function refreshSysinfo() {
  const S = window.Alpine && Alpine.store('rt'); if (!S) return;
  try {
    const d = await fetchJ('/api/sysinfo');
    const memPct = d.mem_total ? Math.round((1 - (d.mem_available || 0) / d.mem_total) * 100) : null;
    // 数据库：缓存库与诊断库可能是同一个文件（共用 SQLite 设计）→ 同 path 只列一行
    const cdb = d.cache_db || {}, gdb = d.dga_db || {};
    const base = (p) => p ? String(p).split('/').pop() : '';
    let db = '—';
    if (cdb.path && gdb.path && cdb.path === gdb.path) {
      db = `${base(cdb.path)} ${fmtBytes(cdb.size)}`;
    } else {
      const parts = [];
      if (cdb.path) parts.push(`${base(cdb.path)} ${fmtBytes(cdb.size)}`);
      if (gdb.path) parts.push(`${base(gdb.path)} ${fmtBytes(gdb.size)}`);
      if (parts.length) db = parts.join(' · ');
    }
    S.sysinfo = {
      cpu:  d.cpu_percent != null ? d.cpu_percent.toFixed(0) + ' %' : '—',
      mem:  d.mem_total ? `${fmtBytes(d.mem_total - (d.mem_available || 0))} / ${fmtBytes(d.mem_total)}（${memPct}%）` : '—',
      db,
      disk: d.disk ? `剩 ${fmtBytes(d.disk.free)} / ${fmtBytes(d.disk.total)}` : '—',
    };
  } catch (_) { /* 旧固件无 /api/sysinfo：保持 '—'，不报错 */ }
}
let _sysTimer = null;
function startSysinfoPoll() {
  if (_sysTimer) return;
  refreshSysinfo();
  _sysTimer = setInterval(refreshSysinfo, 5000);
}
window.pageInits.stats = startSysinfoPoll;   // 统计页首次装载即起轮询

// ── 启动编排 ──────────────────────────────────────────────────────────────────
// index.html 只引入本文件，启动全由这里驱动，优先级严格分层：
//   ① app.js 本身（最先，已在上方跑完：startSSE + 注册 store('rt')）
//   ② alpine.js → 主页 油中气体(DGA)（HMI 主屏优先出来，值随 SSE 数据线注入）
//   ③ 空闲后台【排队】预取其余子页（stats/config/logs）→ 点击只切 .active，无文件等待
async function boot() {
  try {
    await loadScript('/assets/alpine.js');   // 启动 Alpine（store('rt') 已注册，先后正确）
    await ensurePage('dga');                  // ★主页优先★ dga.js+trend.js+dga.html，注入即 active
  } catch (e) {
    const be = document.getElementById('boot-error');
    if (be) { document.getElementById('boot-error-msg').textContent = e.message; be.style.display = 'block'; }
    console.error('[boot]', e.message);
    return;                                  // 主页都没出来就别再预取，先把错误摆明
  }
  prefetchPages(['stats', 'config', 'logs']); // 主页已可见 → 后台排队预取，绝不阻塞
}

// 后台【串行排队】预取子页：一次一个、低优先（requestIdleCallback），装好但不显示。
// 之后点击导航 → ensurePage 命中"已装过"直接返回 → showPage 只切 .active，零文件等待。
function prefetchPages(names) {
  const idle = window.requestIdleCallback || (fn => setTimeout(fn, 200));
  let i = 0;
  const next = () => {
    if (i >= names.length) return;
    const name = names[i++];
    ensurePage(name).finally(() => idle(next));   // 排队：一个装完（含失败）再排下一个
  };
  idle(next);
}

// app.js 在 <head>，可能早于 body 解析完 → 等 DOM 就绪（.content-wrapper 存在）再 boot
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
else boot();
