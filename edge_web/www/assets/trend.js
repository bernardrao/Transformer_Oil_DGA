// trend.js — 趋势历史 + 点击气体行弹出的趋势弹窗（随主页 DGA 装入）。
//
// 历史由 SSE 数据线累计：app.js 的 pushRealtime 每帧调 window.onRtTick()，把所有点的
// 新值压入各自环形缓冲——弹窗开不开都累计，所以打开时立刻有曲线。点击气体行调
// openTrend(dev, name, label) 打开弹窗画该点曲线。纯前端，不读后端（弹窗只看会话内累计的
// 实时采样，不是入库历史；老的"历史数据"页已并入本弹窗）。

const TREND_LEN = 120;                 // 每点保留最近 N 帧
const _trendHist = {};                 // key = dev + '/' + name(小写) -> [values]
let _trendCur = null;                  // 当前弹窗 { dev, name, label }

function _tkey(dev, name) { return dev + '/' + String(name).toLowerCase(); }

// ── 数据线钩子：每帧累计所有点历史（与弹窗是否打开无关）──────────────────────
window.onRtTick = function () {
  const dd = (window.Alpine && Alpine.store('rt').devices) || {};
  for (const pts of Object.values(dd)) {
    for (const p of (pts || [])) {
      if (p.value == null) continue;
      const v = Number(p.value); if (isNaN(v)) continue;
      const dev = Object.keys(dd).find(k => dd[k] === pts);   // 该数组所属设备
      const k = _tkey(dev, p.name);
      (_trendHist[k] || (_trendHist[k] = [])).push(v);
      if (_trendHist[k].length > TREND_LEN) _trendHist[k].shift();
    }
  }
  if (_trendCur) drawTrendModal();     // 弹窗开着 → 实时追加重绘
};

// ── 打开 / 关闭 ───────────────────────────────────────────────────────────────
function openTrend(dev, name, label) {
  if (!dev) return;
  _trendCur = { dev, name, label };
  const t = document.getElementById('trend-title');
  if (t) t.textContent = (label || name) + ' · 趋势（最近 ' + TREND_LEN + ' 次采样）';
  const m = document.getElementById('trend-modal');
  if (m) m.classList.add('open');
  drawTrendModal();
}
function closeTrend() {
  _trendCur = null;
  const m = document.getElementById('trend-modal');
  if (m) m.classList.remove('open');
}
window.openTrend = openTrend;
window.closeTrend = closeTrend;

// ── 画曲线（适配自原 monitor.js drawTrend，放大到弹窗尺寸）────────────────────
function drawTrendModal() {
  const canvas = document.getElementById('trend-canvas');
  if (!canvas || !_trendCur) return;
  const data = _trendHist[_tkey(_trendCur.dev, _trendCur.name)] || [];
  const dpr = window.devicePixelRatio || 1;
  const W = Math.max(canvas.parentElement.clientWidth - 8, 240), H = 240;
  canvas.width = W * dpr; canvas.height = H * dpr;
  canvas.style.width = W + 'px'; canvas.style.height = H + 'px';
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
  if (data.length < 2) {
    ctx.fillStyle = '#6e7681'; ctx.font = '13px monospace';
    ctx.fillText('暂无历史数据（等待多帧实时采样累计）', W / 2 - 130, H / 2 + 4);
    return;
  }
  const mn = Math.min(...data), mx = Math.max(...data), rng = mx - mn || 1;
  const P = { t: 12, b: 24, l: 56, r: 14 };
  const iW = W - P.l - P.r, iH = H - P.t - P.b;
  const xf = i => P.l + i / (data.length - 1) * iW;
  const yf = v => P.t + iH - ((v - mn) / rng) * iH;
  [0, .25, .5, .75, 1].forEach(fr => {
    const y = P.t + iH * (1 - fr);
    ctx.strokeStyle = '#21262d'; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(P.l, y); ctx.lineTo(W - P.r, y); ctx.stroke();
    ctx.fillStyle = '#6e7681'; ctx.font = '11px monospace';
    ctx.fillText((mn + rng * fr).toFixed(2), 4, y + 4);
  });
  const g = ctx.createLinearGradient(0, P.t, 0, H - P.b);
  g.addColorStop(0, 'rgba(63,185,80,.28)'); g.addColorStop(1, 'rgba(63,185,80,0)');
  ctx.beginPath(); ctx.moveTo(xf(0), yf(data[0]));
  for (let i = 1; i < data.length; i++) ctx.lineTo(xf(i), yf(data[i]));
  ctx.lineTo(xf(data.length - 1), H - P.b); ctx.lineTo(xf(0), H - P.b);
  ctx.closePath(); ctx.fillStyle = g; ctx.fill();
  ctx.beginPath(); ctx.moveTo(xf(0), yf(data[0]));
  for (let i = 1; i < data.length; i++) ctx.lineTo(xf(i), yf(data[i]));
  ctx.strokeStyle = '#3fb950'; ctx.lineWidth = 2; ctx.stroke();
  const lx = xf(data.length - 1), ly = yf(data[data.length - 1]);
  ctx.beginPath(); ctx.arc(lx, ly, 4, 0, Math.PI * 2); ctx.fillStyle = '#3fb950'; ctx.fill();
  ctx.fillStyle = '#8b949e'; ctx.font = '11px monospace';
  ctx.fillText('-' + data.length + '帧', P.l, H - 6);
  ctx.fillText('当前 ' + data[data.length - 1], W - P.r - 96, H - 6);
}

// 弹窗随窗口尺寸变化重绘
window.addEventListener('resize', () => { if (_trendCur) drawTrendModal(); });
