"""standards.py — 国标原文 + 本项目策略 → 这台设备该用哪几个阈值。

═══════════════════════════════════════════════════════════════════════════
三份东西，各管各的
═══════════════════════════════════════════════════════════════════════════
    standards/source/*.json   ★国标原文★，逐格抄录，改版时整份替换
    standards/custom_limit_policy.json  ★我们的策略★，每一条都可以被质疑、被改
    standards/resolver.py（本文件）只是把上面两份**走一遍**的机器

★本文件里不许出现任何阈值数字★ —— 出现了就是第四个真相源。
唯一的例外是判空/判方向那类结构性常量。

═══════════════════════════════════════════════════════════════════════════
为什么是配置期展开，不是运行期现算
═══════════════════════════════════════════════════════════════════════════
分档规则若在运行期解析，C++ 采集器、adv_edge_web、edge_web、rate_baseline
四处各要实现一遍 —— 那是把「四份**数值**漂移」升级成「四份**规则**漂移」，
后者连对账都写不出来。展开成普通数字之后，`test_threshold_consistency.py`
那套对账继续有效，规则只有这一份实现。
副作用：改铭牌之后要重跑 `scripts/resolve_limits.py`。代价是明码标价的。

═══════════════════════════════════════════════════════════════════════════
★解析器只产出 warn / alarm 两个数★
═══════════════════════════════════════════════════════════════════════════
不动 `op`（方向写反的后果这个项目吃过：oil_level 的 LE 一翻，油位低到底也
不报警），不动 `danger`（标准没给第三级，那是本项目的工程判断）。
"""
import json
import os
from typing import Any, Dict, List, Optional, Tuple

STATE_COMMISSIONING = "commissioning"
STATE_IN_SERVICE = "in_service"
STATES = (STATE_COMMISSIONING, STATE_IN_SERVICE)

_HERE = os.path.dirname(os.path.abspath(__file__))
STD_DIR = os.path.join(_HERE, "source")
POLICY_PATH = os.path.join(_HERE, "custom_limit_policy.json")


class StandardsError(RuntimeError):
    """★声明式不可用★：原文或策略缺失/自相矛盾时抛出，绝不"用个默认值继续跑"。"""


# ── 装载 ────────────────────────────────────────────────────────────────────
class Bundle:
    """一次装载的结果：若干份标准原文 + 一份策略。"""

    def __init__(self, standards: Dict[str, Any], policy: Dict[str, Any]):
        self.standards = standards      # 文件名（去 .json） -> 原文 dict
        self.policy = policy

    def deref(self, ref: str) -> Dict[str, Any]:
        """走 "文件名:a.b.c" 这种引用。★找不到就报错，不返回空★

        返回空会让这个点位静默地"没有阈值"，而没有阈值在本系统里等于不判 ——
        又一条无声通道。宁可启动失败。
        """
        if ":" not in ref:
            raise StandardsError(f"来源引用格式应为「文件名:路径」，实得 {ref!r}")
        fname, path = ref.split(":", 1)
        node: Any = self.standards.get(fname)
        if node is None:
            raise StandardsError(
                f"没有装载标准 {fname!r}（有的是 {sorted(self.standards)}）")
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                raise StandardsError(f"标准 {fname} 里走不到路径 {path!r}（卡在 {part!r}）")
            node = node[part]
        return node


def load(std_dir: str = STD_DIR, policy_path: str = POLICY_PATH) -> Bundle:
    """装载 config/standards/*.json 与 standards/custom_limit_policy.json。"""
    if not os.path.isdir(std_dir):
        raise StandardsError(f"标准原文目录不存在：{std_dir}")
    stds: Dict[str, Any] = {}
    for fn in sorted(os.listdir(std_dir)):
        if not fn.endswith(".json"):
            continue
        with open(os.path.join(std_dir, fn), encoding="utf-8") as f:
            stds[fn[:-5]] = json.load(f)
    if not stds:
        raise StandardsError(f"{std_dir} 里一份标准原文都没有")
    with open(policy_path, encoding="utf-8") as f:
        policy = json.load(f)
    return Bundle(stds, policy)


