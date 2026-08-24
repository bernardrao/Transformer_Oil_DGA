#!/usr/bin/env python3
"""
contract_check.py — 校验真实 API 确实返回 contract.py 声明的字段。

★这是 render_check 抓不到的那一半★
render_check 验的是"页面渲染出来了"；本文件验的是"字段名对得上"。
字段名错了页面照样渲染，只是显示 `—` —— 和"这台没数据"长得一模一样。

跑法（需 center_web 在 15690 上运行）：
    python3 center_web/test/contract_check.py
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from center_web.contract import CONTRACT                      # noqa: E402

BASE = os.environ.get("CENTER_WEB_URL", "http://localhost:15690")
COMPANY = os.environ.get("CENTER_TEST_COMPANY", "DEMO-A")

fails = []


def _get(path, params):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.load(r)


def _type_ok(val, decl):
    if decl == "any":
        return True
    optional = decl.endswith("?")
    base = decl.rstrip("?")
    if val is None:
        return optional
    if base == "str":
        return isinstance(val, str)
    if base == "num":
        return isinstance(val, (int, float)) and not isinstance(val, bool)
    return True


def _check(where, actual, decl):
    """decl 是 dict / list / 类型串。只检查**声明过的**字段，多出来的字段不算错
       （后端加字段是向后兼容的），但少字段或类型不符必须报。"""
    if isinstance(decl, list):
        if not isinstance(actual, list):
            fails.append(f"{where}: 期望数组，实际 {type(actual).__name__}")
            return
        if not actual:
            fails.append(f"{where}: 数组为空，无法校验字段（造点数据再跑）")
            return
        _check(f"{where}[0]", actual[0], decl[0])
        return

    if isinstance(decl, dict):
        if not isinstance(actual, dict):
            fails.append(f"{where}: 期望对象，实际 {type(actual).__name__}")
            return
        for k, d in decl.items():
            if k not in actual:
                near = [a for a in actual if a.startswith(k[:4])]
                hint = f"（实际有相近的: {near}）" if near else f"（实际字段: {sorted(actual)}）"
                fails.append(f"{where}.{k}: ★字段缺失★{hint}")
                continue
            _check(f"{where}.{k}", actual[k], d)
        return

    if not _type_ok(actual, decl):
        fails.append(f"{where}: 期望 {decl}，实际 {type(actual).__name__}={actual!r}")


def main():
    try:
        _get("/api/health", None)
    except Exception as e:
        print(f"✗ center_web 未在 {BASE} 运行：{e}")
        return 2

    for name, spec in CONTRACT.items():
        path = spec["path"].format(company=COMPANY, station="ST-01", transformer="T2")
        params = dict(spec.get("params") or {})
        if spec.get("scoped"):
            params["company"] = COMPANY
        try:
            body = _get(path, params)
        except urllib.error.HTTPError as e:
            fails.append(f"{name}: HTTP {e.code} —— {e.read().decode('utf-8', 'replace')[:150]}")
            continue
        except Exception as e:
            fails.append(f"{name}: 请求失败 {e}")
            continue
        _check(name, body, spec["shape"])

    # ★额外一条红线★：带作用域的端点，不带 company 必须 400，不能默默不过滤
    for name, spec in CONTRACT.items():
        if not spec.get("scoped"):
            continue
        path = spec["path"].format(company=COMPANY, station="ST-01", transformer="T2")
        try:
            _get(path, spec.get("params"))
            fails.append(f"{name}: ★不带 company 竟然成功了★ —— 作用域形同虚设")
        except urllib.error.HTTPError as e:
            if e.code != 400:
                fails.append(f"{name}: 不带 company 应返回 400，实际 {e.code}")
        except Exception as e:
            fails.append(f"{name}: 作用域校验请求异常 {e}")

    if fails:
        print(f"✗ contract_check 失败 {len(fails)} 项:")
        for f in fails:
            print("  " + f)
        return 1
    print(f"✓ contract_check 全部通过（{len(CONTRACT)} 个端点，字段与 contract.py 一致；"
          f"{sum(1 for s in CONTRACT.values() if s.get('scoped'))} 个端点的作用域 400 已验证）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
