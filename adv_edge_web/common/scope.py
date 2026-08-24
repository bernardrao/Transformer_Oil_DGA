"""作用域 —— 边缘版。

★这是与 center_web 差异最大的一块，别照抄★

中心侧的作用域是 `company`（多租户的接缝，缺了就是跨公司串数据）。
边缘盒子上只有一个公司、一个站，`company` 没有意义。
边缘的对应物是**选哪一台变压器** —— 一个盒子挂 1..N 台，
参考界面底部铭牌栏显示的就是"当前这一台"。

但**纪律照搬**：作用域缺失/不认识，一律 400，
★不是"那就不过滤"★ —— 不过滤在单台盒子上看起来完全正常（就一台嘛），
等现场一个盒子挂了三台，页面就会把三台的数据混在一起显示，而且不会报错。
"""

import json
import os
from typing import Any, Dict, List, Tuple

from flask import request

from .db import QueryError, run

# 采集器配置：device_id → (公司,站,变压器) 的**唯一权威映射**。
# `cache_ring` 只有 device_id，`readings`/`diagnosis`/`review_event` 只有三级身份，
# 两边没有公共列 —— 靠时间接近度去拼不可靠（同一秒可能多台），所以直接读配置。
# ★只读★，与 edge_web 读配置是同一个先例；本进程绝不写配置。
CONFIG_PATH = os.environ.get(
    "ADV_EDGE_CONFIG", "/projects/91_transformer_algorithm/run/stack.json")


def _cfg() -> Dict[str, Any]:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # noqa: BLE001
        raise QueryError(f"读取采集器配置失败：{CONFIG_PATH}：{e}") from e


def alert_limits(device: str = "") -> Dict[str, Any]:
    """**这一台**用的那套报警阈值。★与采集器读同一份配置★

    界面给柱子上色要用它（掩码是按类别编的，判不出是哪一种气体越限，
    见 common/alerts.py 顶部）。★只读★，改阈值一律在配置里改、重启采集器，
    不许界面这边另存一份 —— 两份阈值就是两套报警口径。

    ★2026-08-14：从"全局那一份"改成"全局 ∘ 本台覆盖"★
    `devices[].alert_limits` 是按该台铭牌电压分档展开的稀疏覆盖
    （生成器见 scripts/gen_alert_limits.py，采集器侧同名字段见 config.h）。
    此前本函数只返回全局那一份 —— 一台按 220kV 收紧过的机器，
    **采集器判了告警而柱子是绿的**：漏报，而且 `cross_check()` 会报口径不一致
    却没人知道该信哪一边。合并规则与 C++ 侧逐字相同：整条规则替换，不逐级合并
    （覆盖里就是一条完整的四级梯子，逐级合并会造出配置里根本没有的第三种梯子）。

    `device` 省略时返回全局那一份 —— 只有"还没确定是哪一台"的场合才该这么用。
    """
    cfg = _cfg()
    lim = cfg.get("alert_limits", {})
    # c2h2_detect 是个标量阈（检出标记），不是 {warn,alarm,op} 规则，剔掉
    out = {k: v for k, v in lim.items() if isinstance(v, dict)}
    if not device:
        return out
    dev_id = strip_prefix(device, cfg.get("mqtt", {}).get("topic_prefix", ""))
    for d in cfg.get("devices", []):
        if d.get("id") == dev_id:
            for k, v in (d.get("alert_limits") or {}).items():
                if isinstance(v, dict):
                    out[k] = v          # ★整条替换★，与 C++ 侧同一语义
            break
    return out


def strip_prefix(device: str, prefix: str) -> str:
    """'substation/st01/dga_tx1' + prefix 'substation/st01' → 'dga_tx1'。

    ★环里的 device_id 带 MQTT topic 前缀，配置里的 id 不带★
    不剥前缀就永远匹配不上，表现是铭牌栏整片显示"—"，而且**不会报错** ——
    与"台账数据我们没有"（真实情况）长得一模一样，正好会被当成已知缺口放过去。
    与 center_sink/ingest/history_consumer.py::strip_prefix 同一处理。
    """
    if prefix and device.startswith(prefix + "/"):
        return device[len(prefix) + 1:]
    return device


