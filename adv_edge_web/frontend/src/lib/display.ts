/* display.ts — ★召回安全的显示规则，全站共用★
 *
 * 这些不是"格式化工具函数"，是**规格**。改动前先读 ALGORITHM.md 与 ALERT_CODES.md，
 * 并确认 center_web/test/render_check.js 仍然通过 —— 那几条断言守的就是这里。
 * 为了能被 render_check 直接调用，main.ts 会把它们挂到 window.__test__ 上。
 */

/** 数值显示：★缺失显 —，绝不补 0★。0 是一个有意义的测量值，
 *  把"没测到"显示成 0 会让越限判断凭空多出一个正常读数。 */
export function num(v: number | null | undefined, digits = 2): string {
  return v === null || v === undefined ? '—' : Number(v).toFixed(digits);
}

/* ── 报警电平 ────────────────────────────────────────────────────────────────
   ★alarm 位是 warn 位的子集★（见根 ALERT_CODES.md）。
   判定顺序必须 alarm 优先，不能把两者相加或并列。 */
type Masks = { event_warn: number; event_alarm: number };

/** bit24 / bit25 = 跨类别的"到了第 3 / 第 4 级"旗子（见根 ALERT_CODES.md）。
 *  双掩码只能表达两级，更高的档靠这两位承载。
 *  ★它们同时在 warn 和 alarm 两条掩码里★，所以 alarm ⊆ warn 的不变量不受影响。
 *  ★锚的是"第几级"这个序数，不是某个中文名★ —— 级别的叫法随标准而异
 *  （IEEE 叫"危险"，手册 v2 叫"告警值/停运值"），位的含义按只增不改铁律不动。 */
const BIT_KEYGAS_DANGER = 1 << 24;
const BIT_KEYGAS_TRIP   = 1 << 25;

export function tagText(t: Masks): '停运' | '报警' | '告警' | '注意' | '正常' {
  // ★必须从最高一级往下判★ —— 顺序反了的话高等级永远显示成低等级，
  // 而各级的处置动作不同（停运=立即申请停运，报警=继续运转将当机，
  // 告警=故障已存在）。★这是显示层的漏报★：系统判对了，屏幕说轻了。
  if (t.event_alarm & BIT_KEYGAS_TRIP)   return '停运';
  if (t.event_alarm & BIT_KEYGAS_DANGER) return '报警';
  return t.event_alarm ? '告警' : t.event_warn ? '注意' : '正常';
}
/** Element Plus el-tag 的 type。
 *  ★危险与告警同为 danger★：el-tag 只有四种 type，没有第五档。
 *  两者靠**文字**区分，不靠颜色 —— 所以调用处不要只显示颜色不显示文字。 */
export function tagType(t: Masks): 'danger' | 'warning' | 'success' {
  return t.event_alarm ? 'danger' : t.event_warn ? 'warning' : 'success';
}

/* ── 诊断结论 ────────────────────────────────────────────────────────────────
   ★没有结论时显示"暂无结论"，绝不显示"正常"★
   与边缘 /api/diagnosis 同一条铁律：没判过 ≠ 判过且正常。
   把前者显示成后者，就是把一台从没被诊断的变压器标成健康 = 漏报。 */
export function verdictText(d: string | null | undefined): string {
  if (d === 'REVIEW') return '需复检';
  if (d === 'NORMAL') return '正常';
  return d || '暂无结论';
}
export function verdictType(d: string | null | undefined): 'danger' | 'success' | 'info' {
  if (d === 'REVIEW') return 'danger';
  if (d === 'NORMAL') return 'success';
  return 'info';
}

/* ── SOE 事件：中心侧靠相邻行掩码 diff 还原 SET/CLEAR ───────────────────────── */
type Event = Masks & { prev_warn: number; prev_alarm: number };

export function eventText(e: Event): string {
  if (e.event_alarm && !e.prev_alarm) return '告警置位';
  if (!e.event_alarm && e.prev_alarm) return '告警回落';
  if (e.event_warn > e.prev_warn) return '注意置位';
  if (e.event_warn < e.prev_warn) return '注意回落';
  return '变化';
}
export function eventType(e: Event): 'danger' | 'success' | 'warning' {
  if (e.event_alarm && !e.prev_alarm) return 'danger';
  if (!e.event_alarm && e.prev_alarm) return 'success';
  if (e.event_warn > e.prev_warn) return 'warning';
  return 'success';
}

/** 位掩码 → 可读位号。码表见根 ALERT_CODES.md（★只增不改、永不复用旧位★）。
 *  未知位显示 bitN 而不是忽略 —— 中心比边缘旧时，宁可显示不认识的位，
 *  也不能让一个真实报警在界面上消失。 */
const BIT_NAMES: Record<number, string> = {
  0: '乙炔检出', 1: '特征气体越限', 2: '质量掉', 3: '总烃', 4: '含气量',
  // ★这四位以前漏在这里★（中心侧那份一直有，边缘这份没跟上）。有 `?? bitN`
  // 兜底所以没变成空白，但屏幕上写着"bit24"没人知道那是最高等级的报警。
  5: 'CO/CO2越限', 6: '纤维素降解', 7: 'TDCG越限',
  8: '油温', 9: '油位', 10: '微水', 16: '铁芯', 17: '夹件',
  // ★bit24/bit25 不属于任何一个量★，是"有量到达第 3 / 第 4 级"的跨类别旗子
  24: '★报警级★', 25: '★停运级★',
};
export function bits(mask: number | null | undefined): string {
  const m = Number(mask) || 0;
  if (!m) return '—';
  const out: string[] = [];
  for (let i = 0; i < 32; i++) if (m & (1 << i)) out.push(BIT_NAMES[i] ?? `bit${i}`);
  return out.join('/');
}

/* ── 测点方格的越限边框 ──────────────────────────────────────────────────────
 * 电平 → 边框类。★放在这里而不是组件里，是为了能被单独断言★
 * 现网长期所有测点都是 0 级，渲染测试**没有素材**去验"越限时会不会上色" ——
 * 而那正是这条功能唯一的价值。实测过：把组件里的映射改成恒返回空字符串，
 * 渲染测试全绿（0 级本来就不上色，看不出区别）。
 * 挂到 window.__test__ 之后就能逐级钉死，与 verdictText/tagText 同一手法。
 *
 * 规则（用户 2026-08-14 定）：
 *   ≥1  上色（橙/红/紫/紫加粗）—— ★与 GasBars 同一套四级色★
 *    0  ★不改色★，保持默认边框；满屏绿框会把真正该看的那一格淹掉
 *   <0  不可判：虚线但不上色 —— 它不是报警，但也绝不能与"判过且合格"同形
 *  缺失  本页没有电平信息 → 一律不上色（★不是按"正常"上色★）
 * ★认不出的正数电平按已知最高一级画★（同 GasBars::levelClass 的兜底方向）：
 * 梯子哪天再加一级，宁可画得过重，也不能把最严重那档渲染成"没数据"。
 */
const GRID_LEVEL_CLASS: Record<number, string> = {
  4: 'lv-trip', 3: 'lv-danger', 2: 'lv-alarm', 1: 'lv-warn',
};
const GRID_MAX_LEVEL = 4;

export function gridLevelClass(lv: number | null | undefined): string {
  if (lv === null || lv === undefined) return '';
  if (lv < 0) return 'lv-none';
  if (lv === 0) return '';
  return GRID_LEVEL_CLASS[lv] ?? GRID_LEVEL_CLASS[GRID_MAX_LEVEL];
}
