#!/usr/bin/env python3
"""nameplate_gap_check.py — 铭牌缺项 → 首页红条，这条链的回归

═══════════════════════════════════════════════════════════════════════════
★为什么单独一个测试★
═══════════════════════════════════════════════════════════════════════════
`render_check` 只能测**当前这台机器上真实存在的**状态。而现网三台的
voltage_kv / 油量都填齐了，`nameplate_gap.ok` 恒为 true ——
首页那条红条**永远不会出现**，于是"红条该出现时会不会出现"这件事
在渲染测试里没有素材。而那正是它唯一的价值。

所以这里直接喂**构造的铭牌**给 `scope.nameplate_gap()`，把判定逻辑钉死；
render_check 那边负责"ok=false 时红条必须在、ok=true 时必须不在"的等价性。
两个测试各管一半，合起来才完整。

═══════════════════════════════════════════════════════════════════════════
★这条功能的全部要点：blocking 与 info 必须分开★
═══════════════════════════════════════════════════════════════════════════
缺 voltage_kv / 油量会**改变判级结果**；缺型号/厂家只影响台账显示。
混成一条红的话，值班员两天就会对这条红条脱敏 —— 与"单元长期停在 failed"
是同一个道理：★一个长期亮着的红灯等于没有红灯★。
所以下面几条断言，一半是在验"该红的要红"，另一半是在验"不该红的不许红"。
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from adv_edge_web.common.scope import (NAMEPLATE_FIELDS, NAMEPLATE_IMPACT,  # noqa: E402
                                       nameplate_gap)

_pass = _fail = 0


def chk(cond, msg):
    global _pass, _fail
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if cond:
        _pass += 1
    else:
        _fail += 1


def hdr(t):
    print("\n" + "─" * 74 + f"\n{t}\n" + "─" * 74)


def np(**kw):
    """构造一份 `_nameplate()` 形状的铭牌：未列出的字段一律 None（没填）。"""
    d = {k: kw.get(k) for k in NAMEPLATE_FIELDS}
    d["configured"] = any(v for v in d.values())
    return d


def main():
    print("=" * 74)
    print("铭牌缺项 → 首页红条")
    print("=" * 74)

    hdr("① 影响判级的三项，缺任意一项都必须 ok=false")
    for f in ("voltage_kv", "oil_mass_kg", "oil_density_kg_per_l"):
        full = {k: "x" for k in NAMEPLATE_FIELDS}
        full.pop(f)
        g = nameplate_gap(np(**full))
        blocking = [x["field"] for x in g["fields"] if x["severity"] == "blocking" and not x["present"]]
        chk(g["ok"] is False and blocking == [f],
            f"只缺 {f} → ok=False，红条恰好列它一项（实得 {blocking}）")

    hdr("② ★只影响台账显示的那几项，缺了不许报错★（红条脱敏是真实风险）")
    for f in ("model", "capacity_kva", "manufacturer", "made_on", "commissioned_on"):
        full = {k: "x" for k in NAMEPLATE_FIELDS}
        full.pop(f)
        g = nameplate_gap(np(**full))
        chk(g["ok"] is True,
            f"只缺 {f} → ok=True（它不参与任何判据，报红只会让人忽略红条）")

    hdr("③ 一项都没填")
    g = nameplate_gap(np())
    blocking = [x["field"] for x in g["fields"] if x["severity"] == "blocking" and not x["present"]]
    chk(g["ok"] is False and g["configured"] is False,
        f"全空 → ok=False 且 configured=False（界面要说「一项都没填」而不是「缺 3 项」）")
    chk(len(blocking) == 3, f"全空时红条列出全部 3 个影响判级的项（实得 {blocking}）")

    hdr("④ 填全 → 不报")
    g = nameplate_gap(np(**{k: "x" for k in NAMEPLATE_FIELDS}))
    chk(g["ok"] is True and g["configured"] is True, "填全 → ok=True")

    hdr("⑤ 结构：★永远返回全部字段★（契约要靠它才有素材核对）")
    g = nameplate_gap(np(voltage_kv="110"))
    chk([f["field"] for f in g["fields"]] == list(NAMEPLATE_FIELDS),
        "fields 逐项列出全部铭牌字段，顺序与 NAMEPLATE_FIELDS 一致")
    chk(all(f["why"] for f in g["fields"]),
        "★每一项都写明缺了会怎样★ 空的 why 等于让人自己猜这条要不要紧")
    chk(all(f["severity"] in ("blocking", "info") for f in g["fields"]),
        "severity 只有 blocking / info 两种")

    hdr("⑥ ★字段表与铭牌字段表必须同步★（加了字段忘了标 severity 就会默默算成 info）")
    chk(set(NAMEPLATE_IMPACT) == set(NAMEPLATE_FIELDS),
        f"NAMEPLATE_IMPACT 覆盖了全部 {len(NAMEPLATE_FIELDS)} 个铭牌字段"
        f"（差集 {set(NAMEPLATE_FIELDS) ^ set(NAMEPLATE_IMPACT)}）"
        " —— 漏标的字段会被当成 info，缺了也不报，而它可能正是影响判据的那个")

    print("\n" + "=" * 74)
    print(f"通过 {_pass} / 失败 {_fail}")
    print("=" * 74)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
