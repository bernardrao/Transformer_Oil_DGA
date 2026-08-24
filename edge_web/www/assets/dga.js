/* dga.js — 变压器油中溶解气体在线监测页
 *
 * 数据来源：复用采集器既有的 /api/all + /api/stream（SSE），零后端改动。
 *   allDeviceData = { device_id: [ {name, value, quality, unit, description}, ... ] }
 *
 * 职责边界（重要）：
 *   · 本页显示的是**装置侧实时值 + 阈值告警灯**（等同现场 HMI 面板）。
 *   · 阈值灯只是"越限提示"，**不是**系统的诊断结论。真正权威的
 *     正常/复检判定来自诊断流水线（recall_first_scheme，跑在 dga.db 上），
 *     绝不在前端重算——否则会绕过已锁定的召回安全逻辑。
 *   · 顶部"诊断结论"条留了位置：接上流水线只读状态接口后即可显示；
 *     未接通时显示"未接入"，绝不显示假的"正常"。
 */

/* collector 的 device_id -> 公司/站点/变压器/铭牌。
   ★ 须与 pipeline/bridge_map.json 保持一致（同一套三级设备身份：公司+站点+变压器）。
   company 用于区分不同项目/演示数据集，同名站点+变压器在不同 company 下互不干扰。 */
const DGA_DEVICES = {
  dga_tx1: { company: 'DEMO-A', station: 'ST-01', tx: 'T1', label: '前海110kV港湾站 #1主变',
             model: 'SFZ9-50000/110', cap: '50000kVA' },
  dga_tx2: { company: 'DEMO-A', station: 'ST-01', tx: 'T2', label: '前海110kV港湾站 #2主变',
             model: 'SFZ9-50000/110', cap: '50000kVA' },
  dga_tx3: { company: 'DEMO-A', station: 'ST-01', tx: 'T3', label: '前海110kV港湾站 #3主变',
             model: 'SFZ9-50000/110', cap: '50000kVA' }
};

/* 显示布局：左右两列，与现场装置面板一致。key=参与三比值诊断的5种气体。 */
const GAS_LEFT = [
  { n: 'co',          t: '一氧化碳', u: 'μL/L' },
  { n: 'co2',         t: '二氧化碳', u: 'μL/L' },
  { n: 'ch4',         t: '甲烷',     u: 'μL/L', key: 1 },
  { n: 'c2h6',        t: '乙烷',     u: 'μL/L', key: 1 },
  { n: 'c2h4',        t: '乙烯',     u: 'μL/L', key: 1 },
  { n: 'total_hc',    t: '总烃',     u: 'μL/L' },
  { n: 'gas_content', t: '含气量',   u: '%' },
  { n: 'oil_temp',    t: '油温',     u: '℃',   key: 1 }
];
const GAS_RIGHT = [
  { n: 'h2',            t: '氢气',     u: 'μL/L', key: 1 },
  { n: 'micro_water',   t: '微水',     u: 'mg/L' },
  { n: 'o2',            t: '氧气',     u: 'μL/L' },
  { n: 'n2',            t: '氮气',     u: 'μL/L' },
  { n: 'c2h2',          t: '乙炔',     u: 'μL/L', key: 1 },
  { n: 'core_current',  t: '铁芯电流', u: 'mA' },
  { n: 'clamp_current', t: '夹件电流', u: 'mA' },
  { n: 'oil_level',     t: '油位',     u: '%' }
];

