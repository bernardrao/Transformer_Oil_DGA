<script setup lang="ts">
/* GasBars.vue — 特征气体柱状条，越限变色
 *
 * ★颜色不是这里算的★ 电平由后端 `/api/home` 的 `bars[].level` 给，
 * 后端用的是采集器同一份 `alert_limits`，并且与采集器写的报警掩码对过账
 * （见 adv_edge_web/common/alerts.py 顶部）。前端再比一次阈值就成了
 * **第三份报警口径**，迟早和另外两份不一致 —— 而屏幕上是绿的、系统里是告警，
 * 就是漏报。所以本组件只负责画。
 *
 * ★各状态必须长得不一样★（配色 2026-08-06 定）
 *   level 4  停运   ★紫 + 斜纹 + 3px 描边 + 「停运」字样★（2026-08-07 加）
 *   level 3  报警   ★紫★ + 2px 描边  「过度分解，继续运转将当机与发生工安事故」
 *   level 2  告警   红                「高程度分解，故障已存在」
 *   level 1  注意   ★橙★             「可能出现故障，尽速建立趋势图」
 *   level 0  正常   绿  ← 含义是"判过且合格"
 *   level -1 不表态 灰斜纹 + 说明（缺失 / 质量坏 / 该点压根没有阈值）
 * ★-1 绝不能画成绿色★：没有阈值的量不是"正常"，是"没人判过"。
 *
 * ★level 4 的色相是暂借的，等用户定★ OpenBridge 报警语义色只有四档，紫已经是
 * theme.css 里唯一手调的第五色。第 4 级现在与第 3 级共用紫，靠斜纹 + 更粗的
 * 描边 + 文字标签区分 —— 其中**文字标签是不依赖颜色的那一半**，壁挂屏一米开外
 * 光靠纹理确实分不开（第 3 级当初就是这么被否掉一次 2px 内描边方案的）。
 * 现网所有点位的 `trip` 都未标定，画不出这一档，所以先这样，别当定稿。
 * ★告警与报警必须一眼分得开★：两级的处置动作不同。紫是 theme.css 里
 * 唯一手调的颜色（OpenBridge 报警语义色只有四档，没有第五档），
 * 换主题时它不会自动跟着变，改主题令牌时要手工复核 —— 那边有详细说明。
 *
 * ★横轴是"占最高一级阈值的百分比"★ 各气体量纲差几个数量级（乙炔 80 vs 二氧化碳 10000），
 * 画在同一个绝对刻度上，乙炔永远是一条看不见的线 —— 而乙炔恰恰是最要紧的那个。
 * 满刻度 = 该点位梯子上**已标定的最高一级**（trip → danger → alarm → warn 逐级退），
 * 其余每一级各画一条竖线。若一律以异常阈作 100%，所有更高级别的值都顶到头，
 * 与"异常"长得一模一样。
 *
 * ★刻度线之间用颜色分，不用宽度分（2026-08-11 用户定）★ 三条线宽度完全相同，
 * 颜色就是该级的报警语义色（橙/红/紫），与柱子填充同一套。原来是"细线=注意、
 * 粗线=异常"—— 粗细本来就只有两档可用，加进第三条（danger）就没有第三种粗细了，
 * 而且 1px 与 2px 在壁挂屏一米开外根本分不出来。★这里用颜色不构成"只靠颜色传递
 * 信息"★：三条线从左到右天然有序（warn < alarm < danger），位置本身就是第二通道。
 * ★被填充盖住的线要翻成中性墨，而且是**所有**被盖住的线★ —— 理由和四套主题的
 * 实测对比度写在下面「刻度线」那一段，是这里最容易想错的一点。
 * 右侧 .lim 那一列同日改成**四格定位、未标定写 `—`**（见 limText），
 * 在此之前它把空级跳过，h2 的 `>100/300/700` 与 ch4 的 `>120/400/1000`
 * 长得一模一样，而第三个数一个是 trip 一个是 danger —— 那时它当不了旁证。
 */
import { computed } from 'vue';

export type Bar = {
  value: number | null; level: number; quality: boolean;
  has_limit: boolean; warn: number | null; alarm: number | null;
  danger: number | null; trip: number | null; op: string | null;
};

const props = defineProps<{
  items: { key: string; label: string; unit: string }[];
  bars: Record<string, Bar> | null | undefined;
  digits?: number;
}>();

/* 电平 → 样式类。0 正常=绿  1 注意=橙  2 告警=红  3 报警=紫  4 停运=紫+斜纹
   相邻两级必须一眼分得开 —— 各级的处置动作不同。样式见本文件底部 .lv-* 那一段。 */
