/* boot_order_check.js — HMI 版信息架构 + 启动优先级 + 并发去重 回归（真静态服务器 + jsdom）
 *
 * 新结构（2026-07）：无左侧栏；主页=油中气体(DGA)；「▦ 统计」→ 统计枢纽页（含 主页/日志/
 * 配置 跳转 + 服务器资源）；点击气体行弹出趋势弹窗；monitor 页已删除。
 * 断言覆盖：
 *   [A] app.js 最先(排在 CSS 前) + 主页关键链 alpine/dga.js/trend.js/dga.html 并行 preload
 *   [B] app.js 一执行即开 SSE（数据线）
 *   [C] 主页 DGA 优先 active；dga.js+trend.js 各只加载一次；store('dga') 注册；趋势弹窗挂 body
 *   [D] 其余页 stats/config/logs 后台预取（隐藏）；每子页 JS 只加载一次；同刻仅一个 active
 *   [E] SSE 帧 → DGA 气体表渲染；有值显值、缺失/质量非GOOD→—（召回安全，不伪造 0）
 *   [F] 点击气体行 → 趋势弹窗打开
 *   [G] 统计页：主页/配置/日志 三个跳转按钮就位；服务器资源无后端时显示 —（不报错）
 *   [H] 控制台干净
 *   [I] ensurePage 并发去重（真复现 prefetch×click 竞态）
 */
const fs = require('fs');
const path = require('path');
const http = require('http');
const { JSDOM, VirtualConsole } = require('jsdom');

