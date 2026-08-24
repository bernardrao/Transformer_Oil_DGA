#!/usr/bin/env python3
"""
gen_types.py — 由 contract.py 生成前端 TypeScript 类型。

★前端不许自己手写字段名★ —— 手写的 interface 只是"我以为后端长这样"，
写错了 TypeScript 编译照过，页面静默显示 `—`（就是 warn_only 那个 bug）。
从契约生成，前端就不可能写出后端没有的字段。

    python3 adv_edge_web/gen_types.py            # 写入 frontend/src/lib/types.gen.ts
    python3 adv_edge_web/gen_types.py --check    # 只校验是否与契约一致（CI 用）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from adv_edge_web.contract import CONTRACT                       # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "frontend", "src", "lib", "types.gen.ts")

_TS = {"str": "string", "str?": "string | null",
       "num": "number", "num?": "number | null",
       # ★bool 与 num 必须分开★ available:false 与 available:0 是两个类型；
       # 前端 `if (!d.available)` 对两者都为真，看不出差别，但 `=== false` 会漏判。
       "bool": "boolean", "bool?": "boolean | null",
       "any": "unknown"}


def _iface(shape, indent="  ", owner="", extra=None):
    """extra 用于把嵌套的数组元素提升成**具名**类型。
       ★为什么要具名★：页面里 el-table 的插槽需要一个能标注的行类型，
       内联 Array<{...}> 标不上，TypeScript 就退化成 any —— 那类型层就白做了。"""
    lines = []
    for k, d in shape.items():
        if isinstance(d, dict):
            inner = _iface(d, indent + "  ", owner, extra)
            lines.append(f"{indent}{k}: {{\n{inner}\n{indent}}};")
        elif isinstance(d, list):
            row_name = f"{owner}{_name(k)}"          # 例：TransformersRow
            if extra is not None:
                extra.append(f"export interface {row_name} {{\n{_iface(d[0], '  ', row_name, extra)}\n}}")
            lines.append(f"{indent}{k}: {row_name}[];")
        else:
            lines.append(f"{indent}{k}: {_TS[d]};")
    return "\n".join(lines)


def _name(n):
    return "".join(p.capitalize() for p in n.split("_"))


def render():
    out = [
        "/* types.gen.ts — ★自动生成，不要手改★",
        " *",
        " * 由 adv_edge_web/contract.py 生成：python3 adv_edge_web/gen_types.py",
        " * 字段名的唯一真源在契约里；改后端字段 → 改 contract.py → 重新生成 →",
        " * 前端编译不过 = 提醒你改前端。手写类型防不住前后端契约漂移。",
        " */",
        "",
    ]
    for name, spec in CONTRACT.items():
        tn = _name(name)
        shape = spec["shape"]
        extra = []
        if isinstance(shape, list):
            out.append(f"export interface {tn}Item {{\n{_iface(shape[0], '  ', tn + 'Item', extra)}\n}}")
            out.extend(extra)
            out.append(f"export type {tn} = {tn}Item[];")
        else:
            body = _iface(shape, "  ", tn, extra)
            out.extend(extra)
            out.append(f"export interface {tn} {{\n{body}\n}}")
        out.append("")
    return "\n".join(out)


def main():
    text = render()
    if "--check" in sys.argv:
        if not os.path.exists(OUT) or open(OUT, encoding="utf-8").read() != text:
            print("✗ types.gen.ts 与 contract.py 不一致，请跑 python3 adv_edge_web/gen_types.py")
            return 1
        print("✓ types.gen.ts 与 contract.py 一致")
        return 0
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"✓ 已生成 {os.path.relpath(OUT)}（{len(CONTRACT)} 个端点）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