/* 阈值告警（装置级越限提示）—— 电平 1橙(注意) 2红(告警) 3紫(报警) 4紫描边(停运)
 *
 * v 是**递进的阈值数组**，`v[i]` 对应电平 `i+1`，按 op 方向逐级更严重；
 * 不命中任何一级即 0 级(绿/正常)。
 *
 * ★数组里可以有 null = 该级未标定，从上往下填★（2026-08-07 用户定：
 * 数不够时 danger > alarm > warn）。所以 `v: [null, 85, 95]` 读作
 * "没有注意级，85 起告警、95 起报警"。★null 必须被 severityOf 跳过★ ——
 * `v >= null` 在 JS 里是 `v >= 0`，恒成立，会把每一项都染成"注意"。
 *
 * ★★阈值标定状态，别当成权威值★★（2026-08-11 更新）
 *   · **氢气 / 总烃 / 微水 / CO** 四级来自
 *     `standards/source/dga-handbook-v2.json` 的 110kV 档，经
 *     `standards/handbook.py` 逐级"永不放宽 + 单调性置空"合并而来。
 *     ★但手册是二手汇编，kind=handbook / verified=false★ —— 它自称依据
 *     DL/T 1498.2-2025，那份原文我们没见过。有出处 ≠ 已核对原文。
 *   · **乙炔** 上三级取手册的 1/2/5（★乙炔是手册全表唯一不随电压分档的点位★，
 *     三档同为 0.5/1.0/2/5）；warn=0.3 ★手册里没有这个数★，是本项目按实测压的。
 *     别把这四个数整体说成"按手册取的"。
 *   · **CH4 / C2H6 / C2H4 / CO2** 手册没管，仍是 IEEE C57.104-91 那张表
 *     （IEEE 自己在 2019 版已废除它）。CO2 是手册明写"无硬性浓度阈值"——
 *     那是沉默不是许可，删掉等于减覆盖，所以留着。
 *   · **含气量 / 铁芯 / 夹件 / 油位 / 油温** 手册没有对应项（油温要按冷却方式
 *     分档，而铭牌里没有 cooling_mode），整套仍是常用参考值，占位。
 *   · **现场必须按 DL/T 722、GB/T 7252 及本站运行经验重新标定**。
 *
 * ★这里的颜色只是"装置级越限提示"，不是系统的诊断结论★
 *   权威结论来自诊断流水线(顶部"诊断结论"条)。绝不在前端重算诊断——那会绕开
 *   已锁定的召回安全逻辑。两者可能不一致：气体都没越限但趋势判为复检，是正常的。
 */
// ★四级用词（2026-08-05 用户指定）★ alarm=告警、danger=报警。
//   正常 / 注意（可能出现故障，尽速建立趋势图）
//   告警（高程度分解，故障已存在）/ 报警（继续运转将当机与发生工安事故）
// ★这是屏幕上的字，不是配置键名★ stack.json 里仍是 warn/alarm/danger，
// 改键名要连带改配置文件、CSS 类名和测试选择器，与本次用词调整无关。
// ★2026-08-07 加第 5 个词★ 阈值梯子多了第 4 级（停运）。当天稍晚按手册 v2
// 换阈值时，乙炔/氢气/总烃/微水/CO 五条都填上了第 4 个数 —— 词要是没先补上，
// `SEV_NAME[4]` 就是 undefined，屏幕上写成 "undefined｜阈值 > …"。
// ★最高等级的报警显示成 undefined，是显示层的漏报★。
const SEV_NAME = ['正常', '注意', '告警', '报警', '停运'];

/* ★阈值数字不写在这里，从 alert_limits.gen.js 取★（2026-08-11）
   唯一编辑入口是 standards/custom_limit_policy.json 的 own_limits，
   改完重新构建，采集器默认 / stack.json / 本页三处一起同步。
   此前这三处各写各的，靠对账测试**事后**抓漂移——而漂移期间现网真的在
   按两套数判，表现是"采集器判了告警、屏幕上画成绿色"，是漏报且不报错。

   ★取不到就抛，绝不返回 undefined★ 少一个点位的后果是 ruleFor 返回
   { op: undefined, v: undefined }，severityOf 里 r.v.length 直接抛，
   整页白屏——那反而是好的。真正危险的是悄悄给个空梯子：那样这个量
   永远判"正常"，绿油油地挂在屏幕上。 */
