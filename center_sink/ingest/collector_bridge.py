"""
采集桥接层 —— 把 industrial_collector 的上报报文落到诊断流水线的 readings 表。

industrial_collector（C++，六协议）本身是通用工业采集器，按"设备+点"组织；
本流水线按"公司+站点+变压器+五气体+油温"组织。两者的落差就靠本文件抹平：

    collector 上报（长表，每点一条）          本模块           readings（宽表，一行一次采样）
    {topic_prefix}/{device_id}/batch   ──▶  长转宽 + 点名归一 ──▶  insert_reading(
    {"timestamp":..,"points":{...}}         + 设备身份映射         company_id, station_id,
                                                                  transformer_id, ts,
                                                                  h2..c2h2, oil_temp)

★路径说明（重要）★
    **主路径已改为 C++ 采集器直写 readings**（industrial_collector 的 dga_writer，
    配置 dga_db.enabled=true）。架构分工：C++写readings / Python读readings写
    diagnosis+review_event / Web读全部 —— 写入方按表分离，无并发冲突。
    本模块（MQTT 桥接）现在是**可选备用路径**，适用于：采集器与诊断不在同一台机器、
    或不便让采集器直接写库的场景。两条路径的召回安全规则完全一致。

设计要点：
    1. **不改 C++**：collector 照常按自己的模型采集/上报，本模块只做消费端转换，
       零构建风险。
    2. **绝不伪造气体读数**（召回安全）：五种气体只要有一个缺失或质量非 GOOD，
       整条采样**丢弃并计数告警**，不写库。理由：把缺失当 0 会让"低气体"看起来
       正常，直接制造漏报——这与"漏报清零"的目标相悖。油温缺失可为 None（schema
       允许，快照闸门支持无油温）。
    3. 核心转换 batch_to_reading() 是**纯函数**，不依赖 MQTT，可离线自测。
       MQTT 订阅是可选传输层（需 paho-mqtt），没有 broker 也能跑自测。

用法：
    python3 -m pipeline.collector_bridge --selftest        # 离线自测，无需 broker
    python3 -m pipeline.collector_bridge --config pipeline/bridge_map.json
"""

import json
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

from edge_diagnose.pipeline.storage import SqliteStore, Reading

# 采集点名 -> 规范气体名。collector 侧点名由 config.json 决定，这里做大小写不敏感
# 归一并容纳常见别名；不在表内的点名（如负荷、档位）会被忽略。
CANON = {
    "h2": "h2", "hydrogen": "h2", "氢气": "h2",
    "ch4": "ch4", "methane": "ch4", "甲烷": "ch4",
    "c2h6": "c2h6", "ethane": "c2h6", "乙烷": "c2h6",
    "c2h4": "c2h4", "ethylene": "c2h4", "乙烯": "c2h4",
    "c2h2": "c2h2", "acetylene": "c2h2", "乙炔": "c2h2",
    "oil_temp": "oil_temp", "oiltemp": "oil_temp", "temp": "oil_temp",
    "temperature": "oil_temp", "油温": "oil_temp",
    # 2026-08-03：CO/CO2 进 readings（见 dga_writer.cpp 的 canonMap 注释）。
    # ★不进 GASES★ —— 它们可空，缺了不丢整条。
    "co": "co", "carbon_monoxide": "co", "一氧化碳": "co",
    "co2": "co2", "carbon_dioxide": "co2", "二氧化碳": "co2",
}
#: ★缺一即整条丢弃的那五种★。CO/CO2 有意不在此列：把它们加进来，
#: CO 传感器一坏就会连带丢掉五种好气体的整行数据 = 新开一条漏数通道。
GASES = ("h2", "ch4", "c2h6", "c2h4", "c2h2")


@dataclass
class DeviceMap:
    """collector 的 device_id -> (公司, 站点, 变压器)。一台在线监测装置对应一台变压器。

    company_id 用于区分不同项目/演示数据集：同样的站点+变压器编号在不同 company
    下互不干扰。映射文件里 company_id 可在顶层给默认值，设备条目可单独覆盖。
    """
    mapping: Dict[str, Tuple[str, str, str]] = field(default_factory=dict)

    @staticmethod
    def from_json(path: str) -> "DeviceMap":
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        default_company = raw.get("company_id", "DEFAULT")
        return DeviceMap({k: (v.get("company_id", default_company),
                              v["station_id"], v["transformer_id"])
                          for k, v in raw.get("devices", {}).items()})

    def resolve(self, device_id: str) -> Optional[Tuple[str, str, str]]:
        return self.mapping.get(device_id)


