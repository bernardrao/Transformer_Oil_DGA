"""全局：健康检查 + 本机设备/铭牌。

★不走 scope_device()★ —— 设备列表本身就是作用域的来源，是合法例外。
"""
from typing import Any, Dict, List

from ..common.db import run
from ..common.route import api, page_blueprint
from ..common.scope import (NAMEPLATE_FIELDS, devices, devmap, strip_prefix,
                            topic_prefix)

bp = page_blueprint("meta")


@bp.get("/api/health")
@api
def health():
    rows = run("SELECT ts, seq FROM cache_ring ORDER BY seq DESC LIMIT 1")
    return {"devices": len(devices()),
            "latest_ts": rows[0]["ts"] if rows else None,
            "seq": rows[0]["seq"] if rows else None}


@bp.get("/api/devices")
@api
def device_list() -> List[Dict[str, Any]]:
    """本机挂了哪几台 + 铭牌。设备切换器与底部铭牌栏用它。

    ★铭牌是**配置数据**，不是采集数据★（2026-07-31 起）
    参考界面底栏显示「型号 SFZ9-50000/110 · 容量 50000kVA · 厂家 · 投运日期」——
    这些是台账，任何传感器都采不到，来源只能是人工填写。现在填在
    `stack.json` 每台设备的 `nameplate` 块里，由采集器原样保管（它自己不使用），
    本接口只读不写。

    ★采集器侧必须成对改解析与序列化★ 否则现场在 Web 上点一次"保存配置"就把
    台账静默抹掉，而台账**没有第二份副本**。守闸的是
    `edge_collector/test/config_roundtrip_test.cpp` 的 ③′ 与 ⑥。

    ★仍然不许编造占位值★ 没填就是 null，界面显示"—"；一台都没填则
    `configured=false`，界面明说"铭牌未配置"，不要排出一行"—"冒充"我们没有台账"。
    """
    dm = devmap()
    prefix = topic_prefix()
    out = []
    for d in devices():
        did = d["device_id"]
        info = dm.get(strip_prefix(did, prefix), {})
        out.append({
            "device_id": did,
            "company_id": info.get("company_id"),
            "station_id": info.get("station_id"),
            "transformer_id": info.get("transformer_id"),
            "protocol": info.get("protocol"),
            # 台账：来自配置。缺块 = 五项全 None + configured=false
            "nameplate": info.get("nameplate") or {
                "configured": False,
                **{k: None for k in NAMEPLATE_FIELDS}},
        })
    return out