const LEVEL_CLASS: Record<number, string> = {
  4: 'lv-trip', 3: 'lv-danger', 2: 'lv-alarm', 1: 'lv-warn', 0: 'lv-ok',
  [-1]: 'lv-none',
};
/** 本组件认识的最高电平（= LEVEL_CLASS 里最大的键）。 */
const MAX_LEVEL = Math.max(...Object.keys(LEVEL_CLASS).map(Number));

/** 电平 → 类名。★没查到时的兜底方向决定这是不是一条漏报通道★
 *
 *  原来写的是 `LEVEL_CLASS[lvl] ?? 'lv-none'`。当时只有 -1..3，兜底永远碰不到。
 *  一旦阈值梯子多出一级（2026-08-07 加了第 4 级"停运"），旧代码会把**最严重的
 *  那一档**渲染成 `lv-none` —— 灰色斜纹、写着"无数据"。屏幕上"最危险"和
 *  "这台没接"长得一模一样，而且不报错。★这正是本项目栽过的 warn_only/warn
 *  那种静默显示成 — 的同一族故障★。
 *
 *  所以兜底按方向分：认不出的**正数**电平一律按已知的最高一级画（宁可画得过重），
 *  只有负数/缺失才落到"不表态"。 */
function levelClass(lvl: number | null | undefined): string {
  if (lvl === null || lvl === undefined) return 'lv-none';
  if (LEVEL_CLASS[lvl]) return LEVEL_CLASS[lvl];
  return lvl > MAX_LEVEL ? LEVEL_CLASS[MAX_LEVEL] : 'lv-none';
}

/** 一条刻度线：位置 + 它标的是哪一级（决定颜色）。 */
type Tick = { pct: number; cls: string; title: string };

/* ★逐级生成刻度线，不要给每一级各写一个变量★ 原来只有 warnPct/alarmPct 两个，
   第 4 级"停运"进来以后满刻度改成了 trip，**danger 这一级就再也没有线了** ——
   而 danger 恰恰是中心侧筛高危的那一档（bit24）。梯子加一级就得记得再加一个
   变量 + 一个 <div> + 一条 CSS，漏掉不报错、只是屏幕上少一条线。
   写成表就不会漏：谁有值谁就有线。 */
const TICKS: { k: 'warn' | 'alarm' | 'danger'; cls: string; title: string }[] = [
  { k: 'warn',   cls: 'tick-warn',   title: '注意阈' },
  { k: 'alarm',  cls: 'tick-alarm',  title: '告警阈' },
  { k: 'danger', cls: 'tick-danger', title: '报警阈' },
];

/** 右侧那一列：★四格定位，未标定的写 `—`★（2026-08-11 用户定）
 *
 *  原来是"有值才拼上去"，于是 h2 的 `>100/300/700` 与 ch4 的 `>120/400/1000`
 *  长得一模一样 —— 而第三个数一个是 `trip`、一个是 `danger`，差着两级。
 *  ★空位必须占位★：跳过 = 后面的数全部左移一格，读的人无从知道自己在看哪一级。
 *  这与柱子上"未标定的级不画线"不矛盾：线是画在轴上的，位置本身就是级；
 *  这一列是纯文本，只有槽位能表达级。
 *
 *  ★这一列不是刻度线的图例★ 它给的是原始数字。要知道哪条线是哪一级，
 *  看线的颜色（与柱子填充同色）或悬停 title。
 *
 *  ★列宽只剩 13px 余量★ 定宽 132px、`nowrap`，现网最长的是
 *  `>2500/4000/10000/—` 和 `>350/570/1200/1600`，都是 119px。再多一位数就会被
 *  CSS 悄悄裁掉半个数字（截断不报错）。render_check [M3] 量 scrollWidth 守着。 */
function limText(b: Bar | null): string {
  if (!b || !b.has_limit) return '—';
  const cell = (v: number | null) => (v == null ? '—' : String(v));
  return (b.op ?? '') + [b.warn, b.alarm, b.danger, b.trip].map(cell).join('/');
}

type Row = {
  key: string; label: string; unit: string; bar: Bar | null;
  pct: number; over: boolean; ticks: Tick[];
  cls: string; note: string; lim: string;
};