@dataclass
class BridgeStats:
    written: int = 0
    dropped_quality: int = 0     # 气体缺失/质量非GOOD -> 丢弃（会告警）
    dropped_unmapped: int = 0    # device_id 未登记映射
    dropped_parse: int = 0


def batch_to_reading(device_id: str, payload: str, devmap: DeviceMap,
                     stats: Optional[BridgeStats] = None) -> Optional[Reading]:
    """
    纯函数：把一条 batch 报文转成 Reading。不满足完整性则返回 None（并计数）。

    payload 形如：
      {"timestamp":"2026-07-20T14:00:00.000Z",
       "points":{"h2":{"value":12.3,"quality":"GOOD","unit":"ppm"}, ...}}
    """
    st = stats or BridgeStats()
    ident = devmap.resolve(device_id)
    if ident is None:
        st.dropped_unmapped += 1
        return None
    company_id, station_id, transformer_id = ident

    try:
        j = json.loads(payload)
        ts = j["timestamp"]
        points = j["points"]
    except (ValueError, KeyError, TypeError):
        st.dropped_parse += 1
        return None

    vals: Dict[str, Optional[float]] = {}
    for raw_name, pt in points.items():
        canon = CANON.get(str(raw_name).strip().lower())
        if canon is None:
            continue                                  # 非 DGA 点，忽略
        if not isinstance(pt, dict):
            continue
        if pt.get("quality") != "GOOD" or pt.get("value") is None:
            continue                                  # 质量不合格 -> 视为缺失
        try:
            vals[canon] = float(pt["value"])
        except (TypeError, ValueError):
            continue

    # 召回安全：五种气体必须齐全且 GOOD，否则整条丢弃——绝不用 0 顶替缺失值
    missing = [g for g in GASES if g not in vals]
    if missing:
        st.dropped_quality += 1
        return None

    return Reading(company_id=company_id, station_id=station_id,
                   transformer_id=transformer_id, ts=ts,
                   h2=vals["h2"], ch4=vals["ch4"], c2h6=vals["c2h6"],
                   c2h4=vals["c2h4"], c2h2=vals["c2h2"],
                   oil_temp=vals.get("oil_temp"),     # 油温缺失允许为 None
                   co=vals.get("co"), co2=vals.get("co2"))


def topic_to_device_id(topic: str, topic_prefix: str) -> Optional[str]:
    """从 '{prefix}/{device_id}/batch' 中取出 device_id。"""
    if not topic.endswith("/batch"):
        return None
    body = topic[:-len("/batch")]
    if topic_prefix and body.startswith(topic_prefix + "/"):
        body = body[len(topic_prefix) + 1:]
    return body or None


# ---------------------------------------------------------------------------
# 可选：MQTT 订阅（需 paho-mqtt）。核心逻辑不依赖它。
# ---------------------------------------------------------------------------
def run_mqtt_bridge(broker: str, port: int, topic_prefix: str,
                    devmap: DeviceMap, store: SqliteStore,
                    username: str = "", password: str = "") -> None:
    import paho.mqtt.client as mqtt          # 延迟导入：自测无需安装

    stats = BridgeStats()

    def on_connect(client, userdata, flags, rc):
        sub = f"{topic_prefix}/+/batch" if topic_prefix else "+/batch"
        client.subscribe(sub, qos=1)
        print(f"[bridge] 已连接 {broker}:{port}，订阅 {sub}")

    def on_message(client, userdata, msg):
        dev = topic_to_device_id(msg.topic, topic_prefix)
        if dev is None:
            return
        r = batch_to_reading(dev, msg.payload.decode("utf-8"), devmap, stats)
        if r is None:
            # 丢弃是有意的（见模块注释第2点），但必须可见，便于发现采集侧问题
            print(f"[bridge] 丢弃 {dev}: 质量{stats.dropped_quality} "
                  f"未映射{stats.dropped_unmapped} 解析{stats.dropped_parse}")
            return
        store.insert_reading(r)
        stats.written += 1
        if stats.written % 100 == 0:
            print(f"[bridge] 已入库 {stats.written} 条")

    client = mqtt.Client()
    if username:
        client.username_pw_set(username, password)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(broker, port, 60)
    client.loop_forever()


