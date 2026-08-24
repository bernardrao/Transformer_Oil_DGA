"""handbook.py — 把手册 v2 的四级分档表**展开成本系统的一条梯子**。

═══════════════════════════════════════════════════════════════════════════
它和 resolver.py 是两件事，别合并
═══════════════════════════════════════════════════════════════════════════
    resolver.py   国标原文（DL/T 722 / 596）→ 按**每台设备**的 voltage_kv 选档
    handbook.py   手册 v2（二手汇编）      → 按**全网一个电压口径**展开成全局梯子

为什么不走 resolver：resolver 的产物是「这一台该用多少」，要落到
`devices[].alert_overrides`。而今天**没有任何一个显示层读得到 per-device 阈值**
—— `adv_edge_web/common/scope.py::alert_limits()` 只返回全局那一份，
`edge_web/www/assets/dga.js` 干脆把梯子写死在 JS 里。这两处一旦与采集器分叉，
现象是「采集器判了告警、屏幕上是绿的」= 漏报，而且没有任何测试看得见。
所以：★本次只换数，不动架构★。等那两处改成读每台的有效阈值之后，
把 `fleet_voltage_kv` 换成每台铭牌的 `voltage_kv` 即可，本模块不用改。

═══════════════════════════════════════════════════════════════════════════
★本文件里不许出现任何阈值数字★
═══════════════════════════════════════════════════════════════════════════
数字只能来自 `source/dga-handbook-v2.json`（手册）与调用方给的既有 alert_limits。
出现在这里就是第五个真相源。判空/判方向那类结构性常量除外。
"""
import json
import os
from typing import Any, Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
HANDBOOK_PATH = os.path.join(_HERE, "source", "dga-handbook-v2.json")
POLICY_PATH = os.path.join(_HERE, "custom_limit_policy.json")


class HandbookError(RuntimeError):
    """★声明式不可用★：手册结构或策略对不上时抛出，绝不"取个默认值继续跑"。"""


# ── 序号映射 ────────────────────────────────────────────────────────────────
#: 本系统的四级，L1→L4。
OUR_KEYS: Tuple[str, ...] = ("warn", "alarm", "danger", "trip")

#: 手册的四级，L1→L4。★两边的 "alarm" 差一级★
HB_KEYS: Tuple[str, ...] = ("notice1", "notice2", "alarm", "trip")


def assert_ordinals(hb: Dict[str, Any]) -> None:
    """钉死「按序号对齐，不是按名字对齐」。

    ★这是本文件里最要紧的一个断言★
    手册的 `alarm` 是**第 3 级（告警值）**，我们的 `alarm` 是**第 2 级**。
    一个照名字搬的映射（handbook["alarm"] → limits["alarm"]）会把手册的第 3 级
    塞进我们的第 2 级、并把第 2 级整个丢掉。它能编译、能 round-trip、
    `config_roundtrip_test` 全绿 —— 每一个点位的每一级都错一档，没有任何提示。

    与 alert_codes.h 里「位锚的是序号不是中文名」是同一条规矩的另一个方向：
    那边说「别按中文名解释位」，这边说「别按英文名对齐级」。
    """
    levels = hb.get("levels")
    if not isinstance(levels, dict):
        raise HandbookError("手册缺 levels 块 —— 无法确认级序，拒绝按名字猜")
    for i, want in enumerate(HB_KEYS, start=1):
        node = levels.get(str(i))
        if not isinstance(node, dict) or node.get("key") != want:
            got = (node or {}).get("key") if isinstance(node, dict) else node
            raise HandbookError(
                f"手册 levels.{i}.key 应为 {want!r}，实得 {got!r} —— "
                "手册改版重排了级序。★不许自动跟随★：按序号对齐是这套映射的全部依据，"
                "改了就得人工重新确认每个点位每一级落在哪。")


