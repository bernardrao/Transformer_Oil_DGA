"""rate_baseline.py — 每日零时基线留存 + 速率判据定时任务。

═══════════════════════════════════════════════════════════════════════════
它做两件事（一次 run 里顺序做完）
═══════════════════════════════════════════════════════════════════════════
① **留存**：把"前日零时"那条读数抄进 `gas_baseline` 表，一台一天一行。
② **比对**：拿每台的最新读数，与昨天的基线（日窗）、约 30 天前的基线（月窗）
   各比一次，把差值**日化**成 ppm/天，按 `rate_limits` 判级。
   命中就往 `diagnosis` 写一行 `job_type='rate'` 并开复检单。

四个窗口、三种量（★不是一个量的四种写法★：浓度增长率只除时间；相对产气速率
再除一次基线浓度；绝对产气速率再乘一次该台的油体积，把浓度换算成真实产气量）：
   daily             ppm/天  IEEE C57.104   各气与 TDCG >30
   monthly           ppm/月  同上           乙炔 >3
   relative_monthly  %/月    DL/T 722-2014  总烃 >10%/月
   absolute_gas      mL/天   DL/T 722-2014  总烃 >6、乙炔 >0.1  ★按台算，要铭牌油量★
★后三个共用月窗那条基线★：多跑几次 _baseline_near 有可能选到不同的那一天，
那样界面上几行数对不上、而没人解释得清为什么。共用之后它们永远讲同一个故事。

═══════════════════════════════════════════════════════════════════════════
★为什么速率报警不占 event_warn/event_alarm 的位★
═══════════════════════════════════════════════════════════════════════════
那两条掩码是 **C++ 采集器**写进 cache_ring 的，而采集器按设计是**无状态**的
（每轮只看当前值，见 alert_codes.h 文件头）——它算不出速率，也不该为了算速率
而背上历史状态。若在 ALERT_* 里给速率留一位，就会有一个**永远没有生产者**的
位：`cross_check()` 得为它开特例，`BIT_NAMES` 会向界面宣称一个并不存在的能力。

所以速率结论走 Python 侧既有的那条路：`diagnosis` + `review_event`。
白捡三样东西：
  · 北向上送（result_uploader 已经在送这两张表）；
  · 「关单只有人工 acknowledge 一个入口」这条召回性质；
  · purge 的规则1/规则4（OPEN 单引用的行不删、未上送的行不删）自动生效。
★不要在 ALERT_CODES.md 里给速率分配位号★，理由就是上面这段。

═══════════════════════════════════════════════════════════════════════════
★留存期：gas_baseline 必须活得比月度窗口长★
═══════════════════════════════════════════════════════════════════════════
边缘的 readings 默认只留 7 天（storage.purge），而月窗要往回看约 30 天。
基线表若跟着 7 天一起删，月度判据就会**永远不触发**，而且一声不吭 ——
一条没有任何报错的漏报通道。所以：
  · `gas_baseline` 由本模块自己清理，保留期取 `rate_limits.baseline_retention_days`；
  · 启动时**校验**它严格大于月窗天数，不满足直接报错退出，不静默降级。
一天一台一行，一年也才几百行，留久一点没有任何代价。
"""
import argparse
import datetime
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

_sys_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _sys_root not in sys.path:
    sys.path.insert(0, _sys_root)

from edge_diagnose.pipeline.storage import SqliteStore              # noqa: E402
from shared import rate_rules                                       # noqa: E402
from shared.rate_rules import LEVEL_WARN, RATE_POINTS               # noqa: E402

#: 基线里存哪些列。★把 tdcg 的六个组分都存下来★——只存一个 tdcg 汇总值的话，
#: 日后想换判据（比如只看烃类）就得等 30 天重新攒基线。
BASELINE_COLS = ("h2", "ch4", "c2h6", "c2h4", "c2h2", "co", "co2", "oil_temp")