# ── 档位 ────────────────────────────────────────────────────────────────────
def _norm_bands(p: Dict[str, Any], point: str) -> List[Dict[str, Any]]:
    """把原文里各种形状的档位归一成 [{lo, hi, value}]（kV，None=无界）。

    ★入参是**点位节点本身**★ —— limit_policy 里的引用已经指到那一层
    （…points.c2h2 / …points.micro_water.by_state.in_service），
    再往里找一层 points 就成了对路径的二次解释，两处一改就对不上。

    三种形状：
      · `bands = [{max_kv|min_kv, value}, …]`   表2 / 表3 / DL/T 596
      · `{min_kv, value}`                        9.3.3 b) 那种单边条文
      · `bands = null`                           原文明确不给数值（表3 的 CO/CO2）
    """
    if not isinstance(p, dict):
        raise StandardsError(f"点位 {point!r} 的来源节点不是对象")
    if "bands" in p:
        if p["bands"] is None:
            raise StandardsError(
                f"点位 {point!r} 在该表里**没有数值**（原文明确不给，如表3 的 CO/CO2 "
                "写「见 10.2.3.1」）—— 不该把它列进 resolved_points")
        out = []
        for b in p["bands"]:
            out.append({"lo": b.get("min_kv"), "hi": b.get("max_kv"),
                        "value": float(b["value"])})
        return out
    if "value" in p:
        return [{"lo": p.get("min_kv"), "hi": p.get("max_kv"),
                 "value": float(p["value"])}]
    raise StandardsError(f"点位 {point!r} 的节点既没有 bands 也没有 value")


def stricter(a: float, b: float, op: str) -> float:
    """两个阈值里更严的那个。★方向决定谁更严★

    `>` / `>=`（越大越坏）：小的更严。 `<=`（越小越坏，如油位）：大的更严。
    ★不许一律取 min★ —— 对 `<=` 取 min 会把阈值一路调到永不触发。
    """
    if op == "<=":
        return max(a, b)
    if op in (">", ">="):
        return min(a, b)
    raise StandardsError(f"不认识的方向：{op!r}（严格性依赖方向，不能默认成 '>'）")


def strictest(bands: List[Dict[str, Any]], op: str) -> float:
    vals = [b["value"] for b in bands]
    out = vals[0]
    for v in vals[1:]:
        out = stricter(out, v, op)
    return out


def _in_band(b: Dict[str, Any], kv: float) -> bool:
    return ((b["lo"] is None or kv >= b["lo"])
            and (b["hi"] is None or kv <= b["hi"]))


def pick(bands: List[Dict[str, Any]], kv: Optional[float], op: str,
         policy: Dict[str, Any]) -> Tuple[Optional[float], str, bool]:
    """按电压选档 → (值, 说明, 是否用了非权威的外推/兜底)。

    值为 None 表示"这一档标准没有规定，也不该外推"（只有 warn 源会出现，
    如 9.3.3 b) 只管 ≥330kV，低压段就该退回规则 ①）。
    """
    if not bands:
        raise StandardsError("bands 为空，无档可选")
    if kv is None:
        mode = (policy.get("unknown_voltage") or {}).get("mode", "strictest")
        if mode != "strictest":
            raise StandardsError(f"unknown_voltage.mode 只支持 'strictest'，实得 {mode!r}")
        return strictest(bands, op), "铭牌未填电压等级 → ★取最严档★（不猜，宁可多报）", True

    for b in bands:
        if _in_band(b, kv):
            lo = "" if b["lo"] is None else f"{b['lo']:g}~"
            hi = "无上限" if b["hi"] is None else f"{b['hi']:g}kV"
            return b["value"], f"{kv:g}kV 落在「{lo}{hi}」档", False

    # 落在所有档之外 —— 单边档（如 9.3.3 b) 的 ≥330kV）返回 None，让调用方降级
    单边 = len(bands) == 1 and (bands[0]["lo"] is not None or bands[0]["hi"] is not None)
    if 单边:
        return None, f"{kv:g}kV 不在该条文的适用范围内", False

    mode = (policy.get("band_extrapolation") or {}).get("mode", "extend_edges")
    if mode != "extend_edges":
        raise StandardsError(f"band_extrapolation.mode 只支持 'extend_edges'，实得 {mode!r}")
    lows = [b for b in bands if b["lo"] is not None and kv < b["lo"]]
    if lows:
        b = min(lows, key=lambda x: x["lo"])
        return b["value"], (f"{kv:g}kV 低于标准最低档，★外推★用最低档"
                            f"（{b['lo']:g}kV 起）的值"), True
    b = max(bands, key=lambda x: (x["hi"] is None, x["hi"] or 0))
    return b["value"], f"{kv:g}kV 高于标准最高档，★外推★用最高档的值", True


# ── 解析 ────────────────────────────────────────────────────────────────────
def resolved_points(bundle: Bundle) -> List[str]:
    return list((bundle.policy.get("resolved_points") or {}).get("points") or [])


def default_state(bundle: Bundle) -> str:
    v = (bundle.policy.get("default_op_state") or {}).get("value")
    if v not in STATES:
        raise StandardsError(f"limit_policy.default_op_state.value={v!r} 不是合法状态")
    return v