# ── 方向 ────────────────────────────────────────────────────────────────────
def stricter(a: float, b: float, op: str) -> float:
    """两个阈值里更严的那个。★方向决定谁更严★（与 resolver.stricter 同义）。"""
    if op == "<=":
        return max(a, b)
    if op in (">", ">="):
        return min(a, b)
    raise HandbookError(f"不认识的方向：{op!r}（严格性依赖方向，不能默认成 '>'）")


def _looser_than(a: float, b: float, op: str) -> bool:
    """a 是否比 b 更松（== 相等不算松）。"""
    return a != b and stricter(a, b, op) == b


# ── 选档 ────────────────────────────────────────────────────────────────────
def pick_band(by_band: Optional[List[Dict[str, Any]]], kv: float,
              point: str) -> Dict[str, Any]:
    """按电压等级选手册那一行。`by_band` 按 max_kv 升序，null = 无上限。

    ★用电压值选，不用档位标签选★ —— 微水比气体多切了一层
    （110 / 220 / 750 / 无上限），拿「≤220kV 档」这种标签去索引，
    气体拿到的是 220 那行、微水拿到的也是 220 那行（22/25/30/40），
    而 110kV 设备该用的是 110 那行（30/35/40/50）—— 静默收紧一档。
    """
    if by_band is None:
        raise HandbookError(
            f"手册对 {point!r} **明确不给浓度阈值**（如 CO2：「无硬性浓度阈值」）"
            "—— 不该把它列进 handbook_points")
    for b in by_band:
        hi = b.get("max_kv")
        if hi is None or kv <= float(hi):
            return b
    raise HandbookError(f"{point} 的 by_band 最后一档 max_kv 不是 null，{kv:g}kV 无档可落")


# ── 合并 ────────────────────────────────────────────────────────────────────
def merge_ladder(existing: Dict[str, Any], hb_row: Dict[str, Any], op: str,
                 point: str) -> Tuple[Dict[str, Optional[float]], List[str]]:
    """既有梯子 ∘ 手册那一行 → 新梯子 + 说明。

    两条规则，都写在 custom_limit_policy.json 里，这里只是执行：

      ① **逐级永不放宽**（`never_relax`）：每一级取「既有」与「手册」里更严的。
         一边为空就用另一边。★这是 never_relax 从 warn 一级推广到四级★ ——
         理由不变：放宽的方向正是漏报。

      ② **非单调的那一级置空**（`ladder_monotonic.on_conflict`）：
         逐级合并会造出「L1 比 L2 还松」这种梯子（微水就是：手册 110kV 档
         注意值 30，而我们既有的 alarm 是 25 → 30/25/…，L1 永远先被 L2 吃掉）。
         置空读作「这一档在这个点位上没有独立阈值」，与手册自己写 '—' 同义；
         ★不是删掉一级监视★ —— 越限照样被更高的那一级抓住。

    ②在氢气上还顺手解决了另一件事：既有 danger=1800 高于手册 trip=700，
    保留它会让梯子倒挂；置空之后 700 先触发第 4 级，1800 那一档一行覆盖都没丢。
    """
    out: Dict[str, Optional[float]] = {}
    notes: List[str] = []

    # ── ① 逐级永不放宽 ──
    for our, hbk in zip(OUR_KEYS, HB_KEYS):
        e = existing.get(our)
        h = hb_row.get(hbk)
        e = None if e is None else float(e)
        h = None if h is None else float(h)
        if e is None and h is None:
            out[our] = None
        elif e is None:
            out[our] = h
            notes.append(f"{our}={h:g}　手册给了、我们原来没有")
        elif h is None:
            out[our] = e
            notes.append(f"{our}={e:g}　手册这一级写 '—'，保留既有值")
        else:
            out[our] = stricter(e, h, op)
            if out[our] != h:
                notes.append(f"{our}={out[our]:g}　★永不放宽★ 既有值比手册的 {h:g} 更严")
            elif out[our] != e:
                notes.append(f"{our}={h:g}　手册收紧（原 {e:g}）")
            else:
                notes.append(f"{our}={h:g}　两边一致")

    # ── ② 非单调的那一级置空 ──
    #   反复扫到稳定：置空一级之后，它左右两级才第一次成为相邻对。
    while True:
        idx = [i for i, k in enumerate(OUR_KEYS) if out[k] is not None]
        broke = False
        for a, b in zip(idx, idx[1:]):
            va, vb = out[OUR_KEYS[a]], out[OUR_KEYS[b]]
            assert va is not None and vb is not None
            if _looser_than(va, vb, op):
                notes.append(
                    f"{OUR_KEYS[a]}={va:g} 比 {OUR_KEYS[b]}={vb:g} 还松 → "
                    f"★置空★（这一级在 {point} 上没有独立阈值，越限由 "
                    f"{OUR_KEYS[b]} 抓）")
                out[OUR_KEYS[a]] = None
                broke = True
                break
        if not broke:
            return out, notes