SCHEMA = """
CREATE TABLE IF NOT EXISTS gas_baseline (
    company_id     TEXT NOT NULL,
    station_id     TEXT NOT NULL,
    transformer_id TEXT NOT NULL,
    baseline_date  TEXT NOT NULL,   -- 名义日期 'YYYY-MM-DD'（UTC），一台一天一行
    ts             TEXT NOT NULL,   -- ★实际取到的那条读数的时刻★，日化用它算时间差
    h2 REAL, ch4 REAL, c2h6 REAL, c2h4 REAL, c2h2 REAL,
    co REAL, co2 REAL, oil_temp REAL,
    src            TEXT,            -- 'midnight'(零时最近一条) | 'backfill'
    PRIMARY KEY (company_id, station_id, transformer_id, baseline_date)
);
CREATE INDEX IF NOT EXISTS idx_baseline_dev_ts
    ON gas_baseline(company_id, station_id, transformer_id, ts);
"""


def _utcnow() -> datetime.datetime:
    """UTC 的**朴素**时间（无 tzinfo）—— 与 readings.ts 的写法一致。

    不用 `utcnow()` 是因为它在新版 Python 里会打 DeprecationWarning，而这个任务
    跑在 systemd 下，warning 会一行不落地进 journal。★让日志里长期躺着可以忽略的
    警告，等于训练人忽略日志★ —— 真正的错误也会跟着被跳过。
    """
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _parse_ts(ts: str) -> Optional[datetime.datetime]:
    """readings.ts 是 C++ 写的 **UTC 带 Z**（见 storage.purge 的时区说明）。

    ★不许静默失败★ 解析不出来就返回 None，调用方一律当成"不可判"，
    绝不 fallback 到 utcnow()（那会把时间差算成 0，进而把速率算成无穷大）。
    """
    if not ts:
        return None
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1]
    try:
        return datetime.datetime.fromisoformat(s)
    except ValueError:
        return None


def ensure_schema(store: SqliteStore) -> None:
    store.conn.executescript(SCHEMA)
    store.conn.commit()


# ── 配置 ────────────────────────────────────────────────────────────────────
class RateConfigError(RuntimeError):
    """★声明式不可用★：配置缺失/自相矛盾时抛这个，任务退出并说清原因。

    绝不"用一份内置默认继续跑" —— 那等于让速率判据在没人知道的情况下换了口径。
    """