# ---------------------------------------------------------------------------
# 离线自测：用真实报文形状验证长转宽、点名归一、质量把关（无需 broker / C++）
# ---------------------------------------------------------------------------
def _selftest():
    devmap = DeviceMap({"dga_tx1": ("DEMO-A", "ST-01", "T1"),
                        "dga_tx2": ("DEMO-A", "ST-01", "T2")})
    stats = BridgeStats()

    def batch(points, ts="2026-07-20T14:00:00.000Z"):
        return json.dumps({"timestamp": ts, "points": points})

    def pt(v, q="GOOD", u="ppm"):
        return {"value": v, "quality": q, "unit": u}

    full = {"H2": pt(12.3), "CH4": pt(5.0), "C2H6": pt(3.0),
            "C2H4": pt(3.0), "C2H2": pt(0.0), "oil_temp": pt(56.7, u="C")}

    print("=" * 74)
    print("采集桥接层 离线自测（真实 batch 报文形状，无需 MQTT broker）")
    print("=" * 74)
    cases = []

    # ① 正常整条：长转宽 + 大小写归一
    r = batch_to_reading("dga_tx1", batch(full), devmap, stats)
    ok = (r is not None and r.company_id == "DEMO-A" and r.station_id == "ST-01"
          and r.transformer_id == "T1" and r.h2 == 12.3 and r.oil_temp == 56.7)
    cases.append(("① 完整报文 -> 正确落成 DEMO-A/ST-01/T1 宽表行", ok))

    # ② 混入非 DGA 点（负荷/档位）应被忽略，不影响入库
    noisy = dict(full, load_current=pt(320.0, u="A"), tap_position=pt(7, u=""))
    r = batch_to_reading("dga_tx1", batch(noisy), devmap, stats)
    cases.append(("② 混入非DGA点 -> 忽略无关点，仍正常入库", r is not None and r.h2 == 12.3))

    # ③ 召回安全：某气体质量 BAD -> 整条丢弃，绝不当 0
    bad = dict(full, C2H2=pt(0.0, q="BAD"))
    before = stats.dropped_quality
    r = batch_to_reading("dga_tx1", batch(bad), devmap, stats)
    cases.append(("③ 乙炔质量BAD -> 整条丢弃(不伪造0)",
                  r is None and stats.dropped_quality == before + 1))

    # ④ 召回安全：某气体整点缺失 -> 整条丢弃
    lack = {k: v for k, v in full.items() if k != "CH4"}
    r = batch_to_reading("dga_tx1", batch(lack), devmap, stats)
    cases.append(("④ 缺甲烷点 -> 整条丢弃(不伪造0)", r is None))

    # ⑤ 油温缺失是允许的（schema 允许 NULL，快照闸门支持无油温）
    no_temp = {k: v for k, v in full.items() if k != "oil_temp"}
    r = batch_to_reading("dga_tx1", batch(no_temp), devmap, stats)
    cases.append(("⑤ 仅缺油温 -> 允许入库，oil_temp=None",
                  r is not None and r.oil_temp is None))

    # ⑥ 未登记的 device_id -> 丢弃并计数
    r = batch_to_reading("unknown_dev", batch(full), devmap, stats)
    cases.append(("⑥ 未登记设备 -> 丢弃并计数", r is None))

    # ⑦ topic 解析
    d = topic_to_device_id("substation/st01/dga_tx2/batch", "substation/st01")
    cases.append(("⑦ topic 解析出 device_id", d == "dga_tx2"))

    # ⑧ 端到端：转换结果能被已验证的 storage 接住
    import os
    db = "pipeline/_bridge_test.db"
    if os.path.exists(db):
        os.remove(db)
    store = SqliteStore(db)
    store.insert_reading(batch_to_reading("dga_tx2", batch(full), devmap, stats))
    h = store.fetch_history("DEMO-A", "ST-01", "T2")
    cases.append(("⑧ 落库后 fetch_history 能取回（与流水线打通）",
                  h["n"] == 1 and h["latest"]["h2"] == 12.3))
    store.close()
    os.remove(db)

    passed = 0
    for name, good in cases:
        print(f"{'OK ' if good else '!! '}{name}")
        passed += good
    print(f"\n自测通过 {passed}/{len(cases)}")
    print(f"统计: 入库{stats.written} 质量丢弃{stats.dropped_quality} "
          f"未映射{stats.dropped_unmapped} 解析失败{stats.dropped_parse}")
    print("注：③④ 是召回安全回归——缺失气体绝不能当 0 入库，否则直接制造漏报。")
    return passed == len(cases)


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv or len(sys.argv) == 1:
        sys.exit(0 if _selftest() else 1)
    # 生产模式：python3 -m pipeline.collector_bridge --config pipeline/bridge_map.json
    cfg_path = sys.argv[sys.argv.index("--config") + 1]
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    run_mqtt_bridge(cfg["mqtt"]["broker"], cfg["mqtt"].get("port", 1883),
                    cfg["mqtt"].get("topic_prefix", ""),
                    DeviceMap.from_json(cfg_path),
                    SqliteStore(cfg.get("db_path", "pipeline/dga.db")),
                    cfg["mqtt"].get("username", ""), cfg["mqtt"].get("password", ""))