function G(n) {
  const r = (typeof ALERT_LIMITS_GEN !== 'undefined') && ALERT_LIMITS_GEN[n];
  if (!r) throw new Error('alert_limits.gen.js 里没有点位 ' + n +
    '——它没被加载，或 custom_limit_policy.json 里删掉了这个点位');
  return { op: r.op, v: r.v };
}
const ALARM_RULES = [
  // ★2026-07-31 起关键气体一律取 IEEE Std C57.104-91 的四级限值表★
  // 与采集器 alert_codes.h / stack.json 的 alert_limits ★必须一致★ ——
  // 基础版和高级版对同一台变压器给出不同颜色，是这两版共存最容易出的错。
  // 方向一律 '>'：表里"正常"含边界值（正常 100 ⇒ ≤100 正常、101 起注意）。
  // ★氢气/总烃/微水/CO 2026-08-07 起按手册 v2 的 110kV 档（乙炔另见下）★
  // 手册 150/300/—/700，warn 保留既有更严的 100；danger 原 1800 高于 trip=700
  // 会让梯子倒挂，置空（700 先触发第 4 级，一行覆盖都没丢）。
  { t: '氢气告警',   n: 'h2',            ...G('h2') },
  // 手册 150/300/—/700；danger=500 保留既有值 —— 它低于 trip，梯子是单调的，
  // 置空反而会让 500~700 这一段从第 3 级掉回第 2 级 = 静默降级。
  { t: '总烃告警',   n: 'total_hc',      ...G('total_hc') },
  // 手册 **110kV** 档 30/35/40/50（微水比气体多切一层，别用 220 那行）；
  // L1=30 比既有 alarm=25 还松 → 置空；L2/L3 保留更严的 25/35；净增 trip=50。
  { t: '微水告警',   n: 'micro_water',   ...G('micro_water') },
  // ★乙炔 0.3/1/2/5★（2026-08-11 用户定）
  // 上三级 = 手册 v2（三个电压档同值 0.5/1.0/2/5；1 也是 DL/T 722 对 330kV+ 的注意值、
  // IEEE C57.104-2019 密封式的 90 分位；停运值 5 正好是 722 对 ≤220kV 的注意值 ——
  // 手册把国标那一个数当顶格、下面自己细分三级，方向是收紧）。
  // ★warn=0.3 手册里没有这个数★，是本项目按"漏报优先"自己压的：
  // 实测 2321 条标注样本，warn 1→0.3 让放电漏报 136→116 条，正常误报 3.5%→5.1%。
  // 再压到 0 只多抓 18 条而误报涨到 7.8% —— 漏的那些里 98 条乙炔恰好等于 0.0，
  // 任何阈值都抓不到，得靠氢气与三比值。
  // 兜底一直都在：c2h2 > 0 由采集器的「乙炔检出」位单独报，与本阈值无关。
  { t: '乙炔告警',   n: 'c2h2',          ...G('c2h2') },
  { t: '铁芯告警',   n: 'core_current',  ...G('core_current') },
  { t: '夹件告警',   n: 'clamp_current', ...G('clamp_current') },
  { t: '含气量告警', n: 'gas_content',   ...G('gas_content') },
  { t: '油温告警',   n: 'oil_temp',      ...G('oil_temp') },
  { t: '油位告警',   n: 'oil_level',     ...G('oil_level') }
];

/* 只在实时数据栏用于边框着色的阈值（告警栏没有单列这些量）。
   同样是"一级有依据、二三级按 2/4 倍机械外推"的占位规则。
   ★氧气/氮气**故意不设阈值**★ 它们在常规实践里没有告警限值（是判断密封/呼吸
   状况的参考量），硬编一个阈值等于凭空造一条告警规则。无阈值的量显示为
   "已测量·未设阈值"的中性边框，与"无数据"区分开。 */
const GAS_LEVELS = {
  ch4:  G('ch4'),
  c2h6: G('c2h6'),
  c2h4: G('c2h4'),
  co:   G('co'),
  // ★CO2 手册明写「无硬性浓度阈值」—— 是**沉默**不是**许可**★
  // 照字面删掉是往漏报方向减覆盖，所以 own_limits 里仍保留 IEEE 那三个数。
  co2:  G('co2')
};

/* ★优先用**本台**的生效阈值★（2026-08-14，按台分档 c 阶段）
   采集器把每台的 e.alerts（全局 ∘ 本台覆盖）随快照一起送过来，见
   state_snapshot.cpp。此前这里只认编进 JS 的 ALERT_LIMITS_GEN —— 那是
   **全网一份**：一台按 220kV 分档收紧过的机器，采集器判了告警而屏幕是绿的，
   漏报，且四份对账也看不见（那四份对的都是全局那一份）。

   ★合并逻辑不在这里★ 后端送来的已经是成品，前端只挑本台那一份用；
   前端再合并一次就是第二套合并规则，两套一漂移就没人说得清屏幕在按什么判。 */
function liveRule(name) {
  if (!window.Alpine) return null;
  const dev = Alpine.store('dga').curDev;
  const all = Alpine.store('rt').limits || {};
  const r = dev && all[dev] && all[dev][name];
  if (!r) return null;
  return { n: name, op: r.op, v: [r.warn, r.alarm, r.danger, r.trip] };
}

