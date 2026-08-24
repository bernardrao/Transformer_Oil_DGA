/* render_check.js — adv_edge_web 前端渲染回归（Playwright + 真实后端）
 *
 * ★为什么必须有这个测试★
 * 「接口全 200」不能证明页面能看。Vue 挂载前页面是空的，只要脚本抛一个异常，
 * 页面就**全白**，而所有 curl 检查依然全绿 —— 本项目最忌讳的"看起来正常"。
 *
 * ★[A]–[I] 是规格，不是测试★ 换框架时断言不该改，只有取被测函数的钩子会变
 * （main.ts 把纯函数挂到 window.__test__，与框架无关）。
 *
 * 与 center_web/test/render_check.js 的差别：
 *   · 作用域是 device 不是 company，且**允许不带**（边缘默认第一台）；
 *     边缘要守的是 [D]：给了本机没有的 device 必须 400。
 *   · 多了 [H]：未接入的子系统必须是**声明式不可用**，不是空表格。
 *
 * 跑法（需 adv_edge_web 在 15681 上运行）：  npm test
 */
const { chromium } = require('playwright');

const BASE = process.env.ADV_EDGE_URL || 'http://localhost:15681';
const fails = [];
const ok = (cond, msg) => { if (!cond) fails.push(msg); };

(async () => {
  try {
    const r = await fetch(BASE + '/api/health');
    if (!r.ok) throw new Error('HTTP ' + r.status);
  } catch (e) {
    console.error(`✗ adv_edge_web 未在 ${BASE} 运行：${e.message}`);
    process.exit(2);
  }

  const browser = await chromium.launch();
  // ★竖屏★ 现场是 1080×1920 壁挂屏。用桌面宽度跑等于没测真实布局。
  const page = await (await browser.newContext({
    viewport: { width: 1080, height: 1920 },
  })).newPage();

  const problems = [];
  const apiCalls = [];
  page.on('pageerror', (e) => problems.push('未捕获异常: ' + e.message));
  page.on('console', (m) => m.type() === 'error' && problems.push('console.error: ' + m.text()));
  page.on('request', (r) => {
    const u = new URL(r.url());
    if (u.pathname.startsWith('/api/')) apiCalls.push(u.pathname + u.search);
  });

  // [C] 首页渲染出真实数据
  await page.goto(BASE + '/');
  await page.waitForSelector('[data-testid=status-card]', { timeout: 25000 })
    .catch(() => fails.push('[C] 首页状态卡一直没出现 —— 页面可能全白'));

  // 首页的特征气体已改成柱状条（见 [M]），方格只剩"油质与接地电流"那一组
  const vals = (await page.locator('.cell .val').allTextContents()).map((s) => s.trim());
  ok(vals.length >= 5, `[B] 测点方格没渲染出来（只有 ${vals.length} 个）`);
  ok(vals.some((v) => /^-?\d+\.\d+$/.test(v)),
     `[B] 方格全是占位符，数据没绑上: ${JSON.stringify(vals.slice(0, 8))}`);
  const barRows = await page.locator('.bars .row').count();
  ok(barRows >= 9, `[B] 特征气体柱状条没渲染出来（只有 ${barRows} 行）`);

  // [C] 结论区必须有字（"暂无结论"也算，空白不算）
  const verdict = (await page.locator('[data-testid=verdict]').textContent() || '').trim();
  ok(verdict.length > 0, '[C] 智能决策区是空的');

  // ★评分区不得在告警时说"优秀/正常"★ 参考界面正是这样把告警盖住的。
  const statusTag = (await page.locator('[data-testid=status-tag]').textContent() || '').trim();
  const bodyText = await page.locator('.shell').innerText();
  if (statusTag === '告警') {
    ok(!/优秀/.test(bodyText),
       '[F] ★告警活跃时页面出现了"优秀"★ —— 这正是参考界面把告警盖住的那个坑');
  }

  // [E] 三个有数据的子页
  for (const [href, testid, label] of [
    ['/gas', 'trend-rows', '油中气体'],
    ['/oil', 'trend-rows', '油温油位'],
    ['/core', 'trend-rows', '铁芯夹件'],
  ]) {
    await page.click(`a[href="${href}"]`);
    await page.waitForTimeout(1800);
    ok(await page.locator(`[data-testid=${testid}] .el-table__row`).count() > 0,
       `[E] ${label}页趋势表没有数据`);
  }

  // [H] ★未接入的子系统必须是"声明式不可用"，不是空表格★
  //     空表格会把「未接入」「已接入但断链」「后端挂了」渲染成同一个样子。
  //     今天无害，等局放真接上、某天链路断了，页面还是那句"暂无数据"，没人会查。
  for (const [href, label] of [['/pd', '局放'], ['/vib', '振动'], ['/load', '负荷']]) {
    await page.click(`a[href="${href}"]`);
    await page.waitForTimeout(1200);
    const box = page.locator('[data-testid=unavailable]');
    ok(await box.count() > 0, `[H] ${label}页没有渲染"未接入"说明块`);
    const txt = (await box.textContent().catch(() => '') || '').trim();
    ok(txt.includes('未接入'), `[H] ${label}页缺少"未接入"字样，可能退化成了空表`);
    ok(txt.length > 30, `[H] ${label}页只有一句笼统的空话，缺少 reason（实际 ${txt.length} 字）`);
  }

  /* [N] ★诊断页：每一格都要能说出"没判过"★（2026-08-12 新增）
     这一页全是判据结果，最容易犯的错是把"没判过"渲染成"正常" ——
     一屏绿里混着几个其实没算的格子，没有人看得出来。所以这里不验"有几行"，
     验的是**不可判的那些行有没有把原因说出来**。

     现网此刻三台都落在这个分支上（低浓度 → 比值落不进 IEC 60599 表；
     基线只留了几天 → 月窗没有可比对的基线），★正好是最该验的状态★。 */
  await page.click('a[href="/diag"]');
  await page.waitForTimeout(1800);
  {
    const j = await (await fetch(BASE + '/api/diag')).json();

    // ① 三比值：code 为 null 时页面必须明说"不是正常"
    if (j.ratios.available && !j.ratios.code) {
      const t = (await page.locator('[data-testid=ratio-nocode]').textContent()
                  .catch(() => '') || '');
      ok(t.length > 0, '[N] ★比值法无结论，页面却没有渲染那段说明★ —— 空着=看起来正常');
      ok(/不是|未给出|无结论/.test(t),
         `[N] ★比值无结论的说明里没有否定字样★（"${t.trim().slice(0, 40)}"）—— `
         + '"没判过"必须写成"没判过"，不能只留三个比值数字让人自己猜');
    }

    // ② 速率：接口说 level=-1 的点，页面上那一行必须带 reason
    const bad = [];
    for (const w of ['daily', 'monthly', 'relative_monthly', 'absolute_gas']) {
      for (const [pt, r] of Object.entries(j.rates[w] || {})) {
        if (r.level !== -1) continue;
        const cell = page.locator(`[data-testid=rate-${w}] tr[data-point="${pt}"] .why`);
        const txt = (await cell.textContent().catch(() => '') || '').trim();
        if (txt.length < 5) bad.push(`${w}/${pt}（页面上是"${txt}"）`);
      }
    }
    ok(bad.length === 0,
       `[N] ★这些点接口判为"不可判"，页面却没说原因：${bad.join('、')}★ —— `
       + '不写原因的灰格子与"算过了、没超"在屏幕上分不开');

    // ③ ★不可判绝不能画成绿★（同 GasBars 那条纪律）
    const green = await page.evaluate(() => {
      const g = getComputedStyle(document.documentElement).getPropertyValue('--green').trim();
      const out = [];
      for (const tr of document.querySelectorAll('.rt tr[data-level="-1"]')) {
        const b = tr.querySelector('.badge');
        if (b && getComputedStyle(b).color === g) out.push(tr.getAttribute('data-point'));
      }
      return out;
    });
    ok(green.length === 0,
       `[N] ★不可判的点被画成了绿色：${green.join('、')}★ —— 绿的含义是"判过且合格"`);
  }

  // [A] 脚本健康（走完全部 8 页之后再看，覆盖面更大）
  await page.click('a[href="/system"]');
  await page.waitForTimeout(1500);
  ok(problems.length === 0, `[A] 控制台不干净:\n    ${problems.join('\n    ')}`);

  // [F] ★召回安全★ —— 业务红线，不是显示偏好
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
    ok(recall.missingNum === '—', `[F] 缺失值必须显示 —，实际 ${recall.missingNum}`);
    ok(recall.zeroNum === '0.00', `[F] 真实的 0 要照常显示，实际 ${recall.zeroNum}`);
  }

  // [D] ★作用域★：取数页的请求必须带 device。
  //     边缘允许省略 device（默认本机第一台），但一旦前端有了设备切换器，
  //     漏带就会切了没反应 —— 所以这里要求带数据的页面显式带上。
  const scopedPaths = ['/api/home', '/api/gas', '/api/oil', '/api/core'];
  const scoped = apiCalls.filter((u) => scopedPaths.some((p) => u.startsWith(p)));
  ok(scoped.length > 0, '[D] 没观察到任何带作用域的 /api 调用');
  const noScope = scoped.filter((u) => !u.includes('device='));
  ok(noScope.length === 0,
     `[D] 以下请求漏带 device 作用域（单台盒子上看起来完全正常）:\n    ${noScope.join('\n    ')}`);

  // [D] 后端侧：本机没有的 device 必须 400，不能静默回落到第一台
  const bad = await fetch(BASE + '/api/home?device=__no_such_device__');
  ok(bad.status === 400,
     `[D] 未知 device 应返回 400，实际 ${bad.status} —— 打错一个字母会静默显示成第一台的数据`);

  // [I] ★切设备后响应内容必须真的变★
  //     [D] 只验证请求**带了** device=，contract_check 只验证字段名 ——
  //     两者都不看"内容有没有跟着作用域走"。实测漏过一个真 bug：
  //     /api/home 的气体值按台过滤了，而 diagnosis 与工单数是全库查的，
  //     于是 T1（本来 0 张工单）显示成 2 张、结论还是 T3 的。
  //     这条压在召回链路上：工单不是本台的，"工单优先于结论"就毫无意义。
  const devs = await (await fetch(BASE + '/api/devices')).json();
  if (devs.length >= 2) {
    const grab = async (d) => {
      const r = await fetch(BASE + '/api/home?device=' + encodeURIComponent(d));
      const j = await r.json();
      return { tx: j.transformer_id, rev: j.open_reviews,
               diag: (j.diagnosis || {}).run_ts + '/' + (j.diagnosis || {}).decision };
    };
    const a = await grab(devs[0].device_id);
    const b = await grab(devs[devs.length - 1].device_id);
    ok(a.tx !== b.tx, `[I] 两台的 transformer_id 相同（${a.tx}）—— 作用域没换算`);
    ok(a.rev !== b.rev || a.diag !== b.diag,
       `[I] ★换了设备但工单数与诊断结论完全一样★（${a.rev}/${a.diag} vs ${b.rev}/${b.diag}）`
       + ' —— diagnosis/review_event 很可能没按 transformer_id 过滤');
  }

  // 顺带把设备切换器点一下 —— 否则这个控件从来没被测过
  if (await page.locator('[data-testid=device-switch]').count() > 0) {
    await page.goto(BASE + '/');
    await page.waitForTimeout(1500);
    await page.locator('[data-testid=device-switch]').click();
    await page.waitForTimeout(400);
    const items = page.locator('.el-select-dropdown__item');
    if (await items.count() > 1) {
      await items.nth(1).click();
      await page.waitForTimeout(1600);
      ok(apiCalls.some((u) => u.startsWith('/api/home') && u.includes('device=')),
         '[I] 切换设备后没有重新取数 —— 切了没反应');
    }
  }

  // [L] ★首页状态标签必须真的占地方★
  //     首页改成双列后，左列变窄，`.status` 这个 flex 容器把 el-tag 压成了
  //     width:0 —— 标签还在 DOM 里、innerText 也对，**屏幕上就是看不见**。
  //     "元素存在"和"看得见"是两回事，而这块显示的正是报警/正常。
  //     所以断言的是 boundingBox 的宽度，不是 count 也不是 innerText。
  await page.goto(BASE + '/');
  await page.waitForTimeout(1600);
  for (const w of [1080, 760]) {
    await page.setViewportSize({ width: w, height: 1400 });
    await page.waitForTimeout(500);
    const tag = page.locator('[data-testid=status-tag]');
    const bb = await tag.boundingBox();
    ok(bb && bb.width > 30 && bb.height > 10,
       `[L] ${w}px 宽下首页状态标签被挤没了：${JSON.stringify(bb)}`);
  }
  await page.setViewportSize({ width: 1080, height: 1920 });

  // [L] 系统页每台的状态标签同理（同一个 el-zoom-in-center 哑弹）
  await page.goto(BASE + '/system');
  await page.waitForTimeout(1800);
  const sysTags = page.locator('.el-table .el-tag');
  const sn = await sysTags.count();
  ok(sn > 0, '[L] 系统页没有渲染任何设备状态标签');
  for (let i = 0; i < Math.min(sn, 4); i++) {
    const bb = await sysTags.nth(i).boundingBox();
    const txt = (await sysTags.nth(i).innerText()).trim();
    ok(bb && bb.width > 10 && bb.height > 8,
       `[L] 系统页状态标签"${txt}"渲染成了 0 尺寸（${JSON.stringify(bb)}）`);
  }

  // [K] ★铭牌底栏必须跟着当前选中的那台走★
  //     台账现在来自 stack.json 的 nameplate 块。两个失败模式都要挡：
  //     ① 底栏读 devices[0] —— 切到 T3 还挂着 T1 的铭牌，等于把别台的
  //        型号/容量安在这台身上，检修时按错的容量算负荷率；
  //     ② "没配台账"退化成一排"—" —— 与"配了但缺某几项"分不出来，
  //        于是配置漏填会被当成"本系统就是没有台账"放过去。
  ok(devs.every((d) => d.nameplate), '[K] /api/devices 缺 nameplate 块');

  const unc = devs.filter((d) => d.nameplate && !d.nameplate.configured);

  // ★①和②的前提不同，必须分开判★
  // 原来两条共用一个 `if (cfg.length && unc.length)`。2026-08-13 给 T2/T3 补了
  // 铭牌（三台全部 configured=true）之后 `unc` 为空，于是**整块 [K] 一声不吭地
  // 不跑了** —— 连①这条与 configured 毫无关系的断言也跟着消失，而 render_check
  // 照样报全绿。★测试因为数据变了而停跑，比测试失败危险得多★：失败会喊，
  // 停跑不会，于是"底栏跟着作用域走"这条护栏就在没人知道的情况下没了。
  // 所以：①按它自己的前提（有两台铭牌能区分的设备）跑；②没有素材时**打印说明**，
  // 照 [M] "未设阈值分支本轮未覆盖" 的先例，绝不静默跳过。
  const pickDev = async (tx) => {
    await page.locator('[data-testid=device-switch]').click();
    await page.waitForTimeout(400);
    await page.locator('.el-select-dropdown__item', { hasText: tx }).first().click();
    await page.waitForTimeout(900);
  };

  /* [K2] ★铭牌缺项 → 首页红条★（2026-08-14 用户："没填铭牌，在首页直接报错误"）
     这里只验**等价性**：`nameplate_gap.ok === false` ⟺ 红条在。
     判定逻辑本身（哪几项算 blocking、哪几项不算）在
     `test/nameplate_gap_check.py` 里用构造数据钉 —— 现网三台都填齐了，
     渲染测试**没有素材**去验"该红时会红"，只能验"不该红时确实不红"。
     两个测试各管一半，只写其中一个都是假覆盖。 */
  for (const dv of devs) {
    const h = await (await fetch(BASE + '/api/home?device='
                                 + encodeURIComponent(dv.device_id))).json();
    await pickDev(dv.transformer_id);
    const shown = await page.locator('[data-testid=nameplate-gap]').count() > 0;
    ok(shown === (h.nameplate_gap.ok === false),
       `[K2] ${dv.transformer_id}：接口说 ok=${h.nameplate_gap.ok}，`
       + `首页红条${shown ? '在' : '不在'} —— 两者必须一致`);
    if (shown) {
      const t = (await page.locator('[data-testid=nameplate-gap]').innerText()).trim();
      ok(/voltage_kv|oil_mass_kg|oil_density/.test(t),
         `[K2] ${dv.transformer_id} 的红条没说清缺哪一项（实际："${t.slice(0, 60)}"）`);
    }
  }
  if (devs.every((d) => d.nameplate.voltage_kv && d.nameplate.oil_mass_kg))
    console.log('  · [K2] 提示：在册各台的关键铭牌都填齐了，'
                + '"红条该出现时会出现"本轮无素材 —— 由 nameplate_gap_check.py 用构造数据覆盖');

  /* ① 底栏必须跟着当前选中的那台走。
     ★不能拿任何**单个字段**当区分依据★ —— 这是第二次栽在同一个地方：
       · 第一版用 `configured` 区分 → 2026-08-13 三台都填了铭牌，整块停跑；
       · 第二版改用 `model` 区分   → 2026-08-14 用户说"T2 T3 的型号和 T1 一样"，
         三个型号又一样了，`otherDev` 变 undefined，这条又会打印"无素材"停跑。
     两次的共同点：拿"当前数据恰好有差异"的那个字段当支点，而台账**本来就该**
     在同型号机群上长得一样。所以改成不依赖任何特定字段的两条：
       ⓐ 逐台核对：选中谁，底栏就必须显示**谁自己的**每一项非空台账，
         并且★不能出现只属于别台的值★（这一条直接挡"底栏读 devices[0]"）；
       ⓑ 只要存在两台底栏文本不同，就必须真的不同（有区分素材时才判，
         没有时打印说明 —— 完全同型号的两台**没有任何铭牌字段能区分**，
         那是台账的固有性质，不是测试选错了字段）。 */
  await page.goto(BASE + '/');
  await page.waitForTimeout(1500);
  const NP_SHOWN = ['model', 'voltage_kv', 'capacity_kva', 'manufacturer',
                    'commissioned_on', 'oil_mass_kg', 'oil_density_kg_per_l'];
  const valsOf = (d) => new Set(NP_SHOWN.map((k) => d.nameplate[k]).filter(Boolean).map(String));
  const barText = {};
  for (const d of devs) {
    await pickDev(d.transformer_id);
    /* ⓒ ★底栏必须写明这是哪一台★（2026-08-14 用户提，也是这条断言的永久支点）
       变压器号是**唯一保证逐台不同**的东西 —— 同型号机群的型号/容量/电压/油量
       可以逐字相同，只有 identity 不会。所以它既是产品缺口（底栏在描述"当前这一台"
       却不说是哪一台），也顺手把"拿某个恰好有差异的字段当支点"那个循环终结了。
       ★在 configured 分支之外断言★：铭牌没配也必须知道自己在看谁 —— 那正是最需要看清的时候。 */
    const tx = (await page.locator('[data-testid=np-transformer]').innerText()).trim();
    ok(tx === d.transformer_id,
       `[K] 选中 ${d.transformer_id}，底栏的变压器号却是"${tx}" —— 底栏没跟作用域走`);

    const np = (await page.locator('[data-testid=nameplate]').innerText()).trim();
    if (!d.nameplate.configured) continue;      // 台账项的核对只对填过的那台有意义
    barText[d.transformer_id] = np;
    const mine = valsOf(d);
    const missing = [...mine].filter((v) => !np.includes(v));
    ok(missing.length === 0,
       `[K] 选中 ${d.transformer_id} 后底栏少了它自己的台账项 ${JSON.stringify(missing)}（实际："${np}"）`);
    // 只属于别台的值：出现即说明底栏挂的是别人的铭牌
    const foreign = devs.filter((o) => o !== d)
      .flatMap((o) => [...valsOf(o)].filter((v) => !mine.has(v)))
      .filter((v) => np.includes(v));
    ok(foreign.length === 0,
       `[K] ★选中 ${d.transformer_id}，底栏却出现了只属于别台的值 ${JSON.stringify(foreign)}★ —— 底栏没跟作用域走`);
  }
  const texts = Object.entries(barText);
  const pair = texts.find(([, t]) => t !== texts[0][1]);
  if (pair) {
    ok(pair[1] !== texts[0][1],
       `[K] ${texts[0][0]} 与 ${pair[0]} 的台账不同，底栏文本却一模一样 —— 底栏没跟作用域走`);
  } else {
    console.log('  · [K] 提示：在册各台的铭牌逐字相同（同型号机群的正常状态），'
                + '"两台底栏文本必须不同"本轮无素材 —— ⓐ 那条仍在逐台核对');
  }

  // ② 一项都没填的那台，底栏必须明说"铭牌未配置"，不排一行"—"。
  if (unc.length) {
    await page.goto(BASE + '/');
    await page.waitForTimeout(1500);
    await pickDev(unc[0].transformer_id);
    const np = (await page.locator('[data-testid=nameplate]').innerText()).trim();
    ok(await page.locator('[data-testid=nameplate-unset]').count() > 0,
       `[K] ${unc[0].transformer_id} 没配台账，底栏应明说"铭牌未配置"（实际："${np}"）`);
  } else {
    console.log('  · [K] 提示：三台都已填了铭牌（2026-08-13 起），'
                + '"铭牌未配置"灰态分支本轮未覆盖 —— 现场只填一台时它会重新被覆盖');
  }

  // [M] ★柱状条：颜色与长度必须真的随越限变★
  //     柱状图的全部内容就是"多长 + 什么颜色"。断言 count/innerText 一个字都
  //     碰不到这两样 —— 今天已经两次栽在"元素存在≠看得见"上了。
  //
  //     ★电平和颜色必须取自同一次 DOM 快照★
  //     第一版是"先调 /api/home 拿电平，再去页面上量颜色"，跑了一次就假失败：
  //     演示数据源约 5 秒一拍，两次读之间 h2 已经从 155 掉回 100 以下，
  //     于是"接口说注意、屏幕是绿的"。★那不是产品 bug，是测试自己制造的竞态★。
  //     现在只在页面里一次性读出每行的 data-level 与实际填充色，比对的是
  //     "同一时刻的电平与颜色"，与数据怎么跳无关。
  //
  //     ★颜色互相比，不比硬编码色值★：四套主题会重映射 --red/--yellow/--green
  //     （night 的黄是 #897300），钉死色值等于把测试绑在 day 主题上。
  {
    const scan = () => page.evaluate(() => [...document.querySelectorAll('.bars .row')]
      .map((r) => {
        const f = r.querySelector('.fill');
        return { key: r.getAttribute('data-point'),
                 level: r.getAttribute('data-level'),
                 w: f.getBoundingClientRect().width,
                 bg: getComputedStyle(f).backgroundColor,
                 trackBg: getComputedStyle(r.querySelector('.track')).backgroundColor,
                 over: !!r.querySelector('.over') };
      }));

    const devs2 = await (await fetch(BASE + '/api/devices')).json();
    const byLevel = {};          // level -> Set(颜色)
    // 哪些点没有阈值，问接口，别写死（配置随时会给某个点补上阈值）
    const h0 = await (await fetch(BASE + '/api/home')).json();
    const noLimit = new Set(Object.keys(h0.bars).filter((k) => !h0.bars[k].has_limit));
    let sawNoLimit = false;
    for (const dv of devs2) {
      // 掩码对账：本模块与采集器 alert_codes.h 漂移了就必须失败（纯接口，无竞态）
      const j = await (await fetch(BASE + '/api/home?device=' + encodeURIComponent(dv.device_id))).json();
      ok(j.mask_check && j.mask_check.agrees === true,
         `[M] ★${dv.transformer_id} 的报警口径与采集器掩码对不上★：`
         + (j.mask_check && j.mask_check.reason));

      await page.goto(BASE + '/');
      await page.waitForTimeout(1400);
      if (await page.locator('[data-testid=device-switch]').count() > 0) {
        await page.locator('[data-testid=device-switch]').click();
        await page.waitForTimeout(400);
        await page.locator('.el-select-dropdown__item', { hasText: dv.transformer_id })
          .first().click();
        await page.waitForTimeout(1300);
      }
      for (const r of await scan()) {
        (byLevel[r.level] = byLevel[r.level] || new Set()).add(r.bg);
        // ★无阈值的点绝不能画成有刻度的柱子★：绿=判过且合格，
        // 没阈值的量从没被判过，给个填充等于凭空造"合格"的印象。
        // ★不写死点名★ —— 2026-07-31 给 co/co2 补了阈值之后，写死 'co'
        // 的旧断言当场失效。哪些点有阈值是**配置**决定的，测试要跟着接口走。
        if (noLimit.has(r.key)) {
          sawNoLimit = true;
          ok(r.level === '-1', `[M] ${r.key} 没有阈值，电平应是 -1，实际 ${r.level}`);
          ok(r.w < 2, `[M] ★${r.key} 画出了 ${Math.round(r.w)}px 填充★ —— 它没有阈值`);
          ok(r.trackBg, `[M] ${r.key} 行的轨道没有底色，"不表态"与正常行分不开`);
        }
      }
    }
    // 现在（2026-07-31 起）气体卡上每个点都有阈值了，无阈值分支不再被覆盖 ——
    // 这不是失败，但要说出来，免得以为它还在被测。
    if (noLimit.size === 0)
      console.log('  · [M] 提示：气体卡上所有点都已配阈值，"未设阈值"灰态分支本轮未覆盖');
    else
      ok(sawNoLimit, `[M] 接口说 ${[...noLimit]} 没有阈值，但页面上没扫到这些行`);

    // ① 同一电平只能有一种颜色（颜色确实是电平的函数，不是碰巧）
    for (const [lv, set] of Object.entries(byLevel))
      ok(set.size === 1,
         `[M] 电平 ${lv} 出现了 ${set.size} 种颜色：${[...set].join(' / ')}`);
    // ② 不同电平必须是不同颜色 —— 相同就是"越限了但屏幕上看不出来"
    const seen = Object.entries(byLevel).map(([lv, s]) => [lv, [...s][0]]);
    for (const [la, ca] of seen) for (const [lb, cb] of seen)
      if (la < lb) ok(ca !== cb,
        `[M] ★电平 ${la} 与 ${lb} 颜色相同（${ca}）—— 越限没变色，屏幕上看不出告警★`);
    // ③ 至少见到两种电平，否则这条根本没被验证到（演示数据全正常时会这样）
    ok(seen.length >= 2,
       `[M] 三台的柱子只出现了 ${seen.length} 种电平（${seen.map((x) => x[0]).join(',')}），`
       + '越限变色这条没被真正验证 —— 需要一台带越限值的夹具');
  }

  // [M2] ★高等级(2/3/4)的画法★
  //      演示数据三台最高只到"注意"，上面那段永远扫不到电平 2/3 ——
  //      也就是说**这两级的渲染路径一次都没被走过**，样式写错了没人知道，
  //      直到现场真出一台危险级的变压器。
  //      判据逻辑本身由 edge_diagnose/tests/test_gas_levels_and_rate.py 用
  //      dga_2321.csv 的夹具覆盖（含 C++ 与界面两份实现对账）；这里补的是
  //      **画法**：把真实那一行克隆出来改成 2/3 级，量它到底长什么样。
  //      ★克隆而不是伪造 DOM★ —— scoped 样式带 data-v-xxx 哈希，
  //      凭空 createElement 的元素套不上这套 CSS，量出来的会是"没样式"的假象。
  {
    const styles = await page.evaluate(() => {
      const row = document.querySelector('.bars .row');
      if (!row) return null;
      const host = row.parentElement;
      const out = {};
      for (const cls of ['lv-ok', 'lv-warn', 'lv-alarm', 'lv-danger', 'lv-trip']) {
        const c = row.cloneNode(true);
        const track = c.querySelector('.track');
        track.className = 'track ' + cls;
        const fill = c.querySelector('.fill');
        fill.style.width = '60%';
        host.appendChild(c);
        const fs = getComputedStyle(fill), ts = getComputedStyle(track);
        out[cls] = { bg: fs.backgroundColor, img: fs.backgroundImage,
                     shadow: fs.boxShadow,
                     border: ts.borderTopWidth + ' ' + ts.borderTopColor };
        host.removeChild(c);
      }
      return out;
    });
    ok(styles, '[M2] 页面上一根柱子都没有，两级画法无从验证');
    if (styles) {
      const sig = (s) => [s.bg, s.img, s.shadow, s.border].join('|');
      const names = Object.keys(styles);
      for (const a of names) for (const b of names) {
        if (a >= b) continue;
        ok(sig(styles[a]) !== sig(styles[b]),
           `[M2] ★${a} 与 ${b} 在屏幕上完全一样★（${sig(styles[a])}）`
           + ' —— 四级判别白分了');
      }
      // ★四级四色（2026-08-06）★ 绿/橙/红/紫。此前"报警"与"告警"同为红、
      // 靠斜纹区分（调色板只有一个报警红）；theme.css 自调 --purple 之后改为
      // 色相区分，斜纹撤掉。所以这里不再验纹理，改验**填充色本身不同**。
      ok(styles['lv-danger'].bg !== styles['lv-alarm'].bg,
         `[M2] ★报警与告警填充同色★（${styles['lv-alarm'].bg}）—— 四级白分了`);
      ok(styles['lv-warn'].bg !== styles['lv-alarm'].bg
         && styles['lv-warn'].bg !== styles['lv-ok'].bg,
         '[M2] ★注意级的填充色与告警/正常撞色★');
      // ★描边这条不能撤★ 红↔紫正是红绿色觉异常者最容易混的一对，而两级的
      // 处置动作不同。颜色之外必须留一个不依赖色觉的通道。
      ok(styles['lv-danger'].border !== styles['lv-alarm'].border,
         '[M2] ★报警级的轨道描边与告警相同★ —— 色觉异常的值班员就只剩一个通道了');
      // ★第 4 级（停运，2026-08-07 加）★ 它与"报警"**故意共用紫色**（调色板
      // 没有第 6 个报警语义色，色相待用户定），所以这里不验色相，验的是那两个
      // 替代通道确实在：纹理（backgroundImage）与更粗的描边。
      // ★真正可靠的第三个通道是「停运」两个字★ —— 但它 **暂时没有测试覆盖**：
      // 那个 span 只在 bar.level === 4 时渲染，而现网所有点位的 trip 都未标定，
      // 页面上根本出不来这一档。克隆一个 .trip-tag 出来"验"等于自己造证据。
      // ★等第一台设备标定停运值时，必须回来补这条★（同 [M2] 当初补 2/3 级的理由）。
      ok(styles['lv-trip'].img !== styles['lv-danger'].img,
         '[M2] ★停运级与报警级填充完全一样★ —— 共用紫色时纹理是仅有的视觉差别');
      ok(styles['lv-trip'].border !== styles['lv-danger'].border,
         '[M2] ★停运级的轨道描边与报警级相同★');
    }
  }

  /* ★CSS 颜色解析：必须同时认 rgb()/rgba() 和 color(srgb …)★
     `color-mix()` 的**计算值**序列化成 `color(srgb 0.998 0.79 0.537)` ——
     0–1 浮点、空格分隔、没有逗号。用 `match(/\d+/g)` 去抓会得到
     ["0","998039","0","790196",…]，前三个是 0/998039/0 —— 数字全是垃圾，
     而且不报错：对比度算出一个荒唐值，断言照样给出"结论"。
     ★2026-08-12 真踩到了★（用户把刻度线改成 color-mix 之后）。 */
  const rgbOf = (c) => {
    const n = (c.match(/[\d.]+(?=%?)/g) || []).map(Number);
    if (/^color\(/.test(c)) {                       // color(srgb r g b [/ a]) 0–1
      const [r, g, b, a] = n;                       // 注意 n[0] 不是 srgb 里的数字
      return [r * 255, g * 255, b * 255, a === undefined ? 1 : a];
    }
    return [n[0], n[1], n[2], n[3] === undefined ? 1 : n[3]];   // rgb()/rgba() 0–255
  };
  const lumOf = (c) => { const [r, g, b] = rgbOf(c).slice(0, 3)
    .map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const ratioOf = (a, b) => { const [x, y] = [lumOf(a), lumOf(b)].sort((m, n) => n - m);
    return (x + 0.05) / (y + 0.05); };
  /** 色相(0–360) + 彩度(0–1)。深浅变体色相不变，所以拿它比"是不是同一个语义色"。 */
  const hueOf = (c) => {
    const [r, g, b] = rgbOf(c).slice(0, 3).map((v) => v / 255);
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
    let h = 0;
    if (d) h = mx === r ? 60 * (((g - b) / d) % 6)
            : mx === g ? 60 * ((b - r) / d + 2) : 60 * ((r - g) / d + 4);
    return { h: (h + 360) % 360, sat: mx ? d / mx : 0 };
  };

  /* [P] ★测点方格：越限的格子边框要上色，正常的不上色★
     （2026-08-14 用户："如果报警，就给上颜色"；随后补充："不报警，border 就不用改色了"）

     三条，前两条**永远有素材**，第三条不靠现网数据：
       ⓐ 等价性：有色类 ⟺ 电平 ≥1。多一格少一格都会当场红。
       ⓑ 电平 0 必须保持默认边框 —— 这是用户明确定的边界。满屏绿框会把
          真正该看的那一格淹掉，与"评分 99 分盖住告警"同病。
       ⓒ 四套主题下，每一级的边框都必须**真的换了颜色且加粗**。
          ★这条不能等现网真出告警才测★ —— 现网长期全是 0 级，等于永不覆盖。
          所以临时把类加到一个格子上量：验的是配色本身，与数据无关。
          ★对比度只报数、不失败★（用户 2026-08-14 定："不用管对比色，直接用
          已有颜色去作为 border"）—— 同 [M3] 的先例：配色是用户的决定，
          不该每调一次颜色就变红灯。但数要摆出来，将来要收口时不用重新量。 */
  {
    await page.goto(BASE + '/');
    await page.waitForTimeout(1800);
    const cells = await page.evaluate(() => [...document.querySelectorAll('.cell')].map((c) => ({
      pt: c.getAttribute('data-point'),
      lv: c.getAttribute('data-level'),
      cls: c.className,
      bw: parseFloat(getComputedStyle(c).borderTopWidth),
      bc: getComputedStyle(c).borderTopColor,
      bs: getComputedStyle(c).borderTopStyle,
    })));
    ok(cells.length > 0, '[P] 首页一个测点方格都没渲染出来');

    /* ⓐ′ ★逐级钉死"电平→边框类"这条映射★
       现网长期所有测点都是 0 级，下面 ⓐ 的等价性在这种数据下**抓不住**
       "越限却不上色" —— 实测：把映射改成恒返回空字符串，render_check 全绿。
       所以这条不看页面，直接验挂在 window.__test__ 上的纯函数（同 [F] 的手法）。 */
    const MAP = await page.evaluate(() => {
      const f = window.__test__ && window.__test__.gridLevelClass;
      if (!f) return null;
      const out = {};
      for (const lv of [-2, -1, 0, 1, 2, 3, 4, 5]) out[lv] = f(lv);
      out.null = f(null);
      out.undef = f(undefined);
      return out;
    });
    ok(MAP !== null,
       '[P] window.__test__.gridLevelClass 没暴露 —— 越限上色这条规则没有任何断言守着');
    if (MAP) {
      ok(MAP['1'] === 'lv-warn' && MAP['2'] === 'lv-alarm'
         && MAP['3'] === 'lv-danger' && MAP['4'] === 'lv-trip',
         `[P] ⓐ′ 1/2/3/4 级必须分别是橙/红/紫/紫加粗（实得 ${JSON.stringify(MAP)}）`
         + ' —— ★越限却不上色是漏报方向★');
      ok(MAP['0'] === '', `[P] ⓐ′ 0 级不许上色（用户定），实得 "${MAP['0']}"`);
      ok(MAP['-1'] === 'lv-none' && MAP['-2'] === 'lv-none',
         `[P] ⓐ′ 不可判必须是 lv-none（虚线，与"判过且合格"分开），实得 "${MAP['-1']}"`);
      ok(MAP.null === '' && MAP.undef === '',
         '[P] ⓐ′ 没有电平信息时一律不上色（★不是按"正常"上色★）');
      ok(MAP['5'] === 'lv-trip',
         `[P] ⓐ′ ★认不出的更高电平按已知最高一级画★（实得 "${MAP['5']}"）—— `
         + '梯子再加一级时，最严重那档绝不能渲染成"没数据"');
    }

    const COLORED = /\blv-(warn|alarm|danger|trip)\b/;
    const bad = cells.filter((c) => {
      const lv = c.lv === '' ? null : Number(c.lv);
      const colored = COLORED.test(c.cls);
      return colored !== (lv !== null && lv >= 1);
    });
    ok(bad.length === 0,
       `[P] ⓐ 边框上色与电平对不上：${bad.map((c) => `${c.pt}(lv=${c.lv},${c.cls})`).join('、')}`
       + ' —— ★越限却不上色是漏报方向★');

    const zero = cells.filter((c) => c.lv === '0');
    ok(zero.every((c) => !COLORED.test(c.cls) && c.bw <= 1.5),
       `[P] ⓑ 电平 0 的格子必须保持默认边框（用户定：不报警就不改色）：`
       + zero.filter((c) => COLORED.test(c.cls) || c.bw > 1.5).map((c) => c.pt).join('、'));

    const hot = cells.filter((c) => c.lv !== '' && Number(c.lv) >= 1);
    if (!hot.length)
      console.log('  · [P] 提示：现网此刻没有任何越限测点，'
                  + '"越限格子长什么样"由下面 ⓒ 用构造类覆盖');

    // ⓒ 四主题 × 四级：把类临时加到第一个格子上，量边框颜色与默认边框的反差
    const REPORT = [];
    for (const th of ['day', 'bright', 'dusk', 'night']) {
      for (const cls of ['lv-warn', 'lv-alarm', 'lv-danger', 'lv-trip']) {
        const m = await page.evaluate(([t, k]) => {
          document.documentElement.setAttribute('data-theme', t);
          const c = document.querySelector('.cell');
          const base = { c: getComputedStyle(c).borderTopColor,
                         w: parseFloat(getComputedStyle(c).borderTopWidth) };
          c.classList.add(k);
          const on = { c: getComputedStyle(c).borderTopColor,
                       w: parseFloat(getComputedStyle(c).borderTopWidth) };
          c.classList.remove(k);
          return { base, on, panel: getComputedStyle(c).backgroundColor };
        }, [th, cls]);
        ok(m.on.c !== m.base.c && m.on.w >= 2,
           `[P] ⓒ ${th}/${cls} 的边框没有变（色 ${m.base.c}→${m.on.c}，宽 ${m.base.w}→${m.on.w}）`);
        REPORT.push(`${th.padEnd(7)} ${cls.padEnd(10)} 对底板 ${ratioOf(m.on.c, m.panel).toFixed(2)}:1`);
      }
    }
    console.log('  · [P] 越限边框对卡片底色的对比度（★只报数不失败，配色由用户定★）：'
                + '\n      ' + REPORT.join('\n      '));
    await page.evaluate(() => document.documentElement.removeAttribute('data-theme'));
  }

  // [M3] ★刻度线：每一级都得有一条，且靠颜色而不是宽度区分★
  //      2026-08-11 之前这里只画两条（warn 细线 / alarm 粗线）。第 4 级"停运"
  //      进来以后满刻度从 danger 改成了 trip，**danger 这一级就再也没有线了** ——
  //      而 danger 正是中心侧筛高危依赖的那一档（bit24）。少一条线不报错，
  //      屏幕上只是"看起来阈值就这么两档"。这一组钉住"梯子上标定了几级、
  //      柱子上就有几条线"。
  //
  //      ★期望值从 /api/home 的阈值算，不写死★ 阈值现在由
  //      standards/custom_limit_policy.json 生成（改一处、构建时同步三处），
  //      写死 3 条线的话下次调阈值这条就假失败。
  //      ★这一组无竞态★：线的位置只取决于阈值，与读数怎么跳无关 —— 与 [M]
  //      不同，那边比的是电平与颜色，必须同一次快照。
  {
    await page.goto(BASE + '/');
    await page.waitForTimeout(1400);
    const h = await (await fetch(BASE + '/api/home')).json();

    const rows = await page.evaluate(() => [...document.querySelectorAll('.bars .row')]
      .map((r) => ({
        key: r.getAttribute('data-point'),
        lim: (r.querySelector('.lim').textContent || '').trim(),
        limW: r.querySelector('.lim').scrollWidth,
        limBox: Math.round(r.querySelector('.lim').getBoundingClientRect().width),
        ticks: [...r.querySelectorAll('.track .tick')].map((t) => {
          const s = getComputedStyle(t);
          return { cls: [...t.classList].find((c) => c !== 'tick') || '',
                   bg: s.backgroundColor, w: t.getBoundingClientRect().width,
                   shadow: s.boxShadow, left: t.getBoundingClientRect().left };
        }),
      })));
    ok(rows.length > 0, '[M3] 页面上一根柱子都没有，刻度线无从验证');

    const widths = new Set();
    let sawThree = false;
    for (const r of rows) {
      const b = h.bars[r.key];
      if (!b || !b.has_limit || b.op === '<=') continue;
      const full = b.trip ?? b.danger ?? b.alarm ?? b.warn;
      if (!full) continue;
      // 满刻度那一级本身是右边框，不画线；贴着 0 的也不画
      const want = ['warn', 'alarm', 'danger'].filter((k) => {
        if (b[k] == null) return false;
        const p = (b[k] / full) * 100;
        return p > 0.5 && p < 99.5;
      });
      /* ★右侧阈值列必须四格定位★（2026-08-11 用户定）
         跳过未标定的级 = 后面的数整体左移一格：h2 的 `>100/300/700` 与
         ch4 的 `>120/400/1000` 长得一样，而第三个数一个是 trip 一个是 danger。
         槽位是这一列**唯一**能表达"哪一级"的手段，所以 4 个槽一个都不能省。
         ★顺带量 scrollWidth★：`nowrap` + 定宽列，多一格就可能被裁掉半个数字，
         而 CSS 裁字不报错。 */
      const cell = (v) => (v == null ? '—' : String(v));
      const wantLim = (b.op || '')
        + [b.warn, b.alarm, b.danger, b.trip].map(cell).join('/');
      ok(r.lim === wantLim,
         `[M3] ★${r.key} 的阈值列是「${r.lim}」，应为「${wantLim}」★ —— `
         + '四格定位、未标定写 —，跳过会让读的人不知道自己在看哪一级');
      ok(r.limW <= r.limBox,
         `[M3] ★${r.key} 的阈值列被裁了★（内容 ${r.limW}px > 列宽 ${r.limBox}px）：`
         + `「${r.lim}」—— CSS 截断不报错，屏幕上就少半个数字`);

      ok(r.ticks.length === want.length,
         `[M3] ★${r.key} 标定了 ${want.length} 级(${want.join('/')})，`
         + `柱子上只有 ${r.ticks.length} 条刻度线★ —— 少的那一级在屏幕上不存在`);
      if (want.length === 3) sawThree = true;
      // 位置必须与阈值同序（左到右 warn < alarm < danger），错序=读数会读反
      for (let i = 1; i < r.ticks.length; i++)
        ok(r.ticks[i].left > r.ticks[i - 1].left,
           `[M3] ${r.key} 的刻度线顺序乱了：第 ${i} 条不在第 ${i - 1} 条右边`);
      for (const t of r.ticks) {
        ok(t.w > 0, `[M3] ★${r.key} 的 ${t.cls} 宽度是 0★ —— 元素在，线看不见`);
        // ★不许有描边★（2026-08-11 用户定）曾经给每条线加过一圈 --on-primary
        // 描边来解决"压在同色填充上看不见"，但描边+色芯在屏幕上读成**两条白竖线
        // 夹一点颜色** —— 一根刻度看着像两根，而刻度的全部意义就是"阈值在这个
        // 位置"，读成两根等于读错位置。现在改用同色相消（见 ⑤），一根线。
        ok(t.shadow === 'none',
           `[M3] ★${r.key} 的 ${t.cls} 加了描边（${t.shadow}）★ —— `
           + '描边+色芯会读成两条竖线，一根刻度看着像两根');
        widths.add(Math.round(t.w * 10) / 10);
      }
    }
    // ① ★宽度不承载信息★（2026-08-11 用户定）—— 三条线必须一样粗
    ok(widths.size <= 1,
       `[M3] ★刻度线出现了 ${widths.size} 种宽度（${[...widths].join('/')}）★ —— `
       + '区分应当只靠颜色，粗细只有两档可用，加到第三级就不够分了');
    /* ②③⑤ 都要拿"某个电平下这一行长什么样"，演示数据三台全是电平 0，
       所以克隆一行画满三条线的（c2h2/co/total_hc）逐级改类去量。
       ★克隆而不是伪造 DOM★ 同 [M2]：scoped 样式带 data-v 哈希，
       凭空 createElement 的元素套不上这套 CSS，量出来是"没样式"的假象。 */
    const probe = await page.evaluate(() => {
      const row = [...document.querySelectorAll('.bars .row')]
        .find((r) => r.querySelectorAll('.track .tick').length === 3);
      if (!row) return null;
      const host = row.parentElement, out = {};
      for (const cls of ['lv-ok', 'lv-warn', 'lv-alarm', 'lv-danger', 'lv-trip']) {
        const c = row.cloneNode(true);
        c.querySelector('.track').className = 'track ' + cls;
        c.querySelector('.fill').style.width = '100%';   // 盖住全部三条线
        host.appendChild(c);
        out[cls] = {
          fill: getComputedStyle(c.querySelector('.fill')).backgroundColor,
          ticks: Object.fromEntries([...c.querySelectorAll('.tick')].map((t) => [
            [...t.classList].find((x) => x !== 'tick'),
            getComputedStyle(t).backgroundColor])),
        };
        host.removeChild(c);
      }
      return out;
    });
    ok(probe, '[M3] 没有任何一行画出 3 条刻度线，②③⑤ 无从验证');
    if (probe) {
      // ② 三条线两两不同色，否则"靠颜色区分"是句空话（在 lv-ok 上量：没被翻色）
      const base = probe['lv-ok'].ticks;
      const cs = Object.entries(base);
      for (const [a, ca] of cs) for (const [b2, cb] of cs)
        if (a < b2) ok(ca !== cb,
          `[M3] ★${a} 与 ${b2} 同色（${ca}）★ —— 换成颜色区分之后它们就分不开了`);
      /* ③ ★刻度线的**色相**要与该级填充是同一件事，明暗允许不同★
         只验两两不同的话，明天把 tick-alarm 改成蓝色这一组照样全绿 ——
         而值班员看到的"红线"与"红柱子"从此指的不是同一件事。
         ★但不能验"色值全等"★：细线和色块对底色的要求不同，所以线是同色相的
         深/浅变体（2026-08-12 用户改成 `color-mix(... 50%, #fff)`；warn 另有
         `--orange-ink`）。验色相差 ≤25°，明暗随便。
         ★色相判据对灰无意义★ 饱和度太低时 hue 会乱跳，所以先要求线本身
         有足够彩度 —— 一条灰线也就不再是"该级的语义色"了。 */
      for (const [tk, lv] of [['tick-warn', 'lv-warn'], ['tick-alarm', 'lv-alarm'],
                              ['tick-danger', 'lv-danger']]) {
        const a = hueOf(base[tk]), b2 = hueOf(probe[lv].fill);
        ok(a.sat > 0.15,
           `[M3] ★${tk} 彩度只有 ${a.sat.toFixed(2)}（${base[tk]}）★ —— `
           + '快成灰线了，认不出是哪一级');
        const d = Math.min(Math.abs(a.h - b2.h), 360 - Math.abs(a.h - b2.h));
        ok(d <= 25,
           `[M3] ★${tk} 与 ${lv} 填充色相差 ${d.toFixed(0)}°★ `
           + `（线 ${base[tk]} / 填充 ${probe[lv].fill}）—— 深浅可以不同，`
           + '色相必须是同一个，否则"红线"和"红柱子"是两回事');
      }
      for (const lv of ['lv-ok', 'lv-warn', 'lv-alarm', 'lv-danger', 'lv-trip'])
        for (const [tk, c] of Object.entries(probe[lv].ticks)) {
          /* ★不许透明★ 未定义的 var()（写了 var(--white) 而 theme.css 里没这个
             令牌）会让 background 整条失效、回落到 transparent，线不是变色而是
             消失，且 CSS 不报错。2026-08-11 真发生过一次。
             ★别用"以 , 0) 结尾"判★ —— rgb(0, 0, 0) 也以 ", 0)" 结尾，
             纯黑会被误判成透明。只有 rgba 的第 4 个分量才是 alpha。 */
          ok(rgbOf(c)[3] !== 0,
             `[M3] ★${lv} 的 ${tk} 是透明的（${c}）★ —— 多半是 var() 引了一个`
             + ' theme.css 里不存在的令牌，background 整条失效回落到 transparent');
        }
    }

    /* ⑥ ★对比度：未盖住的量"线 : 轨道底色"，盖住的量"线 : 该级填充"★
       ★这一组是 2026-08-11 三次返工换来的，别退回去★
       第一版：只把**同级**那条线翻色，前提是"电平 L 的填充只与第 L 条线撞色"。
       ★错的★ —— 电平 L 的值 > 第 L 级阈值 ⇒ 填充右边缘在第 L 条线右侧 ⇒
       **1..L 全被盖住**。用户报的「danger 时的 tick 看不见」就是紫填充把红线
       一起盖了（红压紫 1.53:1）。所以这里必须逐 (电平 × 被盖线) 列全。
       第二版：翻色一律用 var(--on-primary)。★也错★ —— 它在浅主题是纯白，
       白压 --orange 只有 2.22:1，用户报「warn 时看不到」。墨色得按**填充的明暗**
       给：橙填充(亮)用黑、红/紫填充(暗)用白，dusk 的紫是浅紫要单独用黑。

       ★哪些线被盖住，取决于电平，不是全部★ 这一点当初把我自己的探针也坑了：
       拿 lv-warn 行的 tick-alarm 去比橙色填充，量出 2.21:1 的假失败 ——
       那条线根本不在填充上，它在填充右边的空轨道上。 */
    {
      const COVERED = {                     // 电平 → 被填充盖住的线
        'lv-ok': [], 'lv-warn': ['tick-warn'],
        'lv-alarm': ['tick-warn', 'tick-alarm'],
        'lv-danger': ['tick-warn', 'tick-alarm', 'tick-danger'],
        'lv-trip': ['tick-warn', 'tick-alarm', 'tick-danger'],
      };
      const bad = await page.evaluate(({ COVERED, RGB_OF_SRC }) => {
        const rgbOf = new Function('return ' + RGB_OF_SRC)();
        const lum = (c) => { const [r, g, b] = rgbOf(c).slice(0, 3)
          .map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
          return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
        const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m);
          return (x + 0.05) / (y + 0.05); };
        const row = [...document.querySelectorAll('.bars .row')]
          .find((r) => r.querySelectorAll('.track .tick').length === 3);
        const host = row.parentElement, out = [];
        const was = document.documentElement.getAttribute('data-theme');
        for (const th of ['day', 'bright', 'dusk', 'night']) {
          document.documentElement.setAttribute('data-theme', th);
          for (const [lv, covered] of Object.entries(COVERED)) {
            const c = row.cloneNode(true);
            c.querySelector('.track').className = 'track ' + lv;
            host.appendChild(c);
            const trackBg = getComputedStyle(c.querySelector('.track')).backgroundColor;
            const fillBg = getComputedStyle(c.querySelector('.fill')).backgroundColor;
            for (const t of c.querySelectorAll('.tick')) {
              const tk = [...t.classList].find((x) => x !== 'tick');
              const on = covered.includes(tk);
              const bg = on ? fillBg : trackBg;
              const tc = getComputedStyle(t).backgroundColor;
              const r = ratio(bg, tc);
              if (r < 3) out.push({ th, lv, tk, on, bg, tick: tc, r: +r.toFixed(2) });
            }
            host.removeChild(c);
          }
        }
        if (was) document.documentElement.setAttribute('data-theme', was);
        return out;
      }, { COVERED, RGB_OF_SRC: rgbOf.toString() });
      /* ★两组的处置不同★
         (a) 未被盖住的线 : 轨道底色 —— **失败**。这一组归 --orange-ink 那套管，
             现值 3.03–8.95，掉下来就是回归。
         (b) 被盖住的线 : 该级填充 —— 墨色现在是 var(--border)（2026-08-11 用户
             定，为的是让它读成"刻度/框架"而不是又一个报警色）。★实测 12 格里
             8 格低于 3:1，用户知情并接受，计划回头调 --border 的色值★，
             所以这里只**打印**成对照表，不失败。
             ⚠️ 别把 (b) 也改成 ok(false) —— 那会把一个已决事项变成红灯；
             也别因为它不失败就删掉，调 --border 时要照着这张表重量。 */
      /* ★这一组只打印、不失败 —— 是 2026-08-12 的一个明确决定，别改回 ok(false)★
         刻度线的配色现在由用户直接定（先是 var(--border)，后是
         `color-mix(…50%, #fff)` 的浅色版），对比度是**配色的后果**而不是回归。
         把它设成红灯 = 用户每调一次颜色就得先改测试，那测试就成了拦路的而不是
         提供信息的。所以这里输出一张逐格对照表，配色定稿时照着它收口。
         ★但表不能删★：删了就没人知道 night 下那几条线其实是看不见的。
         TODO 里挂着「刻度线对比度收口」这条。 */
      if (bad.length) {
        console.log(`  · [M3] 刻度线对比度有 ${bad.length} 格低于 3:1`
          + '（★配色由用户定，此处只报数不失败★，见 GasBars.vue 与 TODO）：');
        for (const x of bad)
          console.log(`      ${x.th.padEnd(7)} ${x.lv.padEnd(10)} ${x.tk.padEnd(12)}`
            + ` ${String(x.r).padStart(5)}:1  压在${x.on ? '填充' : '空轨道'}上`
            + `   线 ${x.tick} / 背景 ${x.bg}`);
      }
    }
  }

  // [G] ★主题切换器：图标 + 悬停弹出★（不是下拉框）
  //     以前这条只是 evaluate 改 data-theme —— 那测的是 CSS，不是那个控件。
  //     现在真的去 hover 图标、点选项，控件坏了才抓得到。
  await page.hover('[data-testid=theme-switch]');
  await page.waitForTimeout(500);
  ok(await page.locator('[data-testid=theme-menu]').count() > 0,
     '[G] 悬停主题图标后没有弹出选项');
  const opts = await page.locator('[data-theme-opt]').count();
  ok(opts === 4, `[G] 主题选项应有 4 个（day/bright/dusk/night），实际 ${opts}`);

  for (const t of ['bright', 'dusk', 'night', 'day']) {
    await page.hover('[data-testid=theme-switch]');
    await page.waitForTimeout(320);
    await page.click(`[data-theme-opt="${t}"]`);
    await page.waitForTimeout(320);
    const applied = await page.evaluate(() => document.documentElement.getAttribute('data-theme'));
    ok(applied === t, `[G] 点了主题 ${t} 但 data-theme 是 ${applied}`);
    // ★深色主题必须同时打开 html.dark★，否则 Element Plus 的输入框/下拉
    // 仍按浅色渲染 —— 夜航模式下出现亮白控件，正是它要避免的
    const dark = await page.evaluate(() => document.documentElement.classList.contains('dark'));
    ok(dark === (t === 'dusk' || t === 'night'),
       `[G] 主题 ${t} 的 html.dark 应为 ${t === 'dusk' || t === 'night'}，实际 ${dark}`);
  }

  // [J] ★趋势曲线：画出来了，而且换主题真的会重画★
  //     uPlot 是 canvas，颜色是**绘制那一刻求出的 JS 值**，不像 SVG 会跟着
  //     var(--...) 自动变。忘了挂重绘钩子的后果是静默的：图还在、数据也对，
  //     只是配色停在上一个主题 —— 夜航模式（纯黑+琥珀，保护暗适应视力）里
  //     留着白天的亮蓝曲线，正是这个模式最不能出的事，而且不会有任何报错。
  //     所以这里比对画布像素，不是比对 DOM 属性。
  for (const [path, label] of [['/gas', '油中气体'], ['/oil', '油温油位'],
                               ['/core', '铁芯夹件']]) {
    await page.goto(BASE + path);
    await page.waitForTimeout(2000);
    const cv = page.locator('.trend-chart canvas').first();
    ok(await cv.count() > 0, `[J] ${label}页没有渲染趋势曲线`);
    if (await cv.count() === 0) continue;
    const bb = await cv.boundingBox();
    ok(bb && bb.width > 100 && bb.height > 50,
       `[J] ${label}页曲线画布尺寸异常：${JSON.stringify(bb)}`);

    const shot = () => page.evaluate(() => {
      const c = document.querySelector('.trend-chart canvas');
      return c ? c.toDataURL().slice(0, 4000) : null;
    });
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'day');
    });
    await page.waitForTimeout(600);
    const dayPx = await shot();
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'night');
    });
    await page.waitForTimeout(700);
    const nightPx = await shot();
    ok(dayPx && nightPx && dayPx !== nightPx,
       `[J] ★${label}页切到夜航后画布像素没变★ —— 曲线仍是白天配色，`
       + '暗适应保护失效（TrendChart 的 data-theme 监听坏了）');
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-theme', 'day');
    });
  }

  await browser.close();

  if (fails.length) {
    console.error(`✗ render_check 失败 ${fails.length} 项:\n${fails.map((f) => '  ' + f).join('\n')}`);
    process.exit(1);
  }
  console.log(`✓ render_check 全部通过（方格 ${vals.length} 个 / 8 页无 JS 错误 / `
            + `${scoped.length} 次取数均带作用域 / 未接入子系统均为声明式 / 主题悬停弹出且四主题可切 / `
            + '铭牌跟随作用域 / 趋势曲线随主题重画）');
})().catch((e) => { console.error('✗ render_check 异常:', e); process.exit(1); });
