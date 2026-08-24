#!/usr/bin/env python3
"""gen_alert_limits.py — 一处改，三处同步。

═══════════════════════════════════════════════════════════════════════════
唯一编辑入口
═══════════════════════════════════════════════════════════════════════════
    standards/custom_limit_policy.json  的 `own_limits` 块
        ∘ standards/source/dga-handbook-v2.json（仅 handbook_adoption.points）
        = 生效阈值
              │
              ├─→ edge_collector/include/alert_limits.gen.h    编译期默认
              ├─→ edge_collector/config/stack.json 的 alert_limits 块
              └─→ edge_web/www/assets/alert_limits.gen.js      基础版 HMI 梯子

run/stack.json 由 scripts/setup_run.sh 从模板拷过去（那条链早就有）。

═══════════════════════════════════════════════════════════════════════════
为什么非生成不可
═══════════════════════════════════════════════════════════════════════════
这四份此前各写各的，靠 `test_threshold_consistency.py` **事后**对账。
它确实抓到过漂移（2026-08-06 一天内两次，2026-08-11 又一次），但事后意味着
中间那段时间现网真的在按两套数判 —— 而漂移的表现是「采集器判了告警、
屏幕上画成绿色」，是漏报，不报错。

★生成物一律带 DO-NOT-EDIT 头★ 手改会被下一次构建覆盖。
对账测试不删，改成"生成物是否最新"：它现在守的是"有没有人绕过生成器"。
"""
import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from standards import handbook as HB                    # noqa: E402

POLICY = os.path.join(_ROOT, "standards", "custom_limit_policy.json")
OUT_H = os.path.join(_ROOT, "edge_collector", "include", "alert_limits.gen.h")
OUT_JS = os.path.join(_ROOT, "edge_web", "www", "assets", "alert_limits.gen.js")
OUT_STACK = os.path.join(_ROOT, "edge_collector", "config", "stack.json")

LEVELS = HB.OUR_KEYS                                    # warn / alarm / danger / trip
BANNER = "本文件由 scripts/gen_alert_limits.py 生成，★不要手改★。"
SOURCE = "改阈值请改 standards/custom_limit_policy.json 的 own_limits，然后重新构建。"

#: C++ 里 AlertOp 的拼法。★别在这里兜底成 GT★ —— 不认识的方向必须炸。
CPP_OP = {">": "GT", ">=": "GE", "<=": "LE"}


class GenError(RuntimeError):
    """生成失败一律抛，绝不"写一半"或"用默认值填上"。"""


# ── 合并 ────────────────────────────────────────────────────────────────────
def effective(policy):
    """own_limits ∘ 手册 → {point: {warn,alarm,danger,trip,op,_why,_notes}}"""
    own = (policy.get("own_limits") or {}).get("points")
    if not own:
        raise GenError("custom_limit_policy.json 缺 own_limits.points —— "
                       "★本脚本里不内置任何阈值数字★，缺了就该失败而不是编一个")

    base = {p: {k: v.get(k) for k in LEVELS} | {"op": v["op"]}
            for p, v in own.items() if not p.startswith("_")}

    merged = dict(HB.resolve(base))                     # 手册覆盖的浓度点位
    merged.update(HB.resolve_scalars(base))             # 手册的单值判据（CO/CO2）

    out = {}
    for p, v in own.items():
        if p.startswith("_"):
            continue
        m = merged.get(p)
        row = {k: (m[k] if m else v.get(k)) for k in LEVELS}
        row["op"] = v["op"]
        row["_why"] = v.get("_why", "")
        row["_notes"] = (m or {}).get("notes", [])
        # 单调性：合并规则保证它成立；不成立说明 own_limits 自己就写反了
        seq = [row[k] for k in LEVELS if row[k] is not None]
        for a, b in zip(seq, seq[1:]):
            if HB.stricter(a, b, row["op"]) != a or a == b:
                raise GenError(
                    f"{p} 的梯子不单调：{seq}（op {row['op']}）—— "
                    "★写反 = 静默降级★，低一级的阈值先命中，高一级永远到不了")
        out[p] = row
    return out