#: 铭牌/台账字段，与 edge_collector/include/config.h::NameplateInfo 一一对应。
#: ★改这里必须同时改那边★ 少一个的表现是：现场在配置里填了，界面永远不显示，
#: 而"界面不显示台账"恰好是本系统的**已知状态**，会被当成正常放过去。
NAMEPLATE_FIELDS = ("model", "capacity_kva", "manufacturer",
                    "made_on", "commissioned_on", "voltage_kv",
                    # ★这两项不只是台账★ DL/T 722 的绝对产气速率
                    # γa=(Ci₂−Ci₁)/Δt × m/ρ 靠它们算，缺了那条判据整条不判
                    "oil_mass_kg", "oil_density_kg_per_l")


def _nameplate(d: Dict[str, Any]) -> Dict[str, Any]:
    """配置里的铭牌块 → 界面用的结构。

    ★空串一律翻成 None★ 采集器侧统一用空串表示"没填"（C++ 没有 null 字符串），
    到了这里必须还原成 JSON null —— 界面对 null 显示"—"，对空串会显示成
    一个**看起来填过的空格**，两者在屏幕上分不出来。

    `configured` = 五项里至少填了一项。为什么需要它：
    全空时界面要明说"铭牌未配置"，而不是排出五个"—"。五个"—"与
    "填了但缺某几项"长得一模一样，于是"配置漏填了"就伪装成"这台确实没台账"。
    """
    n = d.get("nameplate") or {}
    vals = {k: (n.get(k) or None) for k in NAMEPLATE_FIELDS}
    return {"configured": any(v is not None for v in vals.values()), **vals}


#: ★铭牌缺项 → 判据受什么影响★（2026-08-14，用户："没填铭牌，在首页直接报错误"）
#:
#: 分成两档，★这个区分是这条功能的全部要点★：
#:   blocking  缺了会**改变判级结果**   → 首页红条，值班员必须知道
#:   info      缺了只是台账不全         → 不进红条
#: 混成一条红的后果是值班员对它脱敏 —— 与"单元长期停在 failed"是同一个道理：
#: ★一个长期亮着的红灯等于没有红灯★。所以只有真影响判据的才配红。
#:
#: 每条都写明**具体后果与方向**，不写"请填写铭牌"这种没有信息量的话：
#: 看的人要能判断"这条现在有多急"。
NAMEPLATE_IMPACT = {
    "voltage_kv": (
        "blocking",
        "缺电压等级 → 阈值按★最严档★判（standards 的 unknown_voltage=strictest）。"
        "方向是安全的（多报不漏报），但这一台会比同类多报，久了会被当成噪声忽略。"),
    "oil_mass_kg": (
        "blocking",
        "缺总油量 → ★绝对产气速率整条判不了★（DL/T 722 的 γa 靠油体积换算）。"
        "页面显示「不可判」，★那不是「合格」★。"),
    "oil_density_kg_per_l": (
        "blocking",
        "缺油密度 → 同上，绝对产气速率算不出体积。"),
    "model": ("info", "型号只影响台账显示，不参与任何判据。"),
    "capacity_kva": ("info", "额定容量只影响台账显示，不参与任何判据。"),
    "manufacturer": ("info", "厂家只影响台账显示。"),
    "made_on": ("info", "出厂日期只影响台账显示。"),
    "commissioned_on": ("info", "投运日期只影响台账显示（★将来接试验观察期系数时会变成 blocking★）。"),
}


def nameplate_gap(np: Dict[str, Any]) -> Dict[str, Any]:
    """铭牌每一项：填了没有、缺了挡住什么。入参是 `_nameplate()` 的产物。

    ★返回**全部**字段，不只返回缺的那几项★
    一开始写成"只列缺项 + blocking/info 两个数组"，被契约校验挡了回来：
    台账填全的机器上两个数组都是空的，契约就**没有素材核对字段名** ——
    而"所有设备台账都填全了"恰恰是我们希望的生产状态。
    改成"每一项都列出来 + present 标志"之后：
      · 契约永远有素材，字段名漂了当场就能发现；
      · 载荷从"变长的异常清单"变成"一份稳定的完整描述"，
        界面想做成勾选清单也够用；
      · `ok` 仍然一眼可读 —— 没有任何 blocking 项缺失。

    `configured=False`（一项都没填）单独标出来：那台机器屏幕上每个台账格子
    都是"—"，与"填了但缺某几项"必须分得开。
    """
    fields = []
    for k in NAMEPLATE_FIELDS:
        sev, why = NAMEPLATE_IMPACT.get(k, ("info", ""))
        fields.append({"field": k, "present": bool(np.get(k)),
                       "severity": sev, "why": why})
    return {
        "ok": not any(f["severity"] == "blocking" and not f["present"] for f in fields),
        "configured": bool(np.get("configured")),
        "fields": fields,
    }