function ruleFor(name) {
  const live = liveRule(name);
  if (live) return live;
  // 退回编译期那份（全网一档）。★这是降级，不是等价★ —— 对高电压等级的机器
  // 方向是放宽，所以 store('dga').limitsLive 会翻成 false，页面必须说出来。
  const r = ALARM_RULES.find(x => x.n === name);
  if (r) return r;
  return GAS_LEVELS[name] ? { n: name, ...GAS_LEVELS[name] } : null;
}

/* 返回 0..3 = 正常/注意/告警/严重；两种"判不了"分开表达：
     -1  无数据 / 质量非 GOOD  -> 灰虚线（这个量没测到，什么都不能说）
     -2  测到了但没设阈值      -> 中性实线（数值可信，只是没有告警规则）
   ★-1、-2 都绝不能当成 0（正常）★ 没测到的量顶着绿框看起来就是"正常"，
   那是显示层的漏报。两者也不能混为一谈——一个是缺数据，一个是缺规则。 */
function severityOf(name, p) {
  if (!p || p.value == null) return -1;
  if (p.quality && p.quality !== 'GOOD') return -1;
  const v = parseFloat(p.value);
  if (isNaN(v)) return -1;
  const r = ruleFor(name);
  if (!r) return -2;                       // 有数但无阈值 -> 不表态，也不给绿
  let lv = 0;
  for (let i = 0; i < r.v.length; i++) {
    // ★null = 该级未标定，必须跳过★ 梯子从上往下填、null 留给低档
    // （2026-08-07：数不够时 danger > alarm > warn），所以 v[0] 可能是 null。
    // 不跳的话 `v >= null` 会被 JS 强制成 `v >= 0` —— **恒成立**，
    // 于是所有值都命中第一级，屏幕上每一项都是"注意"。★静默且全局★。
    if (r.v[i] === null || r.v[i] === undefined) continue;
    const hit = r.op === '>=' ? v >= r.v[i]
              : r.op === '>'  ? v >  r.v[i]
                              : v <= r.v[i];
    if (hit) lv = i + 1;
  }
  return lv;
}

/* ── DGA 页状态 = Alpine store('dga') ─────────────────────────────────────────
 * 迁到 Alpine：显示由绑定驱动，SSE 更新 $store.rt.devices 后本 store 的派生
 * getter 自动重算（跨 store 响应式），不再手动 renderDGA。
 * ★召回安全逻辑一行未改★ severityOf/ruleFor/fmtVal 原样保留，仅把它们的
 * 输出（class/值/提示/结论）接到绑定上。旧的 _dgaDev/_dgaFrozen 模块变量删除，
 * 单一真源 = store.dev / store.frozen，避免半迁移导致定格/结论各持一份而错位。
 *
 * 画面定格仍是**纯前端**：写 store.frozen[dev] 快照，采集/入库/诊断照常跑，
 * 复检单照常开——只让这一台的数字停在按下那一刻，不下发任何控制、不停计算。 */
