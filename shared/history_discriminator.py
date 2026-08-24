"""
历史数据趋势判别 —— 对应"具备每15分钟、多年气+温历史"条件下的漏报兜底。

解决快照闸门（recall_first_triage）留下的两类残余：
    · 过热残余（气体低但真过热）：靠油温趋势/温升 + 气体产气速率兜底。
    · 放电漏报（H2偏高但卡在正常带下、乙炔≈0）：局放持续产氢，靠 H2 产气速率
      /相对自身基线 + 气-温联合模式识别，不需铺开局放在线监测。

核心思想（务必保持）：
    1. 看"产气速率 / 相对该台自身基线的偏移"，而非气体绝对值（IEEE C57.104 即用
       产气速率）。低但在升 = 故障；低而平 = 正常。
    2. 气-温联合：H2上升 且 温度平稳 -> 电气型(放电)嫌疑；H2与温度同升 -> 过热。
    3. 报警需"近窗速率为正"且"当前持续高于自身基线"两条同时成立，这样天然滤掉
       受潮/补油/负载引起的瞬时尖峰（老尖峰不在近窗、当前已回落），压住误报。
       （这一持续性判据与任务2.1的突变检测/CUSUM同源。）

所有阈值均为可调 demo 起始值，需用现场真实历史标定。本文件不依赖真实数据即可
运行（__main__ 用合成序列自测四种典型情形，验证判别逻辑）。
"""

from dataclasses import dataclass
from typing import Dict, Optional, Sequence

import numpy as np

# --- 可调旋钮（demo起始值，需按现场历史标定）-------------------------------
SAMPLES_PER_DAY = 96              # 15分钟采样 -> 每天96点
RATE_WINDOW_DAYS = 30            # 产气速率/趋势的回看窗口（天）
PERSIST_DAYS = 3                # "当前水平"取最近几天均值（持续性，滤瞬时尖峰）
BASELINE_PERCENTILE = 10         # 自身基线取历史低分位（稳健，抗尖峰）
H2_RATE_ALARM_PPM_PER_DAY = 0.3  # H2 产气速率报警阈值（ppm/天）
H2_BASELINE_SIGMA = 3.0          # 当前水平相对基线偏移报警（× 基线波动标准差）
OILTEMP_RISE_ALARM_C_PER_DAY = 0.05   # 油温上升速率报警阈值（°C/天，示例）
TEMP_FLAT_C_PER_DAY = 0.02       # 判"温度平稳"的速率上限（°C/天）


@dataclass
class TrendResult:
    status: str          # "NORMAL_STABLE" | "DISCHARGE_SUSPECT" | "THERMAL_SUSPECT"
    route: str           # "AUTO_NORMAL" | "PD_CONFIRM" | "OILTEMP_CONFIRM"
    h2_rate: float       # H2 近窗产气速率（ppm/天）
    h2_baseline: float
    h2_dev_sigma: float  # 当前 H2 水平相对基线偏移（sigma 数）
    temp_rate: float     # 油温近窗速率（°C/天）
    sustained: bool      # 是否"持续上升"（速率为正 且 当前持续高于基线）
    reason: str


def _slope_per_day(y: np.ndarray, samples_per_day: int) -> float:
    """对序列做最小二乘线性拟合，返回斜率（单位/天）。"""
    if len(y) < 2:
        return 0.0
    t_days = np.arange(len(y)) / samples_per_day
    return float(np.polyfit(t_days, y, 1)[0])