const rows = computed<Row[]>(() => props.items.map((it) => {
  const b = props.bars?.[it.key] ?? null;
  const cls = levelClass(b?.level ?? -1);
  let pct = 0, over = false, note = '';
  let ticks: Tick[] = [];

  if (!b) note = '无数据';
  else if (!b.has_limit) note = '未设阈值';
  else if (b.value === null) note = '未采到';
  else if (!b.quality) note = '质量非 GOOD，不判';
  else if (b.op === '<=') {
    // ★方向相反的量不套这个比例尺★ 油位这类"越低越坏"的量，
    // value/alarm 画出来的柱子含义正好反过来。宁可不画，也不画错。
    note = '低限量，不适用本比例尺';
  } else {
    /* ★满刻度取梯子上**最高的那一级**，逐级往下退★
       若一律以 alarm 为 100%，所有更高级别的值都会顶到头并打上溢出标记，
       相邻两级在柱子上长得一模一样 —— 而各级的处置动作不同。
       ★trip 必须排在 danger 前面★：漏掉它的话，标定了停运值的点位会把
       第 3 级和第 4 级压成同一根满柱子。
       ★四级都可能是 null★ 梯子从上往下填、null 留给低档（2026-08-07 定），
       所以 `warn` 甚至 `alarm` 都可能没有 —— 原来这里写的是 `else if (b.alarm)`，
       在只标了 danger 的点位上会**一根柱子都不画**（连"未设阈值"的灰态都没有，
       就是一条空轨道），看起来和"这项很低，没事"一模一样。 */
    const full = b.trip ?? b.danger ?? b.alarm ?? b.warn;
    if (full) {
      const r = (b.value / full) * 100;
      over = r > 100;
      pct = Math.min(r, 100);
      /* ★判 != null 不判真假★ 阈值 0 是合法的（c2h2_detect 就是 0），
         `b.warn ?` 会把它当成"没标定"悄悄丢掉 —— 与本文件上面记的
         `else if (b.alarm)` 是同一族坑。
         两头都要挡：贴着 0 的线压在左边框上、贴着 100 的压在右边框上，
         都读不出是刻度。满刻度那一级本身就是右边框，不用再画。 */
      ticks = TICKS
        .map((t) => ({ ...t, pct: (b[t.k] as number | null) == null
                                  ? -1 : ((b[t.k] as number) / full) * 100 }))
        .filter((t) => t.pct > 0.5 && t.pct < 99.5);
    } else {
      note = '阈值全部未标定';
    }
  }
  return { key: it.key, label: it.label, unit: it.unit, bar: b,
           pct, over, ticks, cls, note, lim: limText(b) };
}));

const fmt = (v: number | null | undefined) =>
  v === null || v === undefined || Number.isNaN(v)
    ? '—' : v.toFixed(props.digits ?? 2);
</script>

<template>
  <div class="bars">
    <div v-for="r in rows" :key="r.key" class="row" :data-point="r.key"
         :data-level="r.bar?.level ?? -1">
      <div class="name">{{ r.label }}<span class="u dim">({{ r.unit }})</span></div>

      <div class="track" :class="r.cls">
        <!-- 刻度线：注意/告警/报警各一条，★宽度一样，靠颜色分★（见文件头）。
             满刻度那一级不画（它就是右边框）。没有阈值的行一条都不画，
             避免暗示有刻度。 -->
        <div v-for="t in r.ticks" :key="t.cls" class="tick" :class="t.cls"
             :title="t.title" :style="{ left: t.pct + '%' }" />
        <div class="fill" :style="{ width: r.pct + '%' }" />
        <!-- ★超过 100% 显式标出来★ 截断后 110% 与 250% 一模一样。
             满刻度是梯子最高的那一级（trip 或 danger），不是告警阈。 -->
        <div v-if="r.over" class="over" title="已超过本行满刻度（梯子最高一级）">▶</div>
        <!-- ★第 4 级另给一个不依赖颜色的标记★ 紫与紫只差纹理，
             壁挂屏一米开外分不开；文字分得开。 -->
        <span v-if="r.bar?.level === 4" class="trip-tag">停运</span>
        <span v-if="r.note" class="note dim">{{ r.note }}</span>
      </div>

      <div class="val mono" :class="r.cls">{{ fmt(r.bar?.value) }}</div>
      <!-- ★四格定位，缺的写 —★ 槽位就是级；跳过会让后面的数整体左移一格。
           title 说明槽位次序，否则这一列只是四个没有标签的数字。 -->
      <div class="lim dim mono" title="注意 / 告警 / 报警 / 停运（— = 未标定）">{{ r.lim }}</div>
    </div>
  </div>
</template>

<style scoped>
.bars { display: flex; flex-direction: column; gap: 7px }
.row { display: grid; grid-template-columns: 116px 1fr 84px 132px;
       gap: 10px; align-items: center }