def scalars(policy):
    s = (policy.get("own_limits") or {}).get("scalars") or {}
    return {k: v for k, v in s.items() if not k.startswith("_")}


# ── 各消费者的写法 ──────────────────────────────────────────────────────────
def _num_cpp(v):
    return "kNoLevel" if v is None else f"{v:g}"


def render_h(eff, sca):
    L = [f"// {BANNER}", f"// {SOURCE}",
         "// ★这个头文件被 alert_codes.h 在 struct AlertLimits 内部 include★",
         "//   每行一个成员定义；顺序无关（是具名成员，不是位置化初始化）。",
         "//   未标定的级是 kNoLevel(NaN)，不是 0 —— 0 在 GT 方向恒成立 = 永远最高级。",
         ""]
    for p in sorted(eff):
        v = eff[p]
        if v["_why"]:
            for line in _wrap(v["_why"], 74):
                L.append(f"    // {line}")
        for n in v["_notes"]:
            for line in _wrap("手册合并：" + n, 74):
                L.append(f"    //   {line}")
        args = ", ".join([_num_cpp(v["warn"]), _num_cpp(v["alarm"]),
                          f"AlertOp::{CPP_OP[v['op']]}",
                          _num_cpp(v["danger"]), _num_cpp(v["trip"])])
        L.append(f"    AlertRule {p:<14}{{ {args} }};")
        L.append("")
    for k, val in sorted(sca.items()):
        L.append(f"    double {k} = {val:g};")
    return "\n".join(L) + "\n"


def _num_js(v):
    return "null" if v is None else f"{v:g}"


def render_js(eff, sca):
    L = [f"/* {BANNER}", f"   {SOURCE}", "",
         "   dga.js 从 ALERT_LIMITS_GEN 取数字，标题/单位仍写在 dga.js 里 ——",
         "   ★数字是生成的，措辞是人写的★，两者混在一起就没法只同步前者。",
         "   v[i] 对应电平 i+1；null = 该级未标定，severityOf 必须跳过它",
         "   （`v >= null` 在 JS 里是 `v >= 0`，恒成立，会把每一项都染成\"注意\"）。 */",
         "const ALERT_LIMITS_GEN = {"]
    for p in sorted(eff):
        v = eff[p]
        arr = ", ".join(_num_js(v[k]) for k in LEVELS)
        L.append(f"  {p}: {{ op: '{v['op']}', v: [{arr}] }},")
    L.append("};")
    for k, val in sorted(sca.items()):
        L.append(f"const {k.upper()} = {val:g};")
    return "\n".join(L) + "\n"


def per_device(policy, devices, eff):
    """每台按自己铭牌的 voltage_kv 展开 → `devices[].alert_limits` 稀疏覆盖。

    ★只写与全局**真正不同**的点位★（C++ 侧 `alert_overrides` 就是这个语义）。
    全写一遍的话，改一次全局阈值要同步 N 份拷贝，漏一份就是那台悄悄用着旧值。
    所以：相同 → 不写，读的人按"跟随全局"理解，这是一句真话，不是省略。

    ★没填 voltage_kv 的台走 strictest（最严档），不猜★ —— 见 handbook.resolve_for_kv。
    今天现网三台都是 110kV，与 fleet_voltage_kv 同档，所以**每台都是空覆盖**：
    这次改的是结构，一个数都不会变。
    """
    own = {p: {k: v.get(k) for k in LEVELS} | {"op": v["op"]}
           for p, v in (policy["own_limits"]["points"]).items() if not p.startswith("_")}
    out = {}
    for dev in devices:
        kv_raw = ((dev.get("nameplate") or {}).get("voltage_kv") or "").strip()
        kv = float(kv_raw) if kv_raw else None
        lad = HB.resolve_for_kv(own, kv)
        ov = {}
        for p, row in lad.items():
            mine = {k: row[k] for k in LEVELS} | {"op": row["op"]}
            base = {k: eff[p][k] for k in LEVELS} | {"op": eff[p]["op"]}
            if mine != base:
                ov[p] = mine
        out[dev.get("id", "")] = {k: ov[k] for k in sorted(ov)}
    return out