def discriminate(gas_ts: Dict[str, Sequence[float]],
                 oil_temp_ts: Optional[Sequence[float]] = None,
                 samples_per_day: int = SAMPLES_PER_DAY) -> TrendResult:
    """
    对一台变压器的一段多年历史（气体 + 可选油温）做趋势判别。

    参数
    ----
    gas_ts : dict
        至少含 "H2"；可含 CH4/C2H6/C2H4/C2H2。每个值是等间隔时间序列。
    oil_temp_ts : 序列 或 None
        油温时间序列（现场完整时传入）。None 时只用气体趋势，过热判别能力下降。
    """
    h2 = np.asarray(gas_ts["H2"], dtype=float)

    # 自身基线（历史低分位）与其波动（稳健：用下半部分的标准差）
    baseline = float(np.percentile(h2, BASELINE_PERCENTILE))
    lower = h2[h2 <= np.percentile(h2, 50)]
    base_sigma = float(np.std(lower)) or float(np.std(h2)) or 1e-6

    # 近窗速率 + 当前持续水平（最近 PERSIST_DAYS 天均值，滤掉更早的瞬时尖峰）
    rate_win = h2[-RATE_WINDOW_DAYS * samples_per_day:]
    persist_win = h2[-PERSIST_DAYS * samples_per_day:]
    h2_rate = _slope_per_day(rate_win, samples_per_day)
    current_level = float(np.mean(persist_win))
    h2_dev_sigma = (current_level - baseline) / base_sigma

    # 持续上升 = 近窗速率为正 且 当前水平持续高出基线（两条都要，滤瞬时尖峰）
    h2_sustained = (h2_rate >= H2_RATE_ALARM_PPM_PER_DAY) and (h2_dev_sigma >= H2_BASELINE_SIGMA)

    temp_rate = 0.0
    temp_rising = temp_flat = False
    if oil_temp_ts is not None:
        t = np.asarray(oil_temp_ts, dtype=float)[-RATE_WINDOW_DAYS * samples_per_day:]
        temp_rate = _slope_per_day(t, samples_per_day)
        temp_rising = temp_rate > OILTEMP_RISE_ALARM_C_PER_DAY
        temp_flat = abs(temp_rate) <= TEMP_FLAT_C_PER_DAY

    if not h2_sustained and not temp_rising:
        return TrendResult("NORMAL_STABLE", "AUTO_NORMAL", h2_rate, baseline,
                           h2_dev_sigma, temp_rate, h2_sustained,
                           "气体低而平、油温平稳 -> 判正常")

    # 有异常上升：用气-温联合区分放电 vs 过热
    if temp_rising:
        return TrendResult("THERMAL_SUSPECT", "OILTEMP_CONFIRM", h2_rate, baseline,
                           h2_dev_sigma, temp_rate, h2_sustained,
                           "气体上升且油温同步上升 -> 过热嫌疑 -> 油温分支")
    if h2_sustained and temp_flat:
        return TrendResult("DISCHARGE_SUSPECT", "PD_CONFIRM", h2_rate, baseline,
                           h2_dev_sigma, temp_rate, h2_sustained,
                           "H2持续上升但油温平稳 -> 电气型(放电)嫌疑 -> 局放确认")
    # H2 在升、但无油温数据无法判温度是否平 -> 保守送局放确认（放电优先，避免漏报）
    return TrendResult("DISCHARGE_SUSPECT", "PD_CONFIRM", h2_rate, baseline,
                       h2_dev_sigma, temp_rate, h2_sustained,
                       "H2持续上升、油温未知 -> 保守按放电嫌疑送局放确认")


# ---------------------------------------------------------------------------
# 合成序列自测：4种典型情形，验证判别逻辑（无需真实数据）
# ---------------------------------------------------------------------------
def _synth(days, h2_fn, temp_fn, seed):
    rng = np.random.default_rng(seed)
    n = days * SAMPLES_PER_DAY
    tt = np.arange(n) / SAMPLES_PER_DAY
    h2 = np.clip(h2_fn(tt) + rng.normal(0, 1.5, n), 0, None)
    temp = temp_fn(tt) + rng.normal(0, 0.8, n)
    return {"H2": h2}, temp


def _selftest():
    print("=" * 74)
    print("历史趋势判别 —— 合成序列自测（每15分钟，各120天）")
    print("=" * 74)
    cases = [
        ("① 稳定正常（H2低而平，油温平）",
         _synth(120, lambda t: 20 + 0*t, lambda t: 55 + 0*t, 1), "NORMAL_STABLE"),
        ("② 发展型局放（H2 20->85缓升，油温平）",
         _synth(120, lambda t: 20 + (85-20)*t/120, lambda t: 55 + 0*t, 2), "DISCHARGE_SUSPECT"),
        ("③ 发展型过热（H2升 且 油温 55->75升）",
         _synth(120, lambda t: 20 + (70-20)*t/120, lambda t: 55 + (75-55)*t/120, 3), "THERMAL_SUSPECT"),
        ("④ 瞬时尖峰（H2平，仅第60天鼓包2天后回落，当前已正常）",
         _synth(120, lambda t: 20 + 70*np.exp(-((t-60)**2)/(2*1.0**2)), lambda t: 55 + 0*t, 4),
         "NORMAL_STABLE"),
    ]
    ok = 0
    for name, (gas, temp), expect in cases:
        r = discriminate(gas, temp)
        flag = "OK " if r.status == expect else "!! "
        ok += (r.status == expect)
        print(f"\n{flag}{name}")
        print(f"    判别: {r.status}  路由: {r.route}")
        print(f"    H2近窗速率={r.h2_rate:+.3f}ppm/天  基线={r.h2_baseline:.1f}  "
              f"当前偏移={r.h2_dev_sigma:+.1f}σ  温速率={r.temp_rate:+.3f}°C/天  持续上升={r.sustained}")
        print(f"    理由: {r.reason}  (期望: {expect})")
    print(f"\n自测通过 {ok}/{len(cases)}")


if __name__ == "__main__":
    _selftest()