def split_factor(bundle: Bundle) -> float:
    """`warn_rule.split_factor` —— ★非标准条文，缺省不自己编★"""
    wr = bundle.policy.get("warn_rule") or {}
    f = wr.get("split_factor")
    if f is None:
        raise StandardsError(
            "custom_limit_policy.json 缺 warn_rule.split_factor。★本模块不内置这个数★"
            "——它是「国标没给注意一级时自己取个更严值」的取法，非标准条文，"
            "必须在策略文件里显式写明并可审阅。")
    f = float(f)
    if not (0.0 < f < 1.0):
        raise StandardsError(f"split_factor={f} 不在 (0,1) 内；它必须让 warn 比 alarm 更严")
    return f


def resolve_point(bundle: Bundle, point: str, voltage_kv: Optional[float],
                  state: str, op: str,
                  existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """一个点位在某台设备上的解析结果。

    op 由**调用方**给（来自既有 alert_limits）—— 本模块不改方向，见文件头。
    """
    src = ((bundle.policy.get("sources") or {}).get(point) or {}).get(state)
    if not src or "alarm" in src is None:
        raise StandardsError(f"limit_policy.sources.{point}.{state} 没有配 alarm 来源")

    notes: List[str] = []
    approx = False

    # ── alarm：国标注意值 ──
    a_node = bundle.deref(src["alarm"])
    a_bands = _norm_bands(a_node, point)
    alarm, why, ap = pick(a_bands, voltage_kv, op, bundle.policy)
    approx |= ap
    if alarm is None:
        raise StandardsError(f"{point} 的 alarm 档没选出来（来源 {src['alarm']}）")
    notes.append(f"alarm={alarm:g}（{why}）　来源 {src['alarm']}")

    # ── warn：⓪标准自己给了 → ①借更严的档 → ②按系数分 ──
    warn = None
    if "warn" in src:
        w_bands = _norm_bands(bundle.deref(src["warn"]), point)
        warn, w_why, wap = pick(w_bands, voltage_kv, op, bundle.policy)
        if warn is not None:
            approx |= wap
            notes.append(f"warn={warn:g}（⓪标准直接给了「注意」级：{w_why}）"
                         f"　来源 {src['warn']}　★有出处★")
        else:
            notes.append(f"⓪不适用：{w_why}")
    if warn is None:
        s = strictest(a_bands, op)
        if s != alarm:
            warn = s
            notes.append(f"warn={warn:g}（①借该点位其它电压档里最严的那一档，★仍是标准数字★）")
        else:
            f = split_factor(bundle)
            warn = alarm / f if op == "<=" else alarm * f
            approx = True
            notes.append(f"warn={warn:g}（②本档已是最严、无更严的档可借，"
                         f"按 limit_policy.warn_rule.split_factor={f:g} 取 alarm 的更严侧"
                         f"　⚠️ ★该系数非标准条文★）")

    # ── 永不放宽 ──
    if (bundle.policy.get("never_relax") or {}).get("enabled", True) \
            and existing and existing.get("warn") is not None:
        merged = stricter(float(existing["warn"]), warn, op)
        if merged != warn:
            notes.append(f"★永不放宽★ 既有 warn={float(existing['warn']):g} 更严，保留它")
        warn = merged

    return {"point": point, "state": state, "op": op,
            "warn": warn, "alarm": alarm,
            # ★approximate = 结果里掺了非权威的成分★（外推 / 未知电压 / split 系数）。
            # 界面要能把「照着标准算出来的」和「我们兜的底」分开显示。
            "approximate": approx, "notes": notes}


def resolve(bundle: Bundle, voltage_kv: Optional[float],
            state: Optional[str] = None,
            existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """一台设备的全部解析结果 → {point: {...}}。

    state 为空 → 用策略里的默认，并置 state_defaulted
    （★「没填状态」与「填了运行中」不能在界面上长得一样★）。
    op 从 existing 取；existing 里没有该点位就报错 —— 本模块不猜方向。
    """
    used = state or default_state(bundle)
    if used not in STATES:
        raise StandardsError(f"未知设备状态 {used!r}，只认 {STATES}")
    out: Dict[str, Any] = {}
    for p in resolved_points(bundle):
        ex = (existing or {}).get(p)
        if not ex or not ex.get("op"):
            raise StandardsError(
                f"alert_limits 里没有 {p} 的 op，无法解析 —— ★本模块不猜方向★")
        r = resolve_point(bundle, p, voltage_kv, used, ex["op"], ex)
        r["state_defaulted"] = not state
        if not state:
            r["notes"].append(f"⚠️ 铭牌未填 op_state，按默认「{used}」判")
        out[p] = r
    return out