// ★用 defineStore（app.js 提供）而非 alpine:init★ dga.js 现在是懒加载（首次进
// 「油中气体」页才装），那时 Alpine 早已 start、alpine:init 已派发过，用它注册不了。
defineStore('dga', {
    dev: '',            // 选中设备 id（取代旧 _dgaDev）
    frozen: {},         // devId -> { pm, ts } 画面定格快照（取代旧 _dgaFrozen）
    verdict: { mod: 'none', text: '诊断结论：未接入（需接诊断流水线只读接口）' },

    // 气体/告警规格表暴露成 getter，供模板 x-for（不依赖裸 const 在 Alpine 表达式里解析）
    get left()  { return GAS_LEFT; },
    get right() { return GAS_RIGHT; },
    get rules() { return ALARM_RULES; },

    // 在册 DGA 设备（有实时数据的）—— 读 rt.devices，SSE 一变这里跟着变
    get ids() {
      const dd = (Alpine.store('rt').devices) || {};
      return Object.keys(DGA_DEVICES).filter(id => dd[id]);
    },
    // 有效选中设备：dev 无效时自动纠偏到第一台
    get curDev() {
      const ids = this.ids;
      if (!ids.length) return '';
      return (this.dev && ids.includes(this.dev)) ? this.dev : ids[0];
    },
    get info()     { return DGA_DEVICES[this.curDev] || {}; },
    // 本台阈值是不是"活的"（来自采集器快照）。false = 正在用编译期的全网梯子，
    // ★对高电压等级的机器方向是放宽★，页面必须明说，不能默默退。
    get limitsLive() {
      const all = Alpine.store('rt').limits || {};
      return !!(this.curDev && all[this.curDev]);
    },
    get isFrozen() { return !!this.frozen[this.curDev]; },
    // 当前点位图：定格取快照，否则取实时
    get pm() {
      const f = this.frozen[this.curDev];
      if (f) return f.pm;
      const dd = (Alpine.store('rt').devices) || {};
      return dgaPointMap(dd[this.curDev]);
    },
    // 采样时刻；定格时带「已定格」，避免旧时间被误当成采集挂了
    get clock() {
      const f = this.frozen[this.curDev];
      const dd = (Alpine.store('rt').devices) || {};
      const anyTs = f ? f.ts : (dd[this.curDev] || []).map(p => p.timestamp).find(Boolean);
      return (anyTs ? String(anyTs).replace('T', ' ').replace(/\.\d+Z?$/, '') : '------- --:--:--')
           + (f ? '　【已定格】' : '');
    },
    get nameplate() {
      const i = this.info;
      return `${i.company || '—'}/${i.station || '—'}/${i.tx || '—'}` +
             `　型号 ${i.model || '—'}　容量 ${i.cap || '—'}`;
    },
    get state() {
      if (this.isFrozen) return '页面已停止刷新';
      const good = Object.values(this.pm).some(p => p.quality === 'GOOD');
      return good ? '现场运行' : '无有效数据';
    },
});

function dgaLabel(id) { const d = DGA_DEVICES[id]; return (d && d.label) || id; }

/* 画面定格 / 恢复：只动 store.frozen（纯前端），重赋对象以触发响应式。 */
function dgaFreeze() {
  const dga = window.Alpine && Alpine.store('dga'); if (!dga) return;
  const dev = dga.curDev; if (!dev) return;
  const dd = (Alpine.store('rt').devices) || {};
  const pts = dd[dev] || [];
  dga.frozen = { ...dga.frozen,
    [dev]: { pm: dgaPointMap(pts), ts: pts.map(p => p.timestamp).find(Boolean) || null } };
}

function dgaResume() {
  const dga = window.Alpine && Alpine.store('dga'); if (!dga) return;
  const f = { ...dga.frozen }; delete f[dga.curDev]; dga.frozen = f;
}

/* 把点数组转成 { name: {value, quality, unit} } */
function dgaPointMap(pts) {
  const m = {};
  (pts || []).forEach(p => { m[String(p.name).toLowerCase()] = p; });
  return m;
}

// ★本 fmtVal 是 DGA 专用（按量级 toFixed）★ 与 monitor 网格的 window.fmtPt 不同名、
// 不同实现；dga.js 后加载，这个 function 声明会成为全局 fmtVal，网格已改用 fmtPt。
function fmtVal(p) {
  if (!p || p.value == null) return '—';
  const v = parseFloat(p.value);
  if (isNaN(v)) return '—';
  return Math.abs(v) >= 1000 ? v.toFixed(0)
       : Math.abs(v) >= 100  ? v.toFixed(1)
                             : v.toFixed(2);
}

/* ── 气体行 / 告警灯：把原 gasRowHtml 与 ALARM_RULES.map 的逻辑拆成纯函数 ────────
 * 供 dga.html 的 x-for 模板按 class / 值 / 提示 / 标签分别绑定。逻辑逐条照搬，
 * ★-1(无数据/质量非GOOD)→sevna、-2(有数无阈值)→sevnt，绝不当 0(绿)；告警 lv<0→na★ */
function dgaRowCls(spec, pm) {
  const p = pm[spec.n];
  const bad = p && p.quality && p.quality !== 'GOOD';
  const lv = severityOf(spec.n, p);
  // 质量非 GOOD 时 .bad 盖掉 sev 样式——"数据不可信"比"越没越限"更要紧。
  return (spec.key ? 'key ' : '') + (bad ? 'bad ' : '')
       + (lv >= 0 ? `sev${lv}` : lv === -2 ? 'sevnt' : 'sevna');
}
function dgaRowVal(spec, pm) { const p = pm[spec.n]; return p ? fmtVal(p) : '—'; }
function dgaRowTip(spec, pm) {
  const p = pm[spec.n];
  const bad = p && p.quality && p.quality !== 'GOOD';
  const lv = severityOf(spec.n, p);
  const r = ruleFor(spec.n);
  if (bad)       return `质量:${p.quality}（数据不可信）`;
  if (lv > 0)    return `${SEV_NAME[lv]}｜阈值 ${r.op} ${r.v[lv - 1]}｜当前 ${fmtVal(p)}`;
  if (lv === 0)  return `正常｜一级阈值 ${r.op} ${r.v[0]}`;
  if (lv === -2) return `已测量，未设定告警阈值，不作判定`;
  return `无数据`;
}