def devmap() -> Dict[str, Dict[str, Any]]:
    """device_id（**已剥前缀**）→ 三级身份 + 铭牌。"""
    cfg = _cfg()
    return {d.get("id", ""): {"company_id": d.get("company_id"),
                              "station_id": d.get("station_id"),
                              "transformer_id": d.get("transformer_id"),
                              "protocol": d.get("protocol"),
                              "nameplate": _nameplate(d)}
            for d in cfg.get("devices", [])}


def topic_prefix() -> str:
    return _cfg().get("mqtt", {}).get("topic_prefix", "")


def transformer_of(device: str) -> str:
    """device_id → transformer_id。

    ★这一步不能省★ `diagnosis` / `review_event` 是按三级身份存的，而作用域参数
    是 device_id。不换算就只能不过滤，于是首页会把**别的变压器**的诊断结论和
    工单数显示在这一台上 —— 实测 T1 本来 0 张工单，未过滤时显示 2 张（T2/T3 的），
    结论也是 T3 的。这条正好压在召回链路上：
      · "工单优先于结论"在工单不是本台的时候毫无意义；
      · T3 的"需复检"显示在 T1 页上 = T3 漏报 + T1 误报。
    """
    tx = devmap().get(strip_prefix(device, topic_prefix()), {}).get("transformer_id")
    if not tx:
        # ★不要退化成"那就不过滤"★ —— 那正是上面这个 bug 的成因
        raise QueryError(f"配置里找不到 {device} 的 transformer_id，无法按台过滤")
    return tx


def identity_of(device: str) -> Tuple[str, str, str]:
    """device_id → (company_id, station_id, transformer_id) 三元组。

    `edge_diagnose` 那边所有按台的查询（readings / gas_baseline / diagnosis）
    收的都是这个三元组，所以要调它的判据函数就得先换算过去。
    ★三项缺一不可★：readings 的主键是三级身份，只给 transformer_id 会在
    多站点的盒子上跨站取到同名变压器 —— 与 transformer_of() 里记的
    "别台的结论显示在这一台上"是同一族错误，只是错得更隐蔽。
    """
    d = devmap().get(strip_prefix(device, topic_prefix()))
    if not d:
        raise QueryError(f"配置里找不到设备 {device}")
    ident = (d.get("company_id"), d.get("station_id"), d.get("transformer_id"))
    if not all(ident):
        # ★不要用空串补齐★ —— 空串会真的去匹配 company_id='' 的行（一行都没有），
        # 表现是"这台什么诊断都没有"，看起来和"一切正常"一模一样。
        raise QueryError(f"{device} 的三级身份不全：{ident}")
    return ident  # type: ignore[return-value]


def devices() -> List[Dict[str, str]]:
    """本机挂了哪几台。★从环里取，不硬编码★

    只看最新的一小段（LIMIT 上界），够覆盖所有在线设备一轮上报。
    整环 `SELECT DISTINCT device_id` 是 300 万行扫描，禁止。
    """
    rows = run(
        "SELECT DISTINCT device_id FROM ("
        "  SELECT device_id FROM cache_ring ORDER BY seq DESC LIMIT 5000"
        ") ORDER BY device_id"
    )
    return [{"device_id": r["device_id"]} for r in rows]


def scope_device() -> str:
    """取 ?device=，缺省用本机第一台；不认识的直接 400。"""
    known = [d["device_id"] for d in devices()]
    if not known:
        raise QueryError("环里没有任何设备数据（采集器可能从未成功采集过）")

    want = request.args.get("device")
    if not want:
        return known[0]
    if want not in known:
        # ★不要"找不到就返回空"★ —— 打错一个字母和"这台确实没数据"
        # 会显示成同一个样子，而后者才是要看见的。
        raise ValueError(f"本机没有这台设备：{want}（本机有 {', '.join(known)}）")
    return want
