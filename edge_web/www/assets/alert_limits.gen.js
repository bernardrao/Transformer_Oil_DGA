/* 本文件由 scripts/gen_alert_limits.py 生成，★不要手改★。
   改阈值请改 standards/custom_limit_policy.json 的 own_limits，然后重新构建。

   dga.js 从 ALERT_LIMITS_GEN 取数字，标题/单位仍写在 dga.js 里 ——
   ★数字是生成的，措辞是人写的★，两者混在一起就没法只同步前者。
   v[i] 对应电平 i+1；null = 该级未标定，severityOf 必须跳过它
   （`v >= null` 在 JS 里是 `v >= 0`，恒成立，会把每一项都染成"注意"）。 */
const ALERT_LIMITS_GEN = {
  c2h2: { op: '>', v: [0.3, 1, 2, 5] },
  c2h4: { op: '>', v: [50, 100, 200, null] },
  c2h6: { op: '>', v: [65, 100, 150, null] },
  ch4: { op: '>', v: [120, 400, 1000, null] },
  clamp_current: { op: '>=', v: [null, 100, 300, null] },
  co: { op: '>', v: [350, 570, 1200, 1600] },
  co2: { op: '>', v: [2500, 4000, 10000, null] },
  co_over_co2: { op: '>', v: [null, 0.1, 0.25, null] },
  core_current: { op: '>=', v: [null, 100, 300, null] },
  gas_content: { op: '>=', v: [2, 3, 5, null] },
  h2: { op: '>', v: [100, 300, null, 700] },
  micro_water: { op: '>=', v: [null, 25, 35, 50] },
  oil_level: { op: '<=', v: [null, 10, 5, null] },
  oil_temp: { op: '>=', v: [null, 85, 95, null] },
  tdcg: { op: '>', v: [720, 1920, 4630, null] },
  total_hc: { op: '>=', v: [150, 300, 500, 700] },
};
const C2H2_DETECT = 0;