def _nameplate_float(np: Dict[str, Any], key: str) -> Optional[float]:
    """铭牌字段是**字符串**（"" 与 0 必须分得开）。解析不出来 → None，不 fallback。

    ★绝不返回 0★：0 会让 oil_volume_l 返回 None（好），但若哪天有人改成"默认
    取个典型值"，那就是编数据 —— γa 是线性的，编出来的油量会让 mL/d 看着像真的。
    """
    v = np.get(key)
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def load_nameplates(config_path: str) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    """从 stack.json 的 `devices[]` 抽出每台的铭牌，按三级身份建索引。

    ★为什么速率任务需要读设备段★ 绝对产气速率是**唯一按台算**的判据：
    油体积是线性因子，全局一份阈值配不出来。索引键与 `store.list_devices()`
    返回的元组同构，两边对不上的那台会拿到 None → 判据明说"缺台账"，不报正常。
    """
    try:
        with open(config_path, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception as e:  # noqa: BLE001
        raise RateConfigError(f"读取采集器配置失败：{config_path}：{e}") from e
    out: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for d in cfg.get("devices") or []:
        key = (d.get("company_id") or "", d.get("station_id") or "",
               d.get("transformer_id") or "")
        if not all(key):
            continue                       # 没有三级身份的条目 readings 里也不会有
        np = d.get("nameplate") or {}
        out[key] = {
            "oil_mass_kg": _nameplate_float(np, "oil_mass_kg"),
            "oil_density_kg_per_l": _nameplate_float(np, "oil_density_kg_per_l"),
        }
    return out


def load_rate_limits(config_path: str) -> Dict[str, Any]:
    """从 stack.json 读 `rate_limits`。★与 alert_limits 同一份配置文件★

    专家改阈值只需要改这一个文件，不必知道哪些是 C++ 判的、哪些是 Python 判的。
    """
    try:
        with open(config_path, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception as e:  # noqa: BLE001
        raise RateConfigError(f"读取采集器配置失败：{config_path}：{e}") from e

    rl = cfg.get("rate_limits")
    if not isinstance(rl, dict):
        raise RateConfigError(
            f"{config_path} 里没有 rate_limits 段。速率判据的阈值只有这一个来源，"
            "本模块**不内置默认值**（内置就是第二份口径，迟早与配置分叉）。")
    daily = rl.get("daily") or {}
    monthly = rl.get("monthly") or {}
    relative = rl.get("relative_monthly") or {}
    abs_gas = rl.get("absolute_gas") or {}
    if not daily and not monthly and not relative and not abs_gas:
        raise RateConfigError("rate_limits 的 daily / monthly / relative_monthly / "
                              "absolute_gas 四段都是空的，无可判之项")

    win = float(rl.get("monthly_window_days", 30.0))
    keep = float(rl.get("baseline_retention_days", 400))
    if keep <= win:
        # 见文件头：基线活得比月窗短 = 月度判据永不触发，且不报错
        raise RateConfigError(
            f"baseline_retention_days({keep}) 必须严格大于 monthly_window_days({win})，"
            "否则月度判据会因为基线被清掉而永远不触发，且没有任何报错")
    return {
        "enabled": bool(rl.get("enabled", True)),
        "daily": daily, "monthly": monthly, "relative_monthly": relative,
        "absolute_gas": abs_gas,
        # 每台的铭牌（绝对产气速率是唯一按台算的判据，见 load_nameplates）
        "nameplates": load_nameplates(config_path),
        # 相对速率的噪声底（ppm）。★这不是"基线门槛"★ —— 见 rate_rules
        # evaluate_point_relative 上方那段：按基线设门槛会制造真实漏报。
        "relative_min_delta_ppm": float(rl.get("relative_min_delta_ppm", 2.0)),
        "min_days_daily": float(rl.get("min_days_daily", 0.5)),
        "min_days_monthly": float(rl.get("min_days_monthly", 7.0)),
        # 基线离目标日太远就不判（见 _baseline_near：拿远基线算"日增速"= 平均掉突变）
        "daily_max_gap_days": float(rl.get("daily_max_gap_days", 3.0)),
        "monthly_max_gap_days": float(rl.get("monthly_max_gap_days", 15.0)),
        "monthly_window_days": win,
        "baseline_retention_days": keep,
    }


# ── ① 留存 ──────────────────────────────────────────────────────────────────
def _nearest_to_midnight(store: SqliteStore, dev: Tuple[str, str, str],
                         day: datetime.date) -> Optional[Dict[str, Any]]:
    """取 `day` 零时**最近**的一条读数（前后各半天内）。

    ★为什么不是"当天第一条"★ 断链补采时当天第一条可能是下午三点，那不是
    "零时的状态"。取距零时最近的一条，并把**它真实的 ts** 存下来，日化时
    用真实时间差 —— 名义零时会把速率算错，方向还不确定（见 rate_rules 文档）。
    """
    mid = datetime.datetime.combine(day, datetime.time.min)
    lo = (mid - datetime.timedelta(hours=12)).isoformat(timespec="milliseconds") + "Z"
    hi = (mid + datetime.timedelta(hours=12)).isoformat(timespec="milliseconds") + "Z"
    rows = store.conn.execute(
        "SELECT * FROM readings WHERE company_id=? AND station_id=? AND transformer_id=? "
        "AND ts>=? AND ts<=? ORDER BY ts", dev + (lo, hi)).fetchall()
    if not rows:
        return None
    best, best_gap = None, None
    for r in rows:
        t = _parse_ts(r["ts"])
        if t is None:
            continue
        gap = abs((t - mid).total_seconds())
        if best_gap is None or gap < best_gap:
            best, best_gap = r, gap
    return dict(best) if best is not None else None


def _save_baseline(store: SqliteStore, dev: Tuple[str, str, str], day: datetime.date,
                   row: Dict[str, Any], src: str) -> None:
    cols = ",".join(BASELINE_COLS)
    qs = ",".join("?" * len(BASELINE_COLS))
    store.conn.execute(
        f"INSERT OR REPLACE INTO gas_baseline(company_id,station_id,transformer_id,"
        f"baseline_date,ts,{cols},src) VALUES (?,?,?,?,?,{qs},?)",
        dev + (day.isoformat(), row["ts"])
        + tuple(row.get(c) for c in BASELINE_COLS) + (src,))
    store.conn.commit()


def retain_baselines(store: SqliteStore, days_back: int = 1,
                     src: str = "midnight") -> Dict[str, int]:
    """把最近 `days_back` 天的零时读数留存为基线（幂等，已存在的覆盖为最新计算）。

    days_back=1 是每日任务的常规用法："前日零时"。
    更大的值用于补建（--backfill）：边缘 readings 只留 7 天，能补多少补多少，
    ★补不到的日子就是没有★，不编造。
    """
    stats = {"saved": 0, "skipped": 0}
    today = _utcnow().date()
    for dev in store.list_devices():
        for k in range(1, days_back + 1):
            day = today - datetime.timedelta(days=k)
            row = _nearest_to_midnight(store, dev, day)
            if row is None:
                stats["skipped"] += 1
                continue
            _save_baseline(store, dev, day, row, src)
            stats["saved"] += 1
    return stats


def purge_baselines(store: SqliteStore, retention_days: float) -> int:
    """清理过期基线。★保留期由配置给，且已校验过严格大于月窗★"""
    cutoff = (_utcnow().date() - datetime.timedelta(days=retention_days)).isoformat()
    cur = store.conn.execute("DELETE FROM gas_baseline WHERE baseline_date<?", (cutoff,))
    store.conn.commit()
    return cur.rowcount


# ── ② 比对 ──────────────────────────────────────────────────────────────────
def _latest_reading(store: SqliteStore, dev: Tuple[str, str, str]) -> Optional[Dict[str, Any]]:
    r = store.conn.execute(
        "SELECT * FROM readings WHERE company_id=? AND station_id=? AND transformer_id=? "
        "ORDER BY ts DESC LIMIT 1", dev).fetchone()
    return dict(r) if r else None


def _baseline_near(store: SqliteStore, dev: Tuple[str, str, str],
                   target: datetime.date, max_gap_days: float) -> Optional[Dict[str, Any]]:
    """离 `target` 最近的一条基线；离得太远则返回 None（= 不判，不是正常）。

    ★取最近而不是"必须正好那天"★ 断链、装置离线、补采都会让某一天没有基线；
    "没有正好 30 天前的那条就不判"= 一断网月度判据就静默失效。取最近的一条，
    真实时间差由 ts 算出来，判据用的是**日化后的速率**，差几天不影响正确性。

    ★但必须有上限★ 日窗若拿一条 30 天前的基线来算，得到的是**30 天的平均**
    日增速 —— 一台前 27 天平稳、最近 3 天暴涨的变压器，平均下来完全正常。
    这是漏报，而且看起来一切正常。所以离目标太远就明说"没有可比对的基线"。
    """
    rows = store.conn.execute(
        "SELECT * FROM gas_baseline WHERE company_id=? AND station_id=? "
        "AND transformer_id=? ORDER BY baseline_date", dev).fetchall()
    if not rows:
        return None
    best, best_gap = None, None
    for r in rows:
        try:
            d = datetime.date.fromisoformat(r["baseline_date"])
        except ValueError:
            continue
        gap = abs((d - target).days)
        if best_gap is None or gap < best_gap:
            best, best_gap = r, gap
    if best is None or best_gap > max_gap_days:
        return None
    return dict(best)


def evaluate_device(store: SqliteStore, dev: Tuple[str, str, str],
                    cfg: Dict[str, Any]) -> Dict[str, Any]:
    """一台变压器的日窗 + 月窗速率判据。返回结构化结果（不写库）。"""
    now_row = _latest_reading(store, dev)
    out: Dict[str, Any] = {"device": dev, "reading_ts": None,
                           "daily": {}, "monthly": {}, "available": False,
                           "reason": ""}
    if now_row is None:
        out["reason"] = "该台没有任何读数"
        return out
    t_now = _parse_ts(now_row["ts"])
    if t_now is None:
        out["reason"] = f"最新读数的时间戳无法解析：{now_row['ts']!r}"
        return out
    out["reading_ts"] = now_row["ts"]
    out["available"] = True

    today = t_now.date()
    bases: Dict[str, Tuple[Optional[Dict[str, Any]], Optional[float]]] = {}
    for window, target, rules, min_days, scale, max_gap in (
            ("daily", today - datetime.timedelta(days=1), cfg["daily"],
             cfg["min_days_daily"], 1.0, cfg["daily_max_gap_days"]),
            ("monthly", today - datetime.timedelta(days=cfg["monthly_window_days"]),
             cfg["monthly"], cfg["min_days_monthly"], cfg["monthly_window_days"],
             cfg["monthly_max_gap_days"])):
        base = _baseline_near(store, dev, target, max_gap)
        elapsed = None
        if base is not None:
            t_base = _parse_ts(base["ts"])
            if t_base is not None:
                elapsed = (t_now - t_base).total_seconds() / 86400.0
        bases[window] = (base, elapsed)
        # ★判点 = 标准点位 ∪ 配置里出现的点位★
        # 只取交集的话，专家在配置里新加一个点（比如给 co2 定了速率阈）会被
        # 静默忽略；只取标准清单的话，没配阈值的点又会消失在界面上。并集之下：
        # 配了的照判，没配的以"未标定"出现 —— 两种都看得见。
        pts = sorted(set(RATE_POINTS) | set(rules.keys()))
        res = rate_rules.evaluate(now_row, base, elapsed, rules, window=window,
                                  min_days=min_days, scale_days=scale, points=pts)
        out[window] = {k: v.as_dict() for k, v in res.items()}
        out[window + "_worst"], hits = rate_rules.worst(res)
        out[window + "_hits"] = [h.as_dict() for h in hits]

    # ── 第三个窗口：相对产气速率（DL/T 722-2014 总烃 >10%/月）──────────────
    # ★复用月窗那条基线★ 同一条基线、同一个真实时间差，只是换个算法除一次
    # 分母。另起一次 _baseline_near 只会带来"两个窗口选到不同基线"的可能，
    # 那时界面上两行数对不上，而没人能解释为什么。
    rel_rules = cfg.get("relative_monthly") or {}
    r_base, r_elapsed = bases.get("monthly", (None, None))
    r_pts = sorted(set(rate_rules.RELATIVE_POINTS) | set(rel_rules.keys()))
    res = rate_rules.evaluate_relative(
        now_row, r_base, r_elapsed, rel_rules,
        min_days=cfg["min_days_monthly"], month_days=cfg["monthly_window_days"],
        min_delta=cfg["relative_min_delta_ppm"], points=r_pts)
    out["relative_monthly"] = {k: v.as_dict() for k, v in res.items()}
    out["relative_monthly_worst"], hits = rate_rules.worst(res)
    out["relative_monthly_hits"] = [h.as_dict() for h in hits]

    # ── 第四个窗口：绝对产气速率 mL/天（DL/T 722-2014）────────────────────
    # ★唯一按台算的判据★：油体积是线性因子，同一个 6 mL/d 对 202L 的机器几乎
    # 不可能触发、对 30t 的机器比 30ppm/天 严两个数量级。铭牌没填 → 明说"缺台账"。
    # 用月窗的基线：导则的 Δt 是"两次取样时间间隔中的实际运行时间"，说的是例行
    # 色谱的周期；拿一天的差值算，6 mL/d 在大机器上折合 0.18 ppm/天，低于色谱噪声。
    ag_rules = cfg.get("absolute_gas") or {}
    np = (cfg.get("nameplates") or {}).get(dev) or {}
    vol_l = rate_rules.oil_volume_l(np.get("oil_mass_kg"),
                                    np.get("oil_density_kg_per_l"))
    out["oil_volume_l"] = vol_l
    ag_pts = sorted(set(rate_rules.ABSOLUTE_GAS_POINTS) | set(ag_rules.keys()))
    res = rate_rules.evaluate_absolute_gas(
        now_row, r_base, r_elapsed, ag_rules,
        min_days=cfg["min_days_monthly"], volume_l=vol_l, points=ag_pts)
    out["absolute_gas"] = {k: v.as_dict() for k, v in res.items()}
    out["absolute_gas_worst"], hits = rate_rules.worst(res)
    out["absolute_gas_hits"] = [h.as_dict() for h in hits]
    return out


def _reason_text(ev: Dict[str, Any]) -> str:
    parts = []
    # ★三个窗口都要在这里★ 漏掉一个，那个窗口的命中会开出一张原因为空的复检单
    for window, label in (("daily", "日增长"), ("monthly", "月增长"),
                          ("relative_monthly", "相对月增长"),
                          ("absolute_gas", "绝对产气速率")):
        for h in ev.get(window + "_hits", []):
            parts.append(f"{label} {h['point']}={h['shown']:.2f}{h['unit']}"
                         f"（阈 {h['op']}{h['warn']}）")
    return "速率判据命中：" + "；".join(parts)


def run_once(store: SqliteStore, cfg: Dict[str, Any], *, retain_days: int = 1,
             verbose: bool = True) -> Dict[str, Any]:
    """定时任务的一次完整执行：留存 → 清理 → 比对 → 命中则开单。"""
    ensure_schema(store)
    stats: Dict[str, Any] = {"retained": 0, "skipped": 0, "purged": 0,
                             "devices": 0, "hits": 0, "reviews": 0, "details": []}
    r = retain_baselines(store, days_back=retain_days)
    stats["retained"], stats["skipped"] = r["saved"], r["skipped"]
    stats["purged"] = purge_baselines(store, cfg["baseline_retention_days"])

    now_iso = datetime.datetime.now().isoformat(timespec="seconds")
    for dev in store.list_devices():
        stats["devices"] += 1
        ev = evaluate_device(store, dev, cfg)
        stats["details"].append(ev)
        if not ev["available"]:
            if verbose:
                print(f"  [{'/'.join(dev)}] 跳过：{ev['reason']}")
            continue
        hit = ((ev.get("daily_hits") or []) + (ev.get("monthly_hits") or [])
               + (ev.get("relative_monthly_hits") or [])
               + (ev.get("absolute_gas_hits") or []))
        if verbose:
            d, m = ev.get("daily_worst"), ev.get("monthly_worst")
            r, g = ev.get("relative_monthly_worst"), ev.get("absolute_gas_worst")
            vol = ev.get("oil_volume_l")
            print(f"  [{'/'.join(dev)}] 日窗={d} 月窗={m} 相对月窗={r} "
                  f"绝对产气={g}{'' if vol else '(缺油量)'} 命中={len(hit)}")
        if not hit:
            continue
        stats["hits"] += 1
        reason = _reason_text(ev)
        # ★结论走 diagnosis + review_event★（见文件头：不占 alert 位）
        diag_id = store.insert_diagnosis(
            company_id=dev[0], station_id=dev[1], transformer_id=dev[2],
            run_ts=now_iso, reading_ts=ev["reading_ts"], job_type="rate",
            decision="REVIEW", route="rate", gate_stage="rate",
            suspected_type=None, reason=reason)
        store.open_review(dev[0], dev[1], dev[2], now_iso, diag_id, note=reason)
        stats["reviews"] += 1
    return stats


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="每日零时基线留存 + 气体增长速率判据")
    ap.add_argument("--db", default=os.environ.get("TRANSFORMER_DGA_DB"),
                    help="stack.db 路径（默认取环境变量 TRANSFORMER_DGA_DB）")
    ap.add_argument("--config", default=os.environ.get(
        "COLLECTOR_CONFIG", "/projects/91_transformer_algorithm/run/stack.json"),
        help="采集器 stack.json（rate_limits 从这里读）")
    ap.add_argument("--backfill", type=int, default=0, metavar="N",
                    help="补建最近 N 天的基线。★上限是 readings 的留存天数"
                         "（边缘默认 7 天）★——更早的读数早被 purge 删了，"
                         "补不到的日子会计入 skipped，那是正常的，不是失败")
    ap.add_argument("--dry-run", action="store_true",
                    help="只算不写：不开复检单，也不动 gas_baseline")
    a = ap.parse_args(argv)

    cfg = load_rate_limits(a.config)
    if not cfg["enabled"]:
        print("[rate] rate_limits.enabled=false，本次不判（配置明示关闭，不是故障）")
        return 0

    store = SqliteStore(a.db) if a.db else SqliteStore()
    ensure_schema(store)
    print(f"[rate] 库={store.path} 配置={a.config} "
          f"月窗={cfg['monthly_window_days']}天 基线保留={cfg['baseline_retention_days']}天")
    if a.dry_run:
        for dev in store.list_devices():
            ev = evaluate_device(store, dev, cfg)
            print(f"  [{'/'.join(dev)}] {json.dumps(ev, ensure_ascii=False, default=str)}")
        return 0
    s = run_once(store, cfg, retain_days=max(1, a.backfill))
    print(f"[rate] 基线留存 {s['retained']} 条（无数据跳过 {s['skipped']}），"
          f"清理过期 {s['purged']} 条；判别 {s['devices']} 台，"
          f"命中 {s['hits']} 台，开复检单 {s['reviews']} 张")
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
