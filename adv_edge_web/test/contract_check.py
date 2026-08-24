#!/usr/bin/env python3
"""
contract_check.py — 校验真实 API 确实返回 contract.py 声明的字段。

★这是 render_check 抓不到的那一半★
render_check 验的是"页面渲染出来了"；本文件验的是"字段名对得上"。
字段名错了页面照样渲染，只是显示 `—` —— 和"这台没数据"长得一模一样。

跑法（需 adv_edge_web 在 15681 上运行）：
    python3 adv_edge_web/test/contract_check.py
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from adv_edge_web.contract import CONTRACT                      # noqa: E402

BASE = os.environ.get("ADV_EDGE_URL", "http://localhost:15681")
# 留空 = 用后端的默认设备（本机第一台）。边缘不像中心那样必须显式给作用域。
DEVICE = os.environ.get("ADV_EDGE_TEST_DEVICE", "")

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
    # ★bool 要单独声明，不能混进 num★ —— available:false 与 available:0
    # 在 JSON 里是两个类型，前端 `if (!d.available)` 都为真所以看不出来，
    # 但 `d.available === false` 就会漏判。契约层的意义正在于钉死这种差别。
    if base == "bool":
        return isinstance(val, bool)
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
        print(f"✗ adv_edge_web 未在 {BASE} 运行：{e}")
        return 2

    for name, spec in CONTRACT.items():
        path = spec["path"]
        params = dict(spec.get("params") or {})
        if spec.get("scoped") and DEVICE:
            params["device"] = DEVICE
        try:
            body = _get(path, params)
        except urllib.error.HTTPError as e:
            fails.append(f"{name}: HTTP {e.code} —— {e.read().decode('utf-8', 'replace')[:150]}")
            continue
        except Exception as e:
            fails.append(f"{name}: 请求失败 {e}")
            continue
        _check(name, body, spec["shape"])

    # ★额外一条红线★：作用域纪律。
    # 与 center_web 不同 —— 中心不带 company 必须 400（多租户接缝，缺了就串数据）；
    # 边缘盒子只有本机那几台，不带 device 时**默认第一台**是合理的。
    # 边缘要守的是另一半：**给了一个本机没有的 device，必须 400**。
    # 不守这条，打错一个字母会静默显示成第一台的数据 —— 看起来完全正常。
    for name, spec in CONTRACT.items():
        if not spec.get("scoped"):
            continue
        try:
            _get(spec["path"], {"device": "__no_such_device__"})
            fails.append(f"{name}: ★未知 device 竟然成功了★ —— 作用域形同虚设")
        except urllib.error.HTTPError as e:
            if e.code != 400:
                fails.append(f"{name}: 未知 device 应返回 400，实际 {e.code}")
        except Exception as e:
            fails.append(f"{name}: 作用域校验请求异常 {e}")

    # ★第三条红线★：未接入的子系统必须**声明式**不可用，不能是空数组。
    # 空数组会把「未接入」「已接入但断链」「后端挂了」渲染成同一个样子。
    for name in ("pd", "vib", "load"):
        try:
            body = _get(CONTRACT[name]["path"], None)
        except Exception as e:
            fails.append(f"{name}: 请求失败 {e}")
            continue
        if body.get("available") is not False:
            fails.append(f"{name}: available 应为 false（当前 {body.get('available')!r}）——"
                         f" 若子系统已接入，这是一次**显式的契约变更**，请同时改 contract.py")
        if not body.get("reason"):
            fails.append(f"{name}: ★缺少 reason★ 界面要渲染这句话，不能只显示空表")

    if fails:
        print(f"✗ contract_check 失败 {len(fails)} 项:")
        for f in fails:
            print("  " + f)
        return 1
    print(f"✓ contract_check 全部通过（{len(CONTRACT)} 个端点，字段与 contract.py 一致；"
          f"{sum(1 for s in CONTRACT.values() if s.get('scoped'))} 个端点的未知 device 400 已验证；"
          f"pd/vib/load 的声明式不可用已验证）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