.name { font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.u { margin-left: 3px; font-size: 11px }

.track { position: relative; height: 20px; border-radius: 4px;
         background: var(--panel2); border: 1px solid var(--border);
         overflow: hidden }
.fill { height: 100%; border-radius: 3px 0 0 3px; transition: none }

.tick { position: absolute; top: 0; bottom: 0; width: 1px; margin-left: -1px;
        z-index: 1 }
.tick-warn   { background: color-mix(in srgb, var(--orange) 50%, #ffffff) }
.tick-alarm  { background: color-mix(in srgb, var(--red) 50%, #ffffff) }
.tick-danger { background: color-mix(in srgb, var(--purple) 50%, #ffffff) }

/* .lv-warn   .tick-warn,
.lv-alarm  .tick-warn,  .lv-alarm  .tick-alarm,
.lv-danger .tick-warn,  .lv-danger .tick-alarm,  .lv-danger .tick-danger,
.lv-trip   .tick-warn,  .lv-trip   .tick-alarm,  .lv-trip   .tick-danger {
  background: var(--border);
} */
.over { position: absolute; right: 3px; top: 0; line-height: 20px;
        font-size: 11px; color: var(--on-primary); z-index: 2 }
.note { position: absolute; left: 8px; top: 0; line-height: 20px; font-size: 11px }

/* ★用报警语义色★ 这里就是报警状态本身，与 --chart-* 那套曲线色不同。
   ★四级四色（2026-08-06）★ 正常绿 / 注意橙 / 告警红 / 报警紫。 */
.lv-ok    .fill, .fill.lv-ok    { background: var(--green) }
.lv-warn  .fill { background: var(--orange) }
.lv-alarm .fill { background: var(--red) }
.lv-danger .fill { background: var(--purple) }
.lv-danger.track { border-color: var(--purple); border-width: 2px }

.lv-trip .fill {
  background:
    repeating-linear-gradient(135deg,
      transparent 0 4px,
      color-mix(in srgb, var(--on-primary) 55%, transparent) 4px 8px),
    var(--purple);
}
.lv-trip.track { border-color: var(--purple); border-width: 3px }
.trip-tag {
  position: absolute; right: 3px; top: 1px; z-index: 3;
  font-size: 10px; font-weight: 700; line-height: 16px; padding: 0 4px;
  border-radius: 3px; background: var(--purple); color: var(--on-primary);
}

/* ── 不表态（缺数据 / 质量坏 / 没有阈值）───────────────────────────────────
   ★必须一眼看出"这一行没被判过"★ 只是"不给填充"还不够 —— 一条空轨道
   和"值很小、柱子很短"长得几乎一样，会被当成"这项很低，没事"。
   所以整条轨道灰掉 + 斜纹 + 虚线边框：斜纹在四套主题下都读得出"无效/不适用"，
   而且不占用任何一个报警语义色。★绝不能是绿的★——绿的含义是"判过且合格"。 */
.lv-none  .fill  { background: transparent }
.lv-none.track {
  border-style: dashed;
  border-color: var(--disabled);
  background:
    repeating-linear-gradient(135deg,
      transparent 0 5px,
      color-mix(in srgb, var(--disabled) 45%, transparent) 5px 10px),
    var(--backdrop);
}
/* 说明文字压在斜纹上会糊成一片 —— 垫一层实底再写，否则"未设阈值"这句
   看不清，灰态就只剩"一片灰"而不知道灰在哪。 */
.lv-none .note { color: var(--text-2); background: var(--backdrop);
                 padding: 0 5px; border-radius: 3px; line-height: 18px; top: 1px }
/* 值本身照常显示（co/co2 是有值的，只是没阈值可判），但压暗一档，
   与"判过且正常"的黑色数字区分开 */
.val.lv-none { color: var(--dim); font-weight: 500 }

.val { font-size: 15px; font-weight: 600; text-align: right }
.val.lv-warn  { color: var(--orange) }
.val.lv-alarm { color: var(--red) }
/* 数值也跟着走紫。★下划线保留★ 与柱子的描边同一个理由：红↔紫在色觉异常下
   最容易混，而这两级的处置动作不同，得留一个不依赖颜色的通道。 */
.val.lv-danger { color: var(--purple); text-decoration: underline }
/* 第 4 级：同色 + 双下划线，仍是"不依赖颜色的第二通道"那条思路 */
.val.lv-trip { color: var(--purple); text-decoration: underline double; font-weight: 800 }
.lim { font-size: 11px; text-align: right; white-space: nowrap }

@media (max-width: 700px) {
  .row { grid-template-columns: 92px 1fr 70px }
  .lim { display: none }
}
</style>