def patch_stack(path, eff, sca, policy):
    """只改 alert_limits 与 devices[].alert_limits，其余原样保留。

    ★不整份重写★ —— stack.json 里有现场台账（铭牌、点表），生成器碰它就是
    拿构建产物覆盖运维数据。
    """
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    blk = {}
    for p, v in eff.items():
        blk[p] = {k: v[k] for k in LEVELS} | {"op": v["op"]}
    blk.update(sca)
    d["alert_limits"] = {k: blk[k] for k in sorted(blk)}

    # ★按台覆盖也是生成物★ 手改会被下次构建覆盖，与全局那一块同理。
    ovs = per_device(policy, d.get("devices") or [], eff)
    for dev in d.get("devices") or []:
        ov = ovs.get(dev.get("id", "")) or {}
        if ov:
            dev["alert_limits"] = ov
        else:
            # ★空覆盖必须**删键**，不是写 {}★ C++ 侧序列化对空 map 就是不写键，
            # 留一个 {} 会让 --check 的逐字比对永远不一致（文件里有、生成的没有）。
            dev.pop("alert_limits", None)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=4)
        f.write("\n")


def _wrap(text, width):
    out, cur = [], ""
    for tok in text.split():
        w = sum(2 if ord(c) > 0x2E80 else 1 for c in tok)
        cw = sum(2 if ord(c) > 0x2E80 else 1 for c in cur)
        if cur and cw + w + 1 > width:
            out.append(cur); cur = tok
        else:
            cur = f"{cur} {tok}".strip()
    if cur:
        out.append(cur)
    return out or [""]


# ── 入口 ────────────────────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true",
                    help="只校验生成物是否最新，不写；不一致时退出码 1")
    a = ap.parse_args()

    with open(POLICY, encoding="utf-8") as f:
        policy = json.load(f)
    eff = effective(policy)
    sca = scalars(policy)

    want = {OUT_H: render_h(eff, sca), OUT_JS: render_js(eff, sca)}

    if a.check:
        stale = [p for p, t in want.items()
                 if not os.path.exists(p) or open(p, encoding="utf-8").read() != t]
        sj = json.load(open(OUT_STACK, encoding="utf-8"))
        cur = sj.get("alert_limits")
        blk = {p: {k: eff[p][k] for k in LEVELS} | {"op": eff[p]["op"]} for p in eff}
        blk.update(sca)
        if cur != {k: blk[k] for k in sorted(blk)}:
            stale.append(OUT_STACK)
        # ★按台覆盖也要查★ 只查全局那一块的话，某台的分档结果与铭牌脱节
        # （改了 voltage_kv 没重跑生成器）不会被发现 —— 而那正是它存在的理由。
        else:
            want_ov = per_device(policy, sj.get("devices") or [], eff)
            for dev in sj.get("devices") or []:
                if (dev.get("alert_limits") or {}) != (want_ov.get(dev.get("id", "")) or {}):
                    stale.append(OUT_STACK)
                    break
        if stale:
            print("✗ 生成物不是最新的：")
            for p in stale:
                print("   ", os.path.relpath(p, _ROOT))
            print("  跑一次 scripts/gen_alert_limits.py（或重新 cmake 构建）")
            return 1
        print(f"✓ 生成物与 custom_limit_policy.json 一致（{len(eff)} 个点位 × 4 级）")
        return 0

    for p, t in want.items():
        with open(p, "w", encoding="utf-8") as f:
            f.write(t)
    patch_stack(OUT_STACK, eff, sca, policy)
    print(f"✓ 已生成 {len(eff)} 个点位 × 4 级 →")
    for p in list(want) + [OUT_STACK]:
        print("   ", os.path.relpath(p, _ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