const WEB = '/projects/91/transformer/algorithm/edge_web/www';
const MIME = { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html' };

(async () => {
  // ── 本地静态服务器：伺服 www/ 真实文件；/api/* 给最小 200（数据接口非结构）────
  const server = http.createServer((req, res) => {
    const url = req.url.split('?')[0];
    if (url.startsWith('/api/')) {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      return res.end('{}');   // 诊断/sysinfo 等：空对象 → 前端优雅降级（未接入/—）
    }
    const f = path.join(WEB, url === '/' ? 'index.html' : url);
    if (fs.existsSync(f) && fs.statSync(f).isFile()) {
      res.writeHead(200, { 'Content-Type': MIME[path.extname(f)] || 'text/plain' });
      return res.end(fs.readFileSync(f));
    }
    res.writeHead(404); res.end('404');
  });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  const port = server.address().port;
  const base = `http://127.0.0.1:${port}`;

  const warnings = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => warnings.push('jsdomError: ' + (e.detail && e.detail.message || e.message || e)));
  vc.on('error', (m) => warnings.push('console.error: ' + m));
  vc.on('warn', (m) => warnings.push('console.warn: ' + m));

  let sseOpened = 0;
  const dom = await JSDOM.fromURL(base + '/', {
    runScripts: 'dangerously', resources: 'usable', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(window) {
      const nf = global.fetch;
      window.fetch = (u, o) => nf(String(u).startsWith('http') ? u : base + u, o);
      window.EventSource = function () { sseOpened++; this.close = () => {}; this.onmessage = null; this.onerror = null; window.__es = this; };
      window.requestIdleCallback = (fn) => setTimeout(fn, 0);
      window.cancelIdleCallback = (id) => clearTimeout(id);
      window.alert = () => {};
      const noop = new Proxy({}, { get: () => () => noop, set: () => true });
      window.HTMLCanvasElement.prototype.getContext = () => noop;
    },
  });
  const { window } = dom;
  const doc = window.document;
  const wait = (ms) => new Promise(r => setTimeout(r, ms));
  const fail = [];
  const ok = (cond, msg) => { console.log((cond ? '  OK   ' : '  失败 ') + msg); if (!cond) fail.push(msg); };
  const scriptCount = (s) => [...doc.querySelectorAll('script[src]')].filter(e => e.getAttribute('src').includes('/assets/' + s)).length;

  console.log('\n[A] app.js 加载优先级（静态）');
  const headHtml = fs.readFileSync(path.join(WEB, 'index.html'), 'utf8').split('</head>')[0];
  const appIdx = headHtml.indexOf('assets/app.js'), cssIdx = headHtml.indexOf('assets/style.css');
  ok(/<script[^>]*src=["']\/assets\/app\.js/.test(headHtml), 'app.js 以 <script src> 在 <head> 引入');
  ok(appIdx > 0 && appIdx < cssIdx, 'app.js 排在 style.css 之前（第一時間、不排在 CSS 后）');
  ok(/preload[^>]*alpine\.js/.test(headHtml) && /preload[^>]*dga\.js/.test(headHtml)
     && /preload[^>]*trend\.js/.test(headHtml) && /preload[^>]*dga\.html/.test(headHtml),
     '主页关键链 alpine/dga.js/trend.js/dga.html 均并行 preload');
  ok(!/sidebar|nav-item/.test(fs.readFileSync(path.join(WEB, 'index.html'), 'utf8')), 'index.html 已无左侧栏（HMI）');

  await wait(700);   // 等 boot：alpine → 主页 dga → 后台预取

  console.log('\n[B] 数据线：app.js 一执行即开 SSE');
  ok(sseOpened >= 1, `EventSource 已打开 ${sseOpened} 次`);

  console.log('\n[C] 主页 油中气体(DGA) 优先出屏');
  const dga = doc.getElementById('page-dga');
  ok(!!dga, 'page-dga 已注入');
  ok(dga && dga.classList.contains('active'), 'DGA 是 active（主页优先）');
  ok(!!(window.Alpine && window.Alpine.store('dga')), 'store(dga) 已注册');
  ok(scriptCount('dga.js') === 1 && scriptCount('trend.js') === 1, 'dga.js 与 trend.js 各只加载一次');
  ok(!!doc.getElementById('trend-modal'), '趋势弹窗 trend-modal 已挂 body');
  ok(typeof window.openTrend === 'function', 'openTrend（趋势弹窗）已就位');

  console.log('\n[D] 其余子页后台【排队】预取（DOM 就位但不显示）');
  for (const p of ['stats', 'config', 'logs']) {
    const el = doc.getElementById('page-' + p);
    ok(!!el, `page-${p} 已后台预取`);
    ok(el && !el.classList.contains('active'), `page-${p} 未显示`);
  }
  ok(doc.querySelectorAll('.page.active').length === 1, '同一时刻只有一个 active 页');
  ok(scriptCount('config.js') === 1 && scriptCount('device-modal.js') === 1, 'config.js/device-modal.js 各只加载一次');

  console.log('\n[E] SSE 帧 → DGA 气体表渲染（召回安全：缺失/质量非GOOD→—，不伪造 0）');
  const packet = { points: { dga_tx1: [
        { name: 'h2',       value: 42.5, quality: 'GOOD', unit: 'μL/L' },
        { name: 'co',       value: 180,  quality: 'GOOD', unit: 'μL/L' },
        { name: 'c2h2',     value: 5,    quality: 'BAD',  unit: 'μL/L' },   // 质量非GOOD → —
        { name: 'oil_temp', value: 61.2, quality: 'GOOD', unit: '℃' } ] },   // c2h4 缺失 → —
    status: { running: true, paused: false, total_polls: 9, total_errors: 0, mqtt_published: 7,
      devices: { dga_tx1: { protocol: 'iec61850' } }, broker: 'x:1883' }, logs: [] };
  ok(!!(window.__es && typeof window.__es.onmessage === 'function'), 'SSE onmessage 已挂载');
  window.__es.onmessage({ data: JSON.stringify(packet) });
  await wait(60);

  const rowByLabel = (lbl) => [...doc.querySelectorAll('#page-dga .gas-row')]
    .find(e => e.querySelector('.gl') && e.querySelector('.gl').textContent.trim() === lbl);
  const co = rowByLabel('一氧化碳'), h2 = rowByLabel('氢气'), c2h2 = rowByLabel('乙炔'), c2h4 = rowByLabel('乙烯');
  ok(!!co && /180/.test(co.querySelector('.gv').textContent), '一氧化碳 显示实时值');
  ok(!!h2 && /42/.test(h2.querySelector('.gv').textContent), '氢气 显示实时值');
  // 质量BAD：显示测得值但带 bad+sevna（红框·不可信），★不判为 sev0(绿)、不作诊断★
  ok(!!c2h2 && /5/.test(c2h2.querySelector('.gv').textContent)
     && /\bbad\b/.test(c2h2.className) && /sevna/.test(c2h2.className) && !/sev0/.test(c2h2.className),
     '乙炔(质量BAD) → 值带 bad+sevna 红框（不绿 sev0、不判定）');
  // 缺失(null)：显示 — 且 sevna，绝不伪造 0
  ok(!!c2h4 && c2h4.querySelector('.gv').textContent.trim() === '—'
     && /sevna/.test(c2h4.className) && !/sev0/.test(c2h4.className),
     '乙烯(缺失) → — 且 sevna（不伪造 0、不绿）');

  console.log('\n[F] 点击气体行 → 趋势弹窗打开');
  co.dispatchEvent(new window.Event('click', { bubbles: true }));
  await wait(20);
  ok(doc.getElementById('trend-modal').classList.contains('open'), '点一氧化碳 → trend-modal 打开');
  ok(/一氧化碳/.test(doc.getElementById('trend-title').textContent), '弹窗标题是该气体');
  window.closeTrend();
  ok(!doc.getElementById('trend-modal').classList.contains('open'), 'closeTrend 关闭弹窗');

  console.log('\n[G] 系统信息枢纽页（HMI 风格）：三个跳转 + 服务器资源（无后端→—）');
  const statsHtml = doc.getElementById('page-stats').innerHTML;
  ok(!!doc.querySelector('#page-stats .hmi') && !!doc.querySelector('#page-stats .hmi-panel'),
     '系统信息页用 HMI 风格（.hmi/.hmi-panel，与主页一致）');
  ok(/系统信息/.test(doc.querySelector('#page-stats .hmi-title h2').textContent), '标题为「系统信息」');
  ok(/showPage\('dga'/.test(statsHtml), '有「主页」跳转');
  ok(/showPage\('config'/.test(statsHtml), '有「配置管理」跳转');
  ok(/showPage\('logs'/.test(statsHtml), '有「系统日志」跳转');
  const sysVals = [...doc.querySelectorAll('#page-stats .stat-row .sv')].map(e => e.textContent.trim());
  ok(sysVals.includes('—'), '服务器资源无 /api/sysinfo 时显示 —（不报错、不假数据）');
  // 采集控制只保留 可恢复 的 暂停/启动；「停止程序」是自杀按钮（会连 Web 一起杀掉、现场无法再启），
  // 必须永久离开 HMI —— 见 handleApiControl stop→running=false == SIGTERM 同路。
  ok(/ctrl\('resume'\)/.test(statsHtml) && /ctrl\('pause'\)/.test(statsHtml), '采集控制含 启动/暂停（可恢复）');
  ok(!/停止程序/.test(statsHtml) && !/ctrl\('stop'\)/.test(statsHtml) && !/confirmStop/.test(statsHtml),
     '系统信息页不含「停止程序」自杀按钮（stop/confirmStop 均已移除）');
  ok(!/confirmStop/.test(fs.readFileSync(path.join(WEB, 'assets/app.js'), 'utf8')),
     'app.js 不再有 confirmStop 死函数');
  // 主页按钮文案已改为「系统信息」
  ok(/▦ 系统信息/.test(fs.readFileSync(path.join(WEB, 'pages/dga.html'), 'utf8')), '主页按钮文案为「系统信息」');

  console.log('\n[H] 无 console 报错');
  const noise = warnings.filter(w => !/Not implemented|Could not parse CSS|css|favicon/i.test(w));
  ok(noise.length === 0, `控制台干净（实得 ${noise.length} 条：${noise.slice(0, 3).join(' | ')}）`);

  console.log('\n[I] ensurePage 并发去重（真复现 prefetch×click 竞态）');
  {
    const dom2 = await JSDOM.fromURL(base + '/', {
      runScripts: 'dangerously', resources: 'usable', virtualConsole: vc,
      beforeParse(w) {
        const nf = global.fetch;
        w.fetch = (u, o) => nf(String(u).startsWith('http') ? u : base + u, o);
        w.EventSource = function () { this.close = () => {}; };
        w.requestIdleCallback = () => {};   // ★禁预取★ → logs 不会被后台装
        w.cancelIdleCallback = () => {};
        w.alert = () => {};
        const noop = new Proxy({}, { get: () => () => noop, set: () => true });
        w.HTMLCanvasElement.prototype.getContext = () => noop;
      },
    });
    const w = dom2.window;
    await wait(400);
    ok(!w.document.getElementById('page-logs'), '前提：logs 尚未加载（预取已禁）');
    await Promise.all([w.ensurePage('logs'), w.ensurePage('logs')]);
    const cnt = w.document.querySelectorAll('#page-logs').length;
    ok(cnt === 1, `并发两次 ensurePage(logs) 只注入一个 #page-logs（实得 ${cnt}；去重缺失时为 2）`);
    dom2.window.close();
  }

  console.log('\n' + '='.repeat(60));
  console.log(fail.length ? `失败 ${fail.length} 项:\n - ` + fail.join('\n - ') : '全部通过 ✓');
  console.log('='.repeat(60));
  server.close();
  process.exit(fail.length ? 1 : 0);
})().catch(e => { console.error('异常:', e); process.exit(1); });
