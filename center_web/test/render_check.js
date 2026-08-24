/* render_check.js — center_web 前端渲染回归（Playwright + 真实后端）
 *
 * ★为什么必须有这个测试★
 * 「接口全 200」不能证明页面能看。前端框架挂载前页面是空的，
 * 只要脚本抛一个异常，页面就**全白**，而所有 curl 检查依然全绿。
 * 这正是本项目最忌讳的那类"看起来正常"。
 *
 * ★下面 [A]–[G] 是规格，不是测试★
 * 换前端框架时断言本身不该改，只有"怎么拿到被测函数"这类钩子会变。
 * Alpine 版靠 `_x_dataStack[0]`（依赖框架内部结构）；
 * Vue 版改成 main.ts 把纯函数挂到 `window.__test__` —— ★这个做法与框架无关★，
 * 下次再换框架也不用动本文件。
 *
 * 迁移纪律（advisor 定）：先让本文件对旧版跑绿 → 再逐页迁移 →
 * 新页跑绿之后旧页才下线 → 绝不整体切换。
 *
 * 跑法（需 center_web 在 15690 上运行）：  npm test
 */
const { chromium } = require('playwright');

const BASE = process.env.CENTER_WEB_URL || 'http://localhost:15690';
const fails = [];
const ok = (cond, msg) => { if (!cond) fails.push(msg); };

