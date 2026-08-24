/* web_render_check.js — "油中气体"页渲染回归（jsdom，真跑懒加载装载器 + Alpine）
 *
 * ★为什么必须有这个测试★
 *   此前验收只 curl /api/all 与 /api/diagnosis 核对 JSON，全绿，就宣布"页面正常"——
 *   但页面在浏览器里**从来没显示过数据**：app.js 里 `let allDeviceData` 是顶层 let，
 *   而 let/const **不会**成为 window 的属性（只有 var 会），dga.js 作为独立脚本只能
 *   读 window.allDeviceData，于是永远拿到 undefined，页面一路走进"无DGA设备"分支。
 *   **API 契约正确 ≠ 页面渲染正确**。这个测试补的就是那道缺口。
 *
 * ═══════════════════════════════════════════════════════════════════════════
 * ★2026-08-13 重写：它自 2026-07-24 就是坏的，坏了整整二十天没人知道★
 * ═══════════════════════════════════════════════════════════════════════════
 * 坏的原因不是"哪句断言过时了"，是**被测对象换了两层**：
 *   ① 装载方式：index.html 里那份 `const PAGES/SCRIPTS` 清单没了，
 *      片段清单搬进 app.js 的 `PAGE_JS` / `PAGE_HTML_EXTRA`，导航时才拉；
 *   ② 渲染模型：`renderPts()` / `dgaDeviceIds()` / `onDgaDevChange()` **整套删了**，
 *      改成 Alpine store —— 数据进 `store('rt').devices`，显示由绑定自己重算。
 * 旧测试调的三个函数今天一个都不存在，所以它不是"断言失败"，是开跑就抛异常。
 *
 * ★教训（值得单独记）★：`stack.sh test` 把它标成"已知失效"照常打绿，
 * 于是"有一个坏测试"变成了长期背景噪声。**一个跑不起来的测试等于没有测试**，
 * 而它守的偏偏是本项目最要紧的那条显示层召回规则（见 [5]）——
 * 也就是说这二十天里，"不能表态时绝不显示绿色" 实际上是没有人守的。
 *
 * ★重写的取舍★：断言（[1]–[5] 的**意图**）一条不减地保留，只换驱动方式：
 *      renderPts(pts)        →  Alpine.store('rt').devices = pts  （＝SSE 灌入口）
 *      dgaDeviceIds()        →  Alpine.store('dga').ids
 *      onDgaDevChange()      →  Alpine.store('dga').dev = id
 * 而且这一版**不再手工拼装页面**：jsdom 的 requestInterceptor 把静态资源指到
 * 工作树 www/，让 app.js 的 boot()/ensurePage() 原样跑一遍 —— 于是装载器本身
 * （懒加载顺序、片段注入、失败兜底）也进了被测范围。上一次正是装载器改了而
 * 测试在自己拼装，所以它测不出装载器坏没坏。
 *
 * 前置：edge_web 正在 15680 上跑（拉一次真实 /api/all 当数据源）。
 * 跑法：  cd edge_web/test && node web_render_check.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM, requestInterceptor } = require('jsdom');

const WEB = path.resolve(__dirname, '..', 'www');
const ORIGIN = process.env.EDGE_WEB_URL || 'http://127.0.0.1:15680';

/* URL → 工作树里的文件。★指向 www/ 而不是让 jsdom 去打 15680★：
   跑着的那个进程用的是**编译进二进制**的副本（web_assets_gen.h），
   改了 www/ 不重编就测不到。测试要测工作树，不测上一次编译的快照。 */
const localPath = (u) => {
  const p = new URL(u, ORIGIN).pathname;
  return (p === '/' || p === '/index.html') ? `${WEB}/index.html` : WEB + p;
};
const MIME = { '.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html' };