# ── 装载与入口 ──────────────────────────────────────────────────────────────
def load(handbook_path: str = HANDBOOK_PATH,
         policy_path: str = POLICY_PATH) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with open(handbook_path, encoding="utf-8") as f:
        hb = json.load(f)
    with open(policy_path, encoding="utf-8") as f:
        policy = json.load(f)
    if hb.get("kind") != "handbook":
        raise HandbookError(
            f"{handbook_path} 的 kind={hb.get('kind')!r}，本模块只处理 kind=handbook")
    assert_ordinals(hb)
    return hb, policy


def fleet_voltage_kv(policy: Dict[str, Any]) -> float:
    """全网按哪个电压等级选档 —— ★策略，不是事实★，所以从 limit_policy 读。"""
    node = policy.get("handbook_adoption") or {}
    kv = node.get("fleet_voltage_kv")
    if kv is None:
        raise HandbookError(
            "custom_limit_policy.json 缺 handbook_adoption.fleet_voltage_kv。"
            "★本模块不内置这个数★ —— 「全网按哪一档判」是一次可被质疑的取值，"
            "必须显式写在策略文件里。")
    return float(kv)


def handbook_points(policy: Dict[str, Any]) -> List[str]:
    return list((policy.get("handbook_adoption") or {}).get("points") or [])


#: 我们四级名 → 手册四级名，用于把**内联** by_band 翻回手册的键名。
_OUR_TO_HB = dict(zip(("warn", "alarm", "danger", "trip"),
                      ("notice1", "notice2", "alarm", "trip")))


def band_table(policy: Dict[str, Any], hb: Dict[str, Any],
               point: str) -> Optional[List[Dict[str, Any]]]:
    """这个点位按电压等级怎么分档 —— ★来源写在 custom_limit_policy.json 里★。

    2026-08-14 之前，本模块直接伸手去 `hb["concentration"]["points"][p]["by_band"]`
    拿分档表。那样一来"用哪张分档表"这件事写死在代码里，而它**是策略**：
    现场要把某个电压档收紧，就得改 .py —— 于是原文、策略、代码三者纠缠。
    现在 policy 的 `own_limits.points.<pt>.by_band` 说了算，两种写法：

      · **引用**（默认）："dga-handbook-v2:concentration.points.c2h2.by_band"
        —— 格式与 `sources` 一致。★原文只读，我们不动它★，改版整份替换即可。
      · **内联数组**（生产手调）：[{max_kv, warn, alarm, danger, trip}, …]
        —— 现场要动某一档时改这里。键用**我们的**四级名，读的人不必再去
        记「手册的 alarm 是我们的 danger」那条错位（见 handbook_adoption 的说明）。

    返回 None = 这个点位不分档（ch4/c2h6/… 手册与国标都没有分档表），
    ★不是"没有阈值"★ —— 全网一个梯子，原样生效。
    """
    node = ((policy.get("own_limits") or {}).get("points") or {}).get(point) or {}
    spec = node.get("by_band")
    if spec is None:
        return None
    if isinstance(spec, list):
        # 内联：翻成手册的键名，好让下游 pick_band/merge_ladder 一视同仁
        out = []
        for row in spec:
            r = {"max_kv": row.get("max_kv")}
            for our, hbk in _OUR_TO_HB.items():
                if our in row:
                    r[hbk] = row[our]
            out.append(r)
        return out
    if not isinstance(spec, str) or ":" not in spec:
        raise HandbookError(
            f"own_limits.points.{point}.by_band 既不是数组也不是「文件名:路径」引用："
            f"{spec!r} —— ★本模块不猜★")
    fname, path = spec.split(":", 1)
    # 当前只挂了手册这一份原文；将来接国标原文时在这里按 fname 分发。
    if fname != os.path.splitext(os.path.basename(HANDBOOK_PATH))[0]:
        raise HandbookError(
            f"own_limits.points.{point}.by_band 引用了 {fname!r}，"
            f"而本模块只装载了 {os.path.basename(HANDBOOK_PATH)}")
    tbl = _deref(hb, path)
    if tbl is None:
        raise HandbookError(
            f"{spec} 指向的是 null —— 手册对 {point!r} **明确不给浓度阈值**"
            "（如 CO2：「无硬性浓度阈值」），不该给它配 by_band")
    if not isinstance(tbl, list):
        raise HandbookError(f"{spec} 指向的不是分档数组（实得 {type(tbl).__name__}）")
    return tbl