function dgaAlmCls(r, pm) { const lv = severityOf(r.n, pm[r.n]); return lv < 0 ? 'na' : 'lv' + lv; }
function dgaAlmTip(r, pm) {
  const p = pm[r.n], lv = severityOf(r.n, p);
  if (lv < 0) return '无数据或质量不合格，不作判定';
  return lv > 0 ? `${SEV_NAME[lv]}｜阈值 ${r.op} ${r.v[lv - 1]}｜当前 ${parseFloat(p.value)}`
                : `正常｜一级阈值 ${r.op} ${r.v[0]}｜当前 ${parseFloat(p.value)}`;
}
function dgaAlmTag(r, pm) { const lv = severityOf(r.n, pm[r.n]); return lv > 0 ? SEV_NAME[lv] : ''; }

/* 诊断结论条：接上流水线只读接口后填充；未接通时明确显示"未接入"，
   绝不因为拿不到结论就显示"正常"（那等于制造漏报）。
   ★逻辑逐条照搬原版，仅把输出写进 store.verdict（modifier-only class，避免与
     静态 class="verdict" 叠成 none+normal）。★ */
// 诊断路由码 → 中文（术语取自诊断模型 recall_first_triage.py 的注释：
//   放电嫌疑→局放确认；过热/未分类→油温分支确认）。未知码原样透出，绝不隐藏。
const ROUTE_ZH = {
  AUTO_NORMAL:     '自动判正常',
  PD_CONFIRM:      '局放确认',
  OILTEMP_CONFIRM: '油温分支确认',
  RATIO_FAULT:     '比值故障',
  HUMAN_CONFLICT:  '人工研判冲突',
};
function routeZh(code) { return code ? (ROUTE_ZH[code] || code) : ''; }

async function refreshVerdict() {
  const dga = window.Alpine && Alpine.store('dga'); if (!dga) return;
  const info = DGA_DEVICES[dga.curDev];
  if (!info) return;   // 无有效设备：保持"未接入"，不动
  try {
    const r = await fetch(`/api/diagnosis?company=${encodeURIComponent(info.company)}` +
                          `&station=${encodeURIComponent(info.station)}` +
                          `&transformer=${encodeURIComponent(info.tx)}`,
                          { cache: 'no-store' });
    if (!r.ok) throw new Error(r.status);
    const d = await r.json();
    if (d.decision === 'NORMAL')
      dga.verdict = { mod: 'normal', text: `诊断结论：正常（${d.run_ts || ''}）` };
    else if (d.decision === 'REVIEW')
      dga.verdict = { mod: 'review', text: `诊断结论：复检 · ${routeZh(d.route)}${d.suspected_type ? ' · ' + d.suspected_type : ''}` };
    else
      dga.verdict = { mod: 'none', text: '诊断结论：暂无' };
  } catch (_) {
    dga.verdict = { mod: 'none', text: '诊断结论：未接入（需接诊断流水线只读接口）' };
  }
}

// ── 诊断结论 = 独立后台数据线 ─────────────────────────────────────────────────
// ★不在导航/渲染路径 fetch★ dga.js 一加载就起轮询，持续把当前设备的结论刷进
// store('dga').verdict；导航到本页时只读 store（绑定异步显示），render 不 fetch。
// 与 app.js 的 SSE 一样是"数据线"，跟前端切页两条线互不阻塞。
let _verdictTimer = null;
function startVerdictPoll() {
  if (_verdictTimer) return;
  refreshVerdict();                              // 立即来一发（异步，不阻塞）
  _verdictTimer = setInterval(refreshVerdict, 5000);
}
startVerdictPoll();

// ensurePage 注入 dga.html 后的一次性钩子：只锁定下拉到有效设备（纯前端，不读数据）
window.pageInits.dga = function () {
  const dga = window.Alpine && Alpine.store('dga');
  if (dga) dga.dev = dga.curDev;
};