(async () => {
  const api = await (await fetch(`${ORIGIN}/api/all?n=5`)).json();
  const devs = Object.keys(api.points);
  console.log('采集器实际上报设备:', devs.join(', '));

  /* ── 装载器声明的清单：从 app.js **解析**出来，不在测试里另抄一份 ──────────
     抄一份的下场就是上一版：装载器把清单从 index.html 搬进 app.js，
     测试还按旧位置找，于是它测的是一个已经不存在的东西。 */
  const appJs = fs.readFileSync(`${WEB}/assets/app.js`, 'utf8');
  const objFrom = (key) => {
    const m = appJs.match(new RegExp(`const ${key} = \\{([\\s\\S]*?)\\n\\};`));
    if (!m) throw new Error(`app.js 里找不到装载器的 ${key} 表 —— 装载器又改了结构，`
                            + `本测试必须跟着改（这正是它上次失效的原因）`);
    const out = {};
    for (const line of m[1].split('\n')) {
      const e = line.match(/^\s*(\w+):\s*\[([^\]]*)\]/);
      if (e) out[e[1]] = (e[2].match(/'([^']+)'/g) || []).map(s => s.replace(/'/g, ''));
    }
    return out;
  };
  const PAGE_JS = objFrom('PAGE_JS');
  const PAGE_HTML_EXTRA = objFrom('PAGE_HTML_EXTRA');
  const PAGES = Object.keys(PAGE_JS);
  // <head> 里静态引入的脚本（懒加载之外的那几个）
  const headScripts = [...fs.readFileSync(`${WEB}/index.html`, 'utf8')
    .matchAll(/<script[^>]*src=["']([^"']+)["']/g)].map(m => m[1]);
  // boot() 里硬编的 alpine.js —— 它不在任何清单里，漏打包一样白页
  const SCRIPTS_EXPECTED = [...new Set([...headScripts, '/assets/alpine.js',
                                        ...Object.values(PAGE_JS).flat()])];
  console.log('装载器声明的页面片段:', PAGES.join(', '));
  console.log('装载器声明的脚本    :', SCRIPTS_EXPECTED.join(', '));

  const fail = [];
  const ok = (cond, msg) => { console.log((cond ? '  OK   ' : '  失败 ') + msg); if (!cond) fail.push(msg); };

  /* ── 真跑装载器 ────────────────────────────────────────────────────────────
     静态资源由拦截器从 www/ 出，/api/* 放行到真的 edge_web。
     ★jsdom 29 没有 window.fetch★（只有 <script>/<link> 走拦截器），而
     ensurePage 用 fetch 拉片段 —— 不补就是所有子页都装不上，且只在
     #boot-error 里留一句话。用 beforeParse 在任何脚本跑之前补上。 */
  const html = fs.readFileSync(`${WEB}/index.html`, 'utf8');
  const missed = [];
  const dom = new JSDOM(html, {
    url: ORIGIN + '/',
    runScripts: 'dangerously',
    pretendToBeVisual: true,
    resources: {
      interceptors: [requestInterceptor((req) => {
        if (new URL(req.url).pathname.startsWith('/api/')) return undefined;  // 放行到真服务
        const f = localPath(req.url);
        if (!fs.existsSync(f)) { missed.push(new URL(req.url).pathname); return new Response('', { status: 404 }); }
        return new Response(fs.readFileSync(f),
          { headers: { 'Content-Type': MIME[path.extname(f)] || 'text/plain' } });
      })],
    },
    beforeParse(window) {
      window.fetch = async (u, opt) => {
        const url = new URL(u, ORIGIN);
        if (url.pathname.startsWith('/api/')) {
          /* ★只放行读操作★ 这条桥打的是**真在跑的采集器**。config 页被后台
             预取时会跑 pageInits.config → cfgLoad()（GET，安全），但同一个文件里
             就有 POST /api/config/full —— 那条路会拿浏览器侧拼出来的对象整份覆盖
             活配置并落盘。一个前端渲染回归没有任何理由去写生产配置，
             ★宁可当场炸也不要三周后从被抹掉的台账里倒查★。 */
          const m = ((opt && opt.method) || 'GET').toUpperCase();
          if (m !== 'GET' && m !== 'HEAD')
            throw new Error(`本测试禁止对真采集器发写操作：${m} ${url.pathname}`);
          return fetch(ORIGIN + url.pathname + url.search, opt);
        }
        const f = localPath(url.href);
        if (!fs.existsSync(f)) { missed.push(url.pathname); return { ok: false, status: 404, text: async () => '' }; }
        const body = fs.readFileSync(f, 'utf8');
        return { ok: true, status: 200, text: async () => body, json: async () => JSON.parse(body) };
      };
      // SSE 不接：本测试自己往 store('rt') 灌数据，才能精确控制每一帧
      window.EventSource = function () { this.close = () => {}; };
      // jsdom 无 canvas；趋势图不是本次验证对象。方法一律返回自身，
      // 好让 createLinearGradient().addColorStop() 这类链式调用不炸
      const noop = new Proxy({}, { get: () => () => noop, set: () => true });
      window.HTMLCanvasElement.prototype.getContext = () => noop;
    },
  });
  const { window } = dom;
  const pageErrs = [];
  window.addEventListener('error', (e) => pageErrs.push(e.message));

  const waitFor = async (fn, what, ms = 15000) => {
    const t0 = Date.now();
    for (;;) {
      if (fn()) return true;
      if (Date.now() - t0 > ms) {
        const be = window.document.getElementById('boot-error-msg');
        throw new Error(`${what} 超时（boot-error: ${(be && be.textContent) || '无'}）`);
      }
      await new Promise(r => setTimeout(r, 50));
    }
  };
  // Alpine 是异步刷新（queueMicrotask + MutationObserver），改完 store 要让它跑一拍
  const tick = () => new Promise(r => setTimeout(r, 60));

  // 降级提示是否处于隐藏态（x-show 会把它设成 display:none，而不是移出 DOM）
  const page_fallbackHidden = (w) => {
    const el = w.document.querySelector('[data-testid=limits-fallback]');
    return !el || w.getComputedStyle(el).display === 'none';
  };

  console.log('\n[0] 懒加载装载器（真跑 app.js 的 boot/ensurePage）');
  await waitFor(() => window.document.getElementById('page-dga'), '主页 DGA 片段');
  ok(true, 'boot() 装出了主页 page-dga（alpine.js → dga.js/trend.js → dga.html）');
  ok(typeof window.Alpine === 'object', 'Alpine 已启动');
  // 后台预取：其余子页最终都要装上。★这条守的是"点导航才发现装不上"★
  await waitFor(() => PAGES.every(n => window.document.getElementById('page-' + n)),
                '后台预取其余子页');
  ok(true, `prefetchPages 把 ${PAGES.join('/')} 都装上了`);
  ok(missed.length === 0, `装载过程有 ${missed.length} 个资源 404：${missed.join(', ')}`);
  /* ★清单不许悄悄变短★ objFrom 的正则要求 `name: [...]` 写在一行；哪天有人把
     PAGE_JS 的某一项折行，那一页就从 PAGES 里静默消失 —— 上面的预取断言和
     [0.1] 的打包断言都会跟着少测一页，而全部照样绿。所以拿磁盘上真实存在的
     pages/*.html 反查一遍：每个片段要么是某一页，要么是某页声明的附加片段。 */
  const onDisk = fs.readdirSync(`${WEB}/pages`).filter(f => f.endsWith('.html'))
    .map(f => '/pages/' + f);
  const accounted = new Set([...PAGES.map(n => `/pages/${n}.html`),
                             ...Object.values(PAGE_HTML_EXTRA).flat()]);
  const orphan = onDisk.filter(u => !accounted.has(u));
  ok(orphan.length === 0,
     `pages/ 下有 ${orphan.length} 个片段不在装载器清单里：${orphan.join(', ')}`
     + ' —— 要么是清单解析漏了（正则/折行），要么是真有没人装的死片段');
  ok(window.document.getElementById('boot-error').style.display !== 'block',
     '装载全程没有触发 #boot-error 兜底');

  /* [0.1] 生产内嵌模式的完整性。
     debug 模式整目录挂载伺服，少打包一个文件也看不出来；生产是把 www/ 编进
     二进制，漏一个就 404 白页 —— "开发好好的、装到现场才炸"。
     这里**真的跑一遍 gen_web.py**，断言产出的头文件里确实有每条路由。
     gen_web.py 已改成自动扫描（没有清单可 grep），所以这条不再是"清单对不对"，
     而是"扫描结果覆盖不覆盖装载器真的会去要的每一个 URL"。 */
  console.log('\n[0.1] 生产内嵌打包（真跑 gen_web.py）');
  const os = require('os'), cp = require('child_process');
  const hdr = path.join(os.tmpdir(), 'web_assets_check.h');
  const gen = cp.spawnSync('python3', [`${WEB}/../scripts/gen_web.py`, WEB, hdr], { encoding: 'utf8' });
  ok(gen.status === 0, `gen_web.py 退出码 ${gen.status}` + (gen.stderr || ''));
  const H = fs.existsSync(hdr) ? fs.readFileSync(hdr, 'utf8') : '';
  for (const url of [...PAGES.map(n => `/pages/${n}.html`),
                     ...Object.values(PAGE_HTML_EXTRA).flat(),
                     '/', '/index.html', ...SCRIPTS_EXPECTED]) {
    ok(H.includes(`"${url}"`), `已打包路由 ${url}`);
  }
  fs.existsSync(hdr) && fs.unlinkSync(hdr);

  /* [0.5] 拆分后的跨文件依赖。
     config.js 拆成 config.js + device-modal.js 后，后者依赖前者的顶层 let/函数。
     顶层 `let` **不会**成为 window 属性，但会进全局词法作用域，跨 <script> 可见
     —— 这正是当初 window.allDeviceData 那个 bug 的反面，容易记混，所以实测一次。 */
  console.log('\n[0.5] 拆分后的跨文件依赖');
  ok(window.eval('typeof devEdit') === 'function', 'device-modal.js 的 devEdit 已定义');
  ok(window.eval('typeof cfgLoad') === 'function', 'config.js 的 cfgLoad 已定义');
  ok(window.eval('typeof PROTO_LABELS') === 'object',
     'device-modal.js 能看到 config.js 的 PROTO_LABELS（顶层 let 跨文件共享）');
  ok(window.eval('typeof escHtml') === 'function', '共用工具函数 escHtml 可见');
  ok(window.eval('(function(){try{devModalReset();return "ok"}catch(e){return e.message}})()') === 'ok',
     'devModalReset() 跨文件调用 setVal 不抛异常');

  /* ── 数据入口 ─────────────────────────────────────────────────────────────
     ★走 pushRealtime，不直接写 store★ —— 它是 SSE 消息真正的落点
     （app.js:125），顺带把"数据到了但没进 store"这类接线错误一起测掉。 */
  /* ★必须连 alert_limits 一起灌★ 只灌 points 的话 store('rt').limits 永远是空，
     dga.js 的 liveRule() 每次返回 null，判级走的是**编译期那份全网梯子** ——
     按台分档整条路径零覆盖，而两把梯子今天数值相同，测试照样全绿。
     快照里本来就带着它（api 就是 /api/all 的整份响应），漏传是测试自己的疏忽。 */
  const feed = async (points, limits = api.alert_limits) => {
    window.pushRealtime({ points, alert_limits: limits }); await tick();
  };
  const store = (n) => window.Alpine.store(n);

  console.log('\n[1] 数据是否到得了 DGA 页');
  await feed(api.points);
  /* ★判级必须用本台那份阈值，不是编译期的全网梯子★（2026-08-14 按台分档 c 阶段）
     limitsLive=false 意味着正在用全网值 —— 对高电压等级的机器方向是**放宽**。
     这条一红，说明快照没带 alert_limits，或 liveRule 被改坏了。 */
  ok(window.Alpine.store('dga').limitsLive === true,
     '[1] 判级用的是本台阈值（limitsLive=true）—— ★false 意味着退回了编译期的'
     + '全网梯子，对高电压等级的机器方向是放宽★');
  ok(await page_fallbackHidden(window),
     '[1] 阈值是活的时候，不显示"正在用全网阈值"的降级提示');

  /* ★上面两条只证明"数据到了"，不证明判级真的在用它★
     实测：把 liveRule() 改成恒返回 null（等于整条按台分档路径失效），
     limitsLive 依然是 true —— 它读的是 store，而判级走的是 ruleFor。
     所以这里端到端验一次：临时给本台灌一把**明显不同**的 h2 梯子，
     一个在全网梯子下判"正常"的值必须立刻变成最高级。
     不这么验的话，按台分档在显示层可以整条失效而测试全绿。 */
  {
    const dev = window.Alpine.store('dga').curDev;
    const tight = JSON.parse(JSON.stringify(api.alert_limits));
    tight[dev].h2 = { warn: 1, alarm: 2, danger: null, trip: 3, op: '>' };
    const pts = JSON.parse(JSON.stringify(api.points));
    pts[dev].forEach((p) => {
      if (String(p.name).toLowerCase() === 'h2') { p.value = 50; p.quality = 'GOOD'; }
    });
    await feed(pts, tight);
    const row = [...window.document.querySelectorAll('.gas-row')]
      .find((e) => e.querySelector('.gl') && e.querySelector('.gl').textContent === '氢气');
    ok(row && /\bsev4\b/.test(row.className),
       `[1] ★按台阈值没有驱动判级★ H2=50 在本台梯子(1/2/—/3)下应是 sev4，`
       + `全网梯子(100/300/—/700)下是 sev0；实得 "${row ? row.className : '(没找到氢气行)'}"`);
    await feed(api.points);        // 复原，后面的用例仍按真实阈值跑
  }
  ok(Object.keys(store('rt').devices).length > 0,
     `store('rt').devices 有 ${Object.keys(store('rt').devices).length} 台`);
  const ids = [...store('dga').ids];
  ok(ids.length > 0, `store('dga').ids -> [${ids.join(', ')}]`);

  const doc = window.document;
  const rowsOf = (sel) => [...doc.querySelectorAll(sel)].map(e => e.textContent.trim());
  const rows = rowsOf('#dga-left .gas-row, #dga-right .gas-row');
  console.log('\n[2] 页面渲染结果');
  console.log('  设备下拉:', doc.getElementById('dga-dsel').value);
  console.log('  铭牌    :', doc.getElementById('dga-nameplate').textContent);
  console.log('  时间    :', doc.getElementById('dga-clock').textContent);
  console.log('  状态    :', doc.getElementById('dga-state').textContent);
  console.log('  气体行  :', rows.length, '行 ->', rows.slice(0, 4).join(' | '));

  ok(rows.length > 0, '气体行已渲染');
  const withVal = rows.filter(r => !/—/.test(r));
  ok(withVal.length >= 5, `有实际数值的行 ${withVal.length} 行（应 >=5：五种气体）`);
  /* ★查渲染出来的行，不查 innerHTML★ —— 空态那句话写在 <template x-if> 里，
     模板标签本身永远留在 DOM 上，innerHTML 里**任何时候**都能搜到"无DGA设备"。
     用 innerHTML 断言在 Alpine 下恒失败（旧版是命令式拼 HTML，才成立）。 */
  ok(!rows.some(r => /无DGA设备/.test(r)), '不是"无DGA设备"（空态模板未被渲染出来）');

  const alarms = [...doc.querySelectorAll('#dga-alarms .alm-row')];
  const na = alarms.filter(a => a.className.includes('na')).length;
  console.log('  告警灯  :', alarms.length, '个，其中无数据(na)', na, '个');
  ok(alarms.length > 0 && na < alarms.length, '告警灯有有效判定，非全部无数据');

  // [3] 画面定格
  console.log('\n[3] 画面定格（停止/开始）');
  window.dgaFreeze();
  await tick();
  const frozenClock = doc.getElementById('dga-clock').textContent;
  const frozenRows = rowsOf('#dga-right .gas-row');
  ok(doc.getElementById('page-dga').classList.contains('frozen'), 'page-dga 加上了 frozen 类（面板变色）');
  ok(/已定格/.test(frozenClock), `时间戳带【已定格】: ${frozenClock}`);
  ok(/停止刷新|定格/.test(doc.getElementById('dga-state').textContent),
     `状态: ${doc.getElementById('dga-state').textContent}`);

  // 灌入变化后的新数据，定格中的数字必须不动
  const bumped = JSON.parse(JSON.stringify(api.points));
  for (const d of Object.keys(bumped))
    bumped[d].forEach(p => { if (p.value != null) p.value = Number(p.value) + 999; });
  await feed(bumped);
  ok(JSON.stringify(rowsOf('#dga-right .gas-row')) === JSON.stringify(frozenRows),
     '新数据到达后，定格中的数字纹丝不动');

  window.dgaResume();
  await feed(bumped);
  ok(!doc.getElementById('page-dga').classList.contains('frozen'), '恢复后 frozen 类已移除');
  ok(JSON.stringify(rowsOf('#dga-right .gas-row')) !== JSON.stringify(frozenRows),
     '恢复后数字跟上了新数据');

  // [4] 切台不串味：定格 A 后切到 B，B 必须是实时的
  console.log('\n[4] 定格互不串台');
  const pickDev = async (id) => { store('dga').dev = id; await tick(); };
  if (ids.length >= 2) {
    await pickDev(ids[0]);
    window.dgaFreeze(); await tick();
    const aFrozen = rowsOf('#dga-right .gas-row');
    await pickDev(ids[1]);
    ok(!doc.getElementById('page-dga').classList.contains('frozen'),
       `切到 ${ids[1]} 后不再是定格态`);
    ok(JSON.stringify(rowsOf('#dga-right .gas-row')) !== JSON.stringify(aFrozen),
       `${ids[1]} 显示自己的实时值`);
    await pickDev(ids[0]);
    ok(doc.getElementById('page-dga').classList.contains('frozen'), `切回 ${ids[0]} 仍保持定格`);
    window.dgaResume(); await tick();
  } else {
    console.log('  (设备不足2台，跳过)');
  }

  // [5] 告警三级配色
  console.log('\n[5] 告警严重级别（橙/红/紫，正常绿，判不了灰）');
  /* 按**标签文字**定位行。★不要按数值文本前缀找★——CO2 常数是 1500，
     用 "150".startsWith 会抓到 CO2 那一行，测出假失败（已踩过）。
     drop=true 表示把该点从数据里整个删掉，用来测"无数据"分支。 */
  const sevCase = async (name, label, value, { quality, drop } = {}) => {
    const pts = JSON.parse(JSON.stringify(api.points));
    const dev = ids[0];
    pts[dev] = pts[dev].filter(p => !(drop && p.name.toLowerCase() === name));
    if (!drop) {
      let hit = false;
      pts[dev].forEach(p => {
        if (p.name.toLowerCase() === name) { p.value = value; if (quality) p.quality = quality; hit = true; }
      });
      if (!hit) pts[dev].push({ name, value, quality: quality || 'GOOD', unit: '', description: '' });
    }
    await pickDev(dev);
    await feed(pts);
    const target = [...doc.querySelectorAll('.gas-row')]
      .find(e => e.querySelector('.gl') && e.querySelector('.gl').textContent === label);
    return target ? target.className : '(未找到行)';
  };

  /* ★探针值从活阈值梯子上算，不写死★
     旧版写死 `h2 阈值 [100,200,400]` 并断言 250→sev2、500→sev3。阈值在
     2026-08-07（手册 v2）改成了 [100, 300, null, 700]，于是这两条**本该失败** ——
     只是那时整个测试已经跑不起来，没人看见。写死阈值的测试改一次阈值就得改一次，
     而改阈值的人未必知道它原本在防什么（同 test_gas_levels_and_rate.py 里
     "★不写死油量★" 那条）。所以这里只写死一件事：**梯子上第 i 级被跨过，
     显示就必须是第 i 级**。 */
  /* ★探针要从**判级真正用的那把梯子**上取★
     此前取的是 `ALERT_LIMITS_GEN.h2`（编译期全网那份）。按台分档接上之后，
     判级用的是 store('rt').limits[curDev].h2 —— 一旦哪台带了 h2 覆盖，
     探针由一份算、判级由另一份判，测出来的是假失败（或更糟：假通过）。 */
  const LADDER = (() => {                       // ★jsdom 不是 Playwright，没有 page★
    const dev = window.Alpine.store('dga').curDev;
    const h = ((window.Alpine.store('rt').limits || {})[dev] || {}).h2;
    return h ? { op: h.op, v: [h.warn, h.alarm, h.danger, h.trip] }
             : window.eval('ALERT_LIMITS_GEN.h2');
  })();
  console.log('  氢气活阈值梯子:', JSON.stringify(LADDER));
  const cal = LADDER.v.map((x, i) => [i, x]).filter(([, x]) => x != null);
  ok(cal.length >= 2, `氢气至少要有两级标定值才测得出分级（实得 ${cal.length} 级）`);
  // 第一级以下 = 正常
  ok(/\bsev0\b/.test(await sevCase('h2', '氢气', cal[0][1] * 0.5)),
     `H2=${cal[0][1] * 0.5}（低于一级阈 ${cal[0][1]}）-> sev0 绿(正常)`);
  // 逐级跨过：取"刚过本级、离下一级还远"的值，期望电平 = 本级在梯子上的序号+1
  for (let k = 0; k < cal.length; k++) {
    const [idx, val] = cal[k];
    const next = k + 1 < cal.length ? cal[k + 1][1] : val * 2;
    const probe = Math.min(val + Math.max(val * 0.1, 0.1), (val + next) / 2);
    const want = idx + 1;                                  // ★序号按梯子原位算★
    const cls = await sevCase('h2', '氢气', probe);
    ok(new RegExp(`\\bsev${want}\\b`).test(cls),
       `H2=${probe}（跨过第 ${want} 级阈 ${val}，下一级 ${next}）-> sev${want}（实得 ${cls.replace('gas-row ', '')}）`);
  }
  /* ★null 级必须被跳过，不能当 0 用★
     `v >= null` 会被 JS 强制成 `v >= 0` —— 恒成立，于是每一项都升一级，
     ★静默且全局★。梯子里有 null 时专门验一次：落在"null 级"区间的值，
     电平必须停在下面那个已标定的级上，不能因为 null 而多升一级。 */
  const nullIdx = LADDER.v.findIndex((x) => x == null);
  if (nullIdx > 0) {
    const below = LADDER.v.slice(0, nullIdx).filter(x => x != null).pop();
    const above = LADDER.v.slice(nullIdx + 1).find(x => x != null);
    const probe = above ? (below + above) / 2 : below * 1.5;
    const want = LADDER.v.slice(0, nullIdx).filter(x => x != null).length;
    ok(new RegExp(`\\bsev${want}\\b`).test(await sevCase('h2', '氢气', probe)),
       `H2=${probe} 落在未标定的第 ${nullIdx + 1} 级区间 -> 停在 sev${want}，null 级被跳过`);
  } else {
    console.log('  · 提示：氢气梯子当前四级全标定，"null 级必须跳过"这条本轮无素材');
  }

  // ★★最要紧的三条：不能表态时绝不显示绿色★★
  ok(/\bsevna\b/.test(await sevCase('h2', '氢气', 500, { quality: 'BAD' })),
     '质量BAD -> sevna 灰虚线（不是绿，也不看数值）');
  ok(/\bsevna\b/.test(await sevCase('h2', '氢气', 0, { drop: true })),
     '该点整个缺失 -> sevna 灰虚线（不是绿）');
  const noThr = await sevCase('o2', '氧气', 6000);
  ok(/\bsevnt\b/.test(noThr) && !/\bsev0\b/.test(noThr),
     `氧气(有数但无告警阈值) -> sevnt 中性实线，与"无数据"区分（实得 ${noThr.replace('gas-row ', '')}）`);

  // 告警灯：正常态应全绿；缺数据时该项必须变灰而不是留绿
  const lampCls = () => [...doc.querySelectorAll('#dga-alarms .alm-row')]
    .map(e => e.className.replace('alm-row ', '').trim());
  await feed(api.points);
  console.log('  告警灯(全量数据):', lampCls().join(', '));
  ok(lampCls().every(c => /^lv[0-4]$/.test(c)), '数据齐全时告警灯全部有判定');
  await sevCase('oil_temp', '油温', 0, { drop: true });
  const naLamp = [...doc.querySelectorAll('#dga-alarms .alm-row')]
    .find(e => e.textContent.includes('油温'));
  ok(naLamp && /\bna\b/.test(naLamp.className),
     `抽掉油温后"油温告警"灯 -> ${naLamp ? naLamp.className.replace('alm-row ', '') : '?'}（必须是灰，不能留绿）`);

  if (pageErrs.length) console.log('\n页面未捕获异常:', pageErrs.slice(0, 5).join(' | '));
  ok(pageErrs.length === 0, `页面有 ${pageErrs.length} 个未捕获异常`);

  console.log('\n' + '='.repeat(60));
  console.log(fail.length ? `失败 ${fail.length} 项:\n - ` + fail.join('\n - ') : '全部通过');
  console.log('='.repeat(60));
  process.exit(fail.length ? 1 : 0);
})().catch(e => { console.error('异常:', e); process.exit(1); });