def strictest_kv(by_band: List[Dict[str, Any]]) -> float:
    """`unknown_voltage=strictest` 用：返回落进**最严那一档**的一个电压值。

    ★不猜电压★ 铭牌没填 voltage_kv 时，按更松的档判一台我们其实不了解的设备
    是漏报方向；取最严只会多报，而多报能被人否掉。
    手册的分档随电压升高而收紧，最严 = 最后一档（max_kv=null）。
    """
    last = by_band[-1]
    hi = last.get("max_kv")
    return float(hi) if hi is not None else float("inf")


def _deref(hb: Dict[str, Any], path: str) -> Any:
    """走 "a.b.c"。★找不到就报错，不返回 None★ —— None 会让这一级静默消失。"""
    node: Any = hb
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            raise HandbookError(f"手册里走不到路径 {path!r}（卡在 {part!r}）")
        node = node[part]
    return node


def resolve_scalars(existing: Dict[str, Any],
                    handbook_path: str = HANDBOOK_PATH,
                    policy_path: str = POLICY_PATH) -> Dict[str, Any]:
    """手册里不分档、只给一个数的判据（当前只有 CO/CO₂）。

    喂进指定的那一级，仍然走「永不放宽」与单调性扫描 —— 单独一条路径不代表
    单独一套规则，规则分叉才是后面对不上账的根。
    """
    hb, policy = load(handbook_path, policy_path)
    spec = ((policy.get("handbook_adoption") or {}).get("scalars") or {})
    out: Dict[str, Any] = {}
    for p, s in spec.items():
        if p.startswith("_"):
            continue
        ex = existing.get(p)
        if not isinstance(ex, dict) or not ex.get("op"):
            raise HandbookError(f"alert_limits 里没有 {p} 的 op —— ★本模块不猜方向★")
        lvl = s["level"]
        if lvl not in OUR_KEYS:
            raise HandbookError(f"scalars.{p}.level={lvl!r} 不是四级之一 {OUR_KEYS}")
        val = float(_deref(hb, s["path"]))
        # 造一行只填了对应级的「手册行」，其余级留空 → 复用同一套合并规则
        row = {HB_KEYS[OUR_KEYS.index(lvl)]: val}
        lad, notes = merge_ladder(ex, row, ex["op"], p)
        notes.insert(0, f"手册标量 {s['path']}={val:g} → 第 {OUR_KEYS.index(lvl)+1} 级（{lvl}）")
        out[p] = dict(lad, op=ex["op"], notes=notes)
    return out


