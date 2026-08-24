<script setup lang="ts">
/* TrendChart.vue — uPlot 折线图封装（趋势页共用）
 *
 * ★为什么是 uPlot 而不是 ECharts★
 * 需要的只是时间序列折线；uPlot 压缩后约 17 KB、canvas 绘制、十万点不卡。
 * 局放 PRPD（相位-幅值密度图）、PRPS（三维谱）、振动波形都**不是折线图**，
 * 换任何大库也不会少一个依赖，所以没必要为了以后先背上 ECharts 的体积。
 *
 * ★canvas 图表与主题的那道坑★
 * SVG 能直接吃 var(--...)，切主题自动跟着变；canvas 不行 —— uPlot 的颜色是
 * **绘制那一刻求出来的 JS 值**，切完主题画布还停在旧配色。夜航模式（纯黑+琥珀，
 * 为保护暗适应视力）里留着白天的亮蓝曲线，正是这个模式最不能出的事。
 * 所以这里自己盯 <html data-theme> 的变化并重建图表 —— ★不靠调用方记得传★，
 * 忘了传的后果是静默的：图还在，只是颜色不对，没人会报错。
 *
 * ★缺数据必须断开，不能连成直线★
 * 后端桶聚合里没有数据的桶给的是 null，uPlot 默认在 null 处断线。
 * 千万不要把 null 填成 0 —— 一段传感器掉线会被画成"气体浓度降到 0"，
 * 那是一条读起来完全正常的曲线，而真相是这段时间根本没有数据。
 */
import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import uPlot from 'uplot';
import 'uplot/dist/uPlot.min.css';

export type TrendRow = Record<string, number | string | null>;

const props = withDefaults(defineProps<{
  rows: TrendRow[];
  /** 要画的字段，按顺序取 --chart-1..8 */
  series: { key: string; label: string }[];
  height?: number;
  /** y 轴单位，只用于坐标轴标注 */
  unit?: string;
}>(), { height: 240, unit: '' });

const box = ref<HTMLDivElement>();
const plot = shallowRef<uPlot>();

/** 序列虚线样式：主题无关的第二重区分手段。★night 下主要靠它认曲线★ */
const DASH: (number[] | undefined)[] = [
  undefined, [8, 4], [2, 3], [12, 3, 2, 3], [6, 3], [1, 3], [10, 5], [4, 2, 1, 2],
];

function cssVar(name: string, fallback: string): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

/** rows → uPlot 的列式数据。★null 原样保留★（见文件头） */
function toData(): uPlot.AlignedData {
  const xs: number[] = [];
  const cols: (number | null)[][] = props.series.map(() => []);
  for (const r of props.rows) {
    const t = typeof r.ts === 'string' ? Date.parse(r.ts) : NaN;
    if (Number.isNaN(t)) continue;      // 时间戳坏了就整行不要，不要猜
    xs.push(t / 1000);
    props.series.forEach((s, i) => {
      const v = r[s.key];
      cols[i].push(typeof v === 'number' ? v : null);
    });
  }
  return [xs, ...cols] as uPlot.AlignedData;
}

function opts(width: number): uPlot.Options {
  const grid = cssVar('--chart-grid', '#ddd');
  const text = cssVar('--text-2', '#555');
  return {
    width,
    height: props.height,
    // 图例交给 uPlot 画（自带值跟随游标），字色由下面的 CSS 接管
    legend: { show: true },
    cursor: { drag: { x: true, y: false } },
    scales: { x: { time: true } },
    axes: [
      { stroke: text, grid: { stroke: grid, width: 1 },
        ticks: { stroke: grid }, font: '11px system-ui' },
      { stroke: text, grid: { stroke: grid, width: 1 },
        ticks: { stroke: grid }, font: '11px system-ui',
        label: props.unit || undefined, labelSize: props.unit ? 22 : 0 },
    ],
    series: [
      {},
      ...props.series.map((s, i) => ({
        label: s.label,
        stroke: cssVar(`--chart-${(i % 8) + 1}`, '#1D3C67'),
        width: 1.6,
        dash: DASH[i % DASH.length],
        // ★不要 spanGaps★ 断了就让它断着
        spanGaps: false,
        points: { show: false },
      })),
    ],
  };
}

function build() {
  if (!box.value) return;
  plot.value?.destroy();
  const w = box.value.clientWidth || 1000;
  plot.value = new uPlot(opts(w), toData(), box.value);
}

let ro: ResizeObserver | undefined;
let mo: MutationObserver | undefined;

onMounted(() => {
  build();
  ro = new ResizeObserver(() => {
    if (box.value && plot.value)
      plot.value.setSize({ width: box.value.clientWidth, height: props.height });
  });
  if (box.value) ro.observe(box.value);

  // ★主题变了就整个重建★ uPlot 没有"改配色"的 API，颜色在 series/axes 里，
  // 只能重建。趋势图几百个点，重建是毫秒级的，不值得为省这点开销留个色差 bug。
  mo = new MutationObserver((ms) => {
    if (ms.some((m) => m.attributeName === 'data-theme')) build();
  });
  mo.observe(document.documentElement, { attributes: true });
});

onBeforeUnmount(() => {
  ro?.disconnect(); mo?.disconnect(); plot.value?.destroy();
});

// 数据或序列变了都要重画（序列变了列数就变了，setData 不够）
watch(() => props.rows, () => plot.value?.setData(toData()), { deep: false });
watch(() => props.series, build, { deep: true });
</script>

<template>
  <div class="trend-chart" data-testid="trend-chart" ref="box" />
</template>

<style>
/* ★非 scoped★：uPlot 的 DOM 是它自己 new 出来的，带不上 scoped 属性。
   这里只改颜色，让画布外的图例/游标标签跟随主题。 */
.trend-chart .u-legend { color: var(--text-2); font-size: 12px }
.trend-chart .u-legend .u-marker { border-width: 2px }
.trend-chart .u-cursor-pt { display: none }
.trend-chart .u-select { background: color-mix(in srgb, var(--primary) 18%, transparent) }
</style>