(async () => {
  try {
    const r = await fetch(BASE + '/api/health');
    if (!r.ok) throw new Error('HTTP ' + r.status);
  } catch (e) {
    console.error(`✗ center_web 未在 ${BASE} 运行：${e.message}`);
    process.exit(2);
  }

  const browser = await chromium.launch();
  const page = await (await browser.newContext()).newPage();

  const problems = [];
  const apiCalls = [];
  page.on('pageerror', (e) => problems.push('未捕获异常: ' + e.message));
  page.on('console', (m) => m.type() === 'error' && problems.push('console.error: ' + m.text()));
  page.on('request', (r) => {
    const u = new URL(r.url());
    if (u.pathname.startsWith('/api/')) apiCalls.push(u.pathname + u.search);
  });

  await page.goto(BASE + '/');
  await page.waitForSelector('[data-testid=tx-rows] .el-table__row', { timeout: 25000 })
    .catch(() => fails.push('[C] 总览表格一直没有行 —— 页面可能全白'));

  // [B] 汇总卡片渲染出真实数字（不是占位符）
  const nums = (await page.locator('[data-testid=card-num]').allTextContents()).map((s) => s.trim());
  ok(nums.length >= 4, `[B] 汇总卡片没渲染出来（只有 ${nums.length} 个）`);
  ok(nums.some((n) => /^\d+$/.test(n)), `[B] 卡片全是占位符，数据没绑上: ${JSON.stringify(nums)}`);

  // [C] 表格有行
  const rows = await page.locator('[data-testid=tx-rows] .el-table__row').count();
  ok(rows > 0, '[C] 变压器表格一行都没有');

  // [E] 报警事件页
  //   ★不能再断言"必须有行"★ 2026-08-13 给 SOE 加了复位保持（去抖）之后，
  //   **没有事件才是常态** —— 健康机群一天没有报警跳变完全正常，旧断言等于
  //   在要求"现场必须一直有报警"。但也不能改成"随便什么都行"：要守的是
  //   ★空态与故障态必须分得开★（本项目的老规矩：空数据和查不到长得一样最危险）。
  await page.click('a[href="/alerts"]');
  await page.waitForTimeout(2200);
  {
    const nRows = await page.locator('[data-testid=alert-rows] .el-table__row').count();
    const nEmpty = await page.locator('[data-testid=alert-empty]').count();
    const nErr = await page.locator('[data-testid=error]').count();
    ok(nErr === 0, '[E] 报警事件页报了取数失败');
    ok(nRows > 0 || nEmpty > 0,
       '[E] 报警事件页既没有行、也没有明说"这段时间没有事件" —— 空白页分不出"真没事"和"页坏了"');
    ok(!(nRows > 0 && nEmpty > 0), '[E] 有行的同时还显示空态提示，两者互斥');
    if (nRows === 0) {
      const t = (await page.locator('[data-testid=alert-empty]').innerText()).trim();
      // 空态必须把去抖规则说出来：否则一次被压掉的抖动会被当成"系统漏了事件"
      ok(/复位|保持|连续/.test(t) && /不会被延迟|不会被吞|不会被延迟或吞掉/.test(t),
         `[E] 空态没有说明去抖规则与"置位不延迟"，值班员会以为是漏报（实际："${t}"）`);
      console.log('  · [E] 提示：当前窗口无报警事件，走的是空态分支（去抖生效后这是常态）');
    }
  }

  // [G] ★时间窗被后端收窄时界面必须说实话★（不下钻单台时上限 72h）
  await page.locator('.filters .el-select').first().click();
  await page.waitForTimeout(400);
  await page.locator('.el-select-dropdown__item', { hasText: '近 7 天' }).click();
  await page.waitForTimeout(2200);
  ok(await page.locator('[data-testid=clamped]').count() > 0,
     '[G] 选 168h 未下钻应被收窄到 72h 并**显式提示**，但没有提示');

  // [E] 复检工单页
  await page.click('a[href="/reviews"]');
  await page.waitForTimeout(2200);
  ok(await page.locator('[data-testid=review-rows]').count() > 0, '[E] 复检工单页没渲染出表格');

  // [A] 脚本健康（放在走完三页之后，覆盖面更大）
  ok(problems.length === 0, `[A] 控制台不干净:\n    ${problems.join('\n    ')}`);

  // [F] ★召回安全★ —— 这几条是业务红线，不是显示偏好
  const recall = await page.evaluate(() => {
    const t = window.__test__;
    if (!t) return null;
    return {
      nullVerdict: t.verdictText(null),
      undefVerdict: t.verdictText(undefined),
      review: t.verdictText('REVIEW'),
      bothMasks: t.tagText({ event_warn: 1, event_alarm: 1 }),
      warnOnly: t.tagText({ event_warn: 1, event_alarm: 0 }),
      missingNum: t.num(null),
      zeroNum: t.num(0),
    };
  });
  ok(recall !== null, '[F] window.__test__ 未暴露 —— main.ts 少了那一行，红线断言全部落空');
  if (recall) {
    ok(recall.nullVerdict === '暂无结论' && recall.undefVerdict === '暂无结论',
       `[F] 无结论必须显示"暂无结论"，绝不能显示"正常"，实际 ${recall.nullVerdict}`);
    ok(recall.review === '需复检', '[F] REVIEW 应显示"需复检"');
    ok(recall.bothMasks === '告警',
       '[F] ★alarm 位是 warn 的子集★，两者同时置位时必须判为"告警"');
    ok(recall.warnOnly === '注意', '[F] 仅 warn 置位应判为"注意"');
    // ★缺失显 —，绝不补 0★：0 是有意义的测量值
    ok(recall.missingNum === '—', `[F] 缺失值必须显示 —，实际 ${recall.missingNum}`);
    ok(recall.zeroNum === '0.00', `[F] 真实的 0 要照常显示，实际 ${recall.zeroNum}`);
  }

  // [D] ★作用域★：所有 /api 调用都带 company（companies/health 本身除外）
  //     必须放在走完三页之后 —— alerts/reviews 的请求是在 [E] 里才发出的
  const scoped = apiCalls.filter(
    (u) => !u.startsWith('/api/companies') && !u.startsWith('/api/health'));
  ok(scoped.length > 0, '[D] 没观察到任何 /api 调用');
  ok(scoped.some((u) => u.startsWith('/api/alerts')) && scoped.some((u) => u.startsWith('/api/reviews')),
     `[D] 断言没覆盖到 alerts/reviews（观察到: ${scoped.join(' ')}）`);
  const noScope = scoped.filter((u) => !u.includes('company='));
  ok(noScope.length === 0,
     `[D] 以下请求漏带 company 作用域（后端不过滤照样 200，加鉴权时必炸）:\n    ${noScope.join('\n    ')}`);

  // [G] ★状态标签必须真的看得见★（2026-07-31 补：这里漏过一个存量缺陷）
  //     el-tag 默认套 `el-zoom-in-center` 过渡，而这套过渡的 CSS **没进包**
  //     （按需引入只带组件自身样式）。元素永远停在 enter-from：opacity 0、
  //     width 0 —— DOM 在、innerText 也对，**屏幕上一个字都没有**。
  //     总览表的"状态"列因此长期整列空白：T2 是告警，格子里什么都没有。
  //     ★所以断言的是 boundingBox，不是 count / innerText★ ——
  //     "元素存在"和"看得见"是两回事，本项目所有状态色块都吃这一条。
  for (const [path, label] of [['/?company=DEMO-A', '总览'],
                               ['/alerts?company=DEMO-A', '报警事件'],
                               ['/reviews?company=DEMO-A', '复检工单']]) {
    await page.goto(BASE + path);
    await page.waitForTimeout(2000);
    const tags = page.locator('.el-tag');
    const n = await tags.count();
    for (let i = 0; i < Math.min(n, 5); i++) {
      const bb = await tags.nth(i).boundingBox();
      const txt = (await tags.nth(i).innerText()).trim();
      ok(bb && bb.width > 10 && bb.height > 8,
         `[G] ${label}页状态标签"${txt}"渲染成了 0 尺寸（${JSON.stringify(bb)}）`
         + ' —— 值班员在屏幕上看不到任何状态');
    }
  }

  await browser.close();

  if (fails.length) {
    console.error(`✗ render_check 失败 ${fails.length} 项:\n${fails.map((f) => '  ' + f).join('\n')}`);
    process.exit(1);
  }
  console.log(`✓ render_check 全部通过（卡片 ${JSON.stringify(nums)} / 表格 ${rows} 行 / `
            + `${scoped.length} 次 API 调用均带作用域 / 三页无 JS 错误）`);
})().catch((e) => { console.error('✗ render_check 异常:', e); process.exit(1); });