def resolve(existing: Dict[str, Any],
            handbook_path: str = HANDBOOK_PATH,
            policy_path: str = POLICY_PATH) -> Dict[str, Any]:
    """既有 alert_limits → {point: {"warn":…, "alarm":…, "danger":…, "trip":…,
                                    "op":…, "notes":[…]}}

    只覆盖 `handbook_adoption.points` 列的点位；★op 一律沿用既有的★
    （`op_unchanged` 策略：方向写反的后果这个项目吃过 —— oil_level 的 LE 一翻，
    油位见底也不报警。手册全表是 >=，我们有几项是 >，差别只在恰好等于阈值
    那一个点上，测度为零，不值得为它动方向）。
    """
    return resolve_for_kv(existing, handbook_path=handbook_path, policy_path=policy_path)


#: ★"没传这个参数"必须与"传了 None"分开★
#: 前者 = 走全网口径（既有行为）；后者 = 铭牌没填电压，取最严档。
#: 用 `None` 同时表示两件事的话，`resolve_for_kv(base, None)` 会静默走成全网口径
#: —— 一台没填铭牌的设备就按 110kV 判了，而这正是要防的那种"缺字段就放宽"。
#: （第一版就是这么写的，实测当场露馅。）
_FLEET = object()


def resolve_for_kv(existing: Dict[str, Any],
                   voltage_kv: Any = _FLEET,
                   handbook_path: str = HANDBOOK_PATH,
                   policy_path: str = POLICY_PATH) -> Dict[str, Any]:
    """★按**一台设备**的电压等级解析★（2026-08-14）

    `voltage_kv` 的三种取值，语义各不相同，界面必须能分辨：
      · 具体数值 → 用它选档；
      · `None`   → **铭牌没填**：走 `unknown_voltage`（当前 strictest，取最严档），
        ★不猜★ —— 按更松的档判一台我们其实不了解的设备是漏报方向；
      · 不传（走 `resolve()`）→ 用 `handbook_adoption.fleet_voltage_kv`，
        即"全网一个口径"那条既有路径，保持向后兼容。

    ★分档只能让某台更严，不会更松★：选出的那一行仍要与 `own_limits` 的梯子
    走 `merge_ladder`（`never_relax` 逐级取严 + `ladder_monotonic` 把倒挂的置空）。
    所以 own_limits 是**底线**，by_band 是**在底线之上按电压收紧**。
    这条不是本函数的自觉，是 policy 里就写着的规则，这里只是执行。
    """
    hb, policy = load(handbook_path, policy_path)
    fleet = voltage_kv is _FLEET
    kv: Optional[float] = fleet_voltage_kv(policy) if fleet else (
        None if voltage_kv is None else float(voltage_kv))

    out: Dict[str, Any] = {}
    for p in handbook_points(policy):
        ex = existing.get(p)
        if not isinstance(ex, dict) or not ex.get("op"):
            raise HandbookError(
                f"alert_limits 里没有 {p} 的 op，无法合并 —— ★本模块不猜方向★")
        tbl = band_table(policy, hb, p)
        if tbl is None:
            raise HandbookError(
                f"own_limits.points.{p} 没有 by_band，却被列进 handbook_adoption.points"
                " —— ★分档表的出处必须写在策略里★（见 own_limits._by_band_doc）")
        use_kv, why = kv, ""
        if use_kv is None:
            mode = ((policy.get("unknown_voltage") or {}).get("mode") or "strictest")
            if mode != "strictest":
                raise HandbookError(f"unknown_voltage.mode={mode!r} 本模块只实现 strictest")
            use_kv = strictest_kv(tbl)
            why = "★铭牌没填 voltage_kv → 取最严档★（不猜；多报能被否掉，漏报没人知道）"
        row = pick_band(tbl, use_kv, p)
        lad, notes = merge_ladder(ex, row, ex["op"], p)
        hi = row.get("max_kv")
        band_txt = "无上限" if hi is None else f"{hi}kV 及以下"
        head = (f"全网按 {use_kv:g}kV 选档" if fleet
                else (why or f"按本台 {use_kv:g}kV 选档"))
        notes.insert(0, f"{head} → 分档表「{band_txt}」那一行")
        out[p] = dict(lad, op=ex["op"], notes=notes)
    return out
