<script setup lang="ts">
/* PointGrid.vue — 测点方格（参考界面首页那几排卡片）
 *
 * ★缺失显 —，绝不显 0★ 由 display.ts::num() 保证，这里不要自己格式化。
 *
 * ★越限给边框上色★（2026-08-14 用户提："如果报警，就给上颜色"）
 * 用户同时定了边界：**不报警就不改色**。所以 0（判过且正常）保持默认边框，
 * 不画绿 —— 一屏绿框会让真正该看的那一格淹掉，与"评分 99 分盖住告警"同病。
 *
 * ★但 -1（不可判）不能跟 0 长得一样★ 这是本项目的硬规矩，与上面那条不冲突：
 * 它不上色（它确实不是报警），改用**虚线**边框区分。值缺失时格子里是"—"，
 * 一眼能看出；而"有数但质量坏 / 压根没配阈值"同样是 -1，那时格子里有个正常的
 * 数字，不加虚线就与"判过且合格"分不出来 —— 那是显示层的漏报。
 *
 * ★电平必须由后端给★ 组件不碰阈值：前端自己比一次就是第三份报警口径
 * （采集器 / adv_edge_web / 前端），见 common/alerts.py 顶部。
 * 没有 bars 时一律不上色（不是按"正常"上色）—— 没有电平就是没判过。
 */
import { gridLevelClass, num } from '../lib/display';

type Bar = { level?: number | null };

const props = defineProps<{
  items: { key: string; label: string; unit: string }[];
  values: Record<string, number | null> | null | undefined;
  /** 逐点电平（/api/home 的 bars）。不给 = 本页没有电平信息，一律不上色。 */
  bars?: Record<string, Bar> | null;
  digits?: number;
}>();

/* 电平 → 边框类的规则**住在 lib/display.ts**（gridLevelClass）。
   ★放在那里是为了能被单独断言★：现网长期全是 0 级，渲染测试没有素材去验
   "越限会不会上色" —— 实测把映射改成恒返回空，渲染测试照样全绿。 */
function cellClass(key: string): string {
  return gridLevelClass(props.bars?.[key]?.level);
}
</script>

<template>
  <div class="grid">
    <div v-for="it in items" :key="it.key" class="cell"
         :data-point="it.key" :class="cellClass(it.key)"
         :data-level="bars?.[it.key]?.level ?? ''">
      <div class="val mono">{{ num(values?.[it.key], digits ?? 2) }}</div>
      <div class="lbl dim">{{ it.label }}<span class="u">({{ it.unit }})</span></div>
    </div>
  </div>
</template>

<style scoped>
/* 竖屏：1080 宽下每行 3 个，窄一点自动降到 2 个 */
.grid { display: grid; gap: 10px;
        grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)) }
.cell { padding: 12px 10px; border-radius: var(--radius, 6px);
        background: var(--panel2); border: 1px solid var(--border) }
.val { font-size: 22px; font-weight: 600; line-height: 1.3 }

/* ── 越限：边框上色 ─────────────────────────────────────────────────────────
   ★只有 ≥1 级才上色★ 0（判过且正常）保持默认边框（用户 2026-08-14 定）——
   满屏绿框会把真正该看的那一格淹掉。
   ★2px 不是为了好看★ 1px 的彩色细线在四套主题里对比度都不够（本项目在
   GasBars 的刻度线上量过：细线压背景是 1.3~2.6:1，远低于 3:1），
   加粗 + 同色数字，颜色之外还有两条冗余通道。 */
.cell.lv-warn   { border-color: var(--orange); border-width: 2px; padding: 11px 9px }
.cell.lv-alarm  { border-color: var(--red);    border-width: 2px; padding: 11px 9px }
.cell.lv-danger { border-color: var(--purple); border-width: 2px; padding: 11px 9px }
.cell.lv-trip   { border-color: var(--purple); border-width: 3px; padding: 10px 8px }
.cell.lv-warn   .val { color: var(--orange) }
.cell.lv-alarm  .val { color: var(--red) }
.cell.lv-danger .val, .cell.lv-trip .val { color: var(--purple) }
/* 停运级再加一条斜纹，与"报警"同为紫色时也分得开（同 GasBars 的处理） */
.cell.lv-trip {
  background: repeating-linear-gradient(45deg,
    var(--panel2) 0 6px, color-mix(in srgb, var(--purple) 12%, var(--panel2)) 6px 12px);
}

/* ★不可判：虚线，但**不上色**★ 它不是报警（所以不该抢眼），
   但也绝不能与"判过且合格"长得一样 —— 那是显示层的漏报。
   值缺失时格子里是"—"一眼可见；而"有数但质量坏 / 没配阈值"也是 -1，
   那时格子里是个正常数字，没有虚线就分不出来。 */
.cell.lv-none { border-style: dashed }
.lbl { font-size: 12px; margin-top: 4px }
.u { margin-left: 3px }
</style>
