"""
history 消费端 —— 订阅边缘北向 history 流，落 DI 库 `center.readings` 归档。

边缘可靠通道（QoS1、按块等 PUBACK、连续前缀，见 mqtt_publisher::doReplay）把每行
cache_ring 经 `{prefix}/history` 上送，报文形如：

  {"cursor":123,"device":"substation/st01/dga_tx1","ts":"2026-07-26T09:40:21.789Z",
   "topic":"substation/st01/dga_tx1/batch",
   "data":{"timestamp":"...","points":{"h2":{"value":12.3,"quality":"GOOD"},...},
           "event_warn":3,"event_alarm":0}}

本模块职责（有意做薄）：
  device → (公司/站/变压器)（复用 bridge_map.json）→ 抽数值列（★GOOD 才有值，缺失/坏质量
  为 NULL，绝不补 0★）+ 报警双掩码 + 全量点原样 `points_raw` → 批量 JSONEachRow 灌 DI 库。

  · ★归档语义，非诊断输入★：保留所有上送样本（不套 collector_bridge 的"五气缺一即丢"——
    那是喂诊断的规则；档案要全，质量按点标，闸门交给中心诊断/视图）。
  · ★去重交给 DedupSkStore（按业务键 company/station/transformer/ts）★：QoS1 至少一次
    会重投，消费端**无状态**、直接插，重复行后台合并期折叠。cursor 只作排序/排查，非身份。
  · ★报警 SOE 不在这里算★：由 `center.alert_events` 视图用窗口函数按变压器相邻行 diff 派生
    （与边缘"每行带当前电平"对偶，幂等可重算）。本模块只把 raw 灌进去。

用法：
  python3 -m center_sink.ingest.history_consumer --selftest     # 离线纯函数自测，无需 broker/CH
  python3 center_sink/ingest/history_consumer.py --config center_sink/ingest/bridge_map.json
    连接参数走环境变量（不入库配置、便于本地/现场切换）：
      MQTT_BROKER MQTT_PORT                （覆盖 config.mqtt.broker/port）
      DI_URL(默认 http://localhost:8123) DI_USER(default)
      DI_PASSWORD  DI_DB(center)
"""

import json
import os
import sys
import threading
import time
import urllib.request
import urllib.parse
from typing import Dict, Optional, Tuple, List

# 数值列：与 DI 库 center.readings 及 cache 列规范名一致。回读报文的点名就是这些。
#
# ★这个元组漏一个点名 = 边缘采到了、中心静默丢弃★
# 点名不在这里时，值只会留在 points_raw 里，独立列恒为 NULL——查询看不见，
# 没有任何报错。所以 cache_schema.h 的 CORE_POINTS 一旦追加，这里必须同步。
# 同步清单见 adv_edge_web/UI_REFERENCE.md「加一个标量点要改哪些地方」。
NUMERIC_COLS = ("h2", "ch4", "c2h6", "c2h4", "c2h2",
                "oil_temp", "oil_level", "micro_water", "gas_content",
                "core_current", "clamp_current",
                # v4 预留位（现场没接传感器时恒为 NULL，这是刻意的）
                "oil_temp_top", "oil_temp_bottom",
                "winding_temp", "ambient_temp", "ambient_humidity",
                "load_current_a", "load_current_b", "load_current_c",
                "load_active_power", "load_rate")


def load_devmap(cfg_path: str) -> Tuple[Dict[str, Tuple[str, str, str]], str]:
    """读 bridge_map.json：返回 (device_id -> (公司,站,变压器), topic_prefix)。"""
    with open(cfg_path, encoding="utf-8") as f:
        raw = json.load(f)
    default_company = raw.get("company_id", "DEFAULT")
    devmap = {k: (v.get("company_id", default_company), v["station_id"], v["transformer_id"])
              for k, v in raw.get("devices", {}).items()}
    prefix = raw.get("mqtt", {}).get("topic_prefix", "")
    return devmap, prefix


def strip_prefix(device: str, topic_prefix: str) -> str:
    """'substation/st01/dga_tx1' + prefix 'substation/st01' -> 'dga_tx1'。"""
    if topic_prefix and device.startswith(topic_prefix + "/"):
        return device[len(topic_prefix) + 1:]
    return device


def ch_ts(iso: str) -> str:
    """边缘 ISO8601 UTC '2026-07-26T09:40:21.789Z' -> DI 库 DateTime64 '2026-07-26 09:40:21.789'。
    列已声明 DateTime64(3,'UTC')，去掉 T/Z 后按 UTC 解析，无时区偏移。"""
    return (iso or "").replace("T", " ").replace("Z", "").strip()


class Stats:
    def __init__(self):
        self.written = 0
        self.dropped_unmapped = 0
        self.dropped_parse = 0
        self.control = 0            # _replay 结束标记等控制帧（非数据，非错误）


def history_msg_to_row(payload: str,
                       devmap: Dict[str, Tuple[str, str, str]],
                       topic_prefix: str,
                       stats: Optional[Stats] = None) -> Optional[Dict]:
    """纯函数：一条 history 报文 -> 一行 dict（可直接 JSONEachRow）。不可用则 None 并计数。"""
    st = stats or Stats()
    try:
        m = json.loads(payload)
        # ★控制帧不是数据★ 边缘每次续传结束在 history 主题发一条 {"_replay":"done",...}
        # （见 mqtt_publisher::doReplay）。它没有 device，识别后跳过，★不计作解析失败★
        # （否则"解析失败"计数虚高，看着像丢数据，实则一条没丢）。
        if isinstance(m, dict) and "_replay" in m:
            st.control += 1
            return None
        device = m["device"]
        data = m.get("data") or {}
        if isinstance(data, str):           # 边缘侧 payload 解析失败时可能是原始串
            data = json.loads(data)
        ts = data.get("timestamp") or m.get("ts")
        points = data.get("points", {}) or {}
        if not isinstance(points, dict):
            points = {}
    except (ValueError, KeyError, TypeError) as e:
        st.dropped_parse += 1
        _dbg = os.environ.get("DEBUG_PARSE")
        if _dbg:
            try:
                with open(_dbg, "a", encoding="utf-8") as fh:
                    fh.write(f"[{type(e).__name__}: {e}] {payload[:600]}\n")
            except OSError:
                pass
        return None

    ident = devmap.get(strip_prefix(device, topic_prefix))
    if ident is None:
        st.dropped_unmapped += 1
        return None
    company_id, station_id, transformer_id = ident

    # ★归档：缺失/坏质量 = None(=NULL)，绝不补 0；全量点另存 points_raw★
    row: Dict[str, object] = {c: None for c in NUMERIC_COLS}
    for name, pt in points.items():
        key = str(name).strip().lower()
        if key in row and isinstance(pt, dict):
            if pt.get("quality") == "GOOD" and pt.get("value") is not None:
                try:
                    row[key] = float(pt["value"])
                except (TypeError, ValueError):
                    pass                    # 非数值 -> 保持 None

    def u32(x):
        try:
            return int(x) & 0xFFFFFFFF
        except (TypeError, ValueError):
            return 0

    row.update({
        "company_id": company_id, "station_id": station_id,
        "transformer_id": transformer_id,
        "ts": ch_ts(ts), "device_id": device,
        "cursor": int(m.get("cursor", 0) or 0),
        "event_warn": u32(data.get("event_warn", 0)),
        "event_alarm": u32(data.get("event_alarm", 0)),
        "points_raw": json.dumps(points, ensure_ascii=False),
    })
    return row


# ---------------------------------------------------------------------------
# 诊断结论上送（edge_diagnose/pipeline/result_uploader.py 发的两个主题）
# ---------------------------------------------------------------------------
# 报文形如：{"table":"diagnosis","cursor":123,"row":{...整行...}}
# ★不做裁剪、不做判断★ 边缘发什么就存什么（结论本身是边缘算好的，中心只归档）。
# 去重键是 (公司,站,变压器,edge_id)，edge_id = 边缘表的 AUTOINCREMENT id。
DIAG_COLS = ("run_ts", "reading_ts", "job_type", "decision", "route",
             "gate_stage", "suspected_type", "reason",
             "h2_rate", "h2_dev_sigma", "temp_rate")
REVIEW_COLS = ("item_id", "event_ts", "status", "diagnosis_id", "operator", "note")


def result_msg_to_row(payload: str, stats: Optional[Stats] = None):
    """一条结论报文 -> (目标表, 行dict)。不可用则 (None, None) 并计数。"""
    st = stats or Stats()
    try:
        m = json.loads(payload)
        table = m["table"]
        row = m["row"]
        if table not in ("diagnosis", "review_event") or not isinstance(row, dict):
            st.dropped_parse += 1
            return None, None
    except (ValueError, KeyError, TypeError):
        st.dropped_parse += 1
        return None, None

    out: Dict[str, object] = {
        "company_id": row.get("company_id", ""),
        "station_id": row.get("station_id", ""),
        "transformer_id": row.get("transformer_id", ""),
        "edge_id": int(m.get("cursor") or row.get("id") or 0),
    }
    if table == "diagnosis":
        for c in DIAG_COLS:
            out[c] = row.get(c)
        # reading_ts 是 C++ 写的 UTC ISO（...Z）→ 转 DI 库 形式；缺失保持 None(NULL)
        out["reading_ts"] = ch_ts(row["reading_ts"]) if row.get("reading_ts") else None
        # run_ts 是 Python 本地时间，★按原样字符串存★（见 schema.sql 的时区说明）
        out["run_ts"] = row.get("run_ts") or ""
        for c in ("route", "gate_stage", "suspected_type", "reason", "job_type", "decision"):
            if out.get(c) is None:
                out[c] = ""          # LowCardinality(String)/String 列不接受 NULL
    else:
        for c in REVIEW_COLS:
            out[c] = row.get(c)
        out["diagnosis_id"] = (int(row["diagnosis_id"])
                               if row.get("diagnosis_id") is not None else None)
        for c in ("item_id", "event_ts", "status", "operator", "note"):
            if out.get(c) is None:
                out[c] = ""
    return table, out


# ---------------------------------------------------------------------------
# DI 库 HTTP 灌库（纯标准库，无第三方 CH 客户端）
# ---------------------------------------------------------------------------
def ch_conf() -> Dict[str, str]:
    return {
        "url": os.environ.get("DI_URL", "http://localhost:8123").rstrip("/"),
        "user": os.environ.get("DI_USER", "default"),
        "password": os.environ.get("DI_PASSWORD", ""),
        "db": os.environ.get("DI_DB", "center"),
    }


def ch_insert(rows: List[Dict], ch: Dict[str, str], table: str = "readings") -> None:
    if not rows:
        return
    body = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows).encode("utf-8")
    q = f"INSERT INTO {ch['db']}.{table} FORMAT JSONEachRow"
    url = ch["url"] + "/?" + urllib.parse.urlencode({"query": q})
    req = urllib.request.Request(url, data=body, headers={
        # ★用标准 HTTP Basic，不用库自家的 X-*-User/-Key 头★
        # 2026-12-09 在 Skd 4.20.03 上实测：认证头是 X-Skd-User/X-Skd-Key，
        # 老的 X-ClickHouse-User/Key **被直接忽略 —— 不报错，请求静默退回 default 用户**。
        # 于是：default 无口令时，本消费端会以最高权限写入（最小权限设计被绕过）；
        # default 有口令时就是认证失败 —— 而日志里只说 Authentication failed，
        # 看不出"其实是头没被认"。Basic 与 URL 参数、X-Skd-* 一样被认，且不绑定哪一家。
        "Authorization": _basic(ch["user"], ch["password"]),
        "Content-Type": "text/plain; charset=utf-8",
    })
    urllib.request.urlopen(req, timeout=15).read()


def _basic(user: str, password: str) -> str:
    import base64
    return "Basic " + base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")


def ch_whoami(ch: Dict[str, str]) -> str:
    """用灌库同一套认证问库"我是谁"。"""
    req = urllib.request.Request(ch["url"] + "/", data=b"SELECT currentUser()",
                                 headers={"Authorization": _basic(ch["user"], ch["password"])})
    return urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "replace").strip()


def ch_check_identity(ch: Dict[str, str]) -> None:
    """★启动自检：库认出来的账号必须就是配置的账号★

    认证被静默忽略的表现是"请求照常成功、只是身份变成了 default" —— 光看
    HTTP 200 / 灌库成功完全发现不了。这里直接问 currentUser()，对不上就退出，
    比带着错误的身份一路写下去强。（同 /ping 不验凭据那条：通 ≠ 能用 ≠ 身份对。）
    """
    who = ch_whoami(ch)
    if who != ch["user"]:
        raise SystemExit(
            f"★身份对不上★ 配置的账号是 {ch['user']!r}，库认出来的是 {who!r}。"
            "认证参数大概率被库忽略了（换了库版本/认证头名？），"
            "再写下去就是以别的身份在写。")
    print(f"[center_sink] DI 库身份核对通过：{who}", flush=True)


# ---------------------------------------------------------------------------
# MQTT 订阅 + 批量灌库（★persist-then-ack：落库确认后才 PUBACK★）
# ---------------------------------------------------------------------------
# 零漏报的可靠性核心：
#   · **手动 ack**（manual_ack）：收到消息**不**立刻 PUBACK；行落进 DI 库 确认后才
#     `client.ack(mid)`。消费端崩溃时，未落库的在飞消息因未 PUBACK，会被 broker 在重连后
#     **重投**（幂等由 DedupSkStore 兜底）→ 不丢。★这是 auto-ack 堵不住的窗口★。
#   · **持久会话**（clean_session=False + 固定 client_id）：broker 跨消费端断连保留订阅与
#     未确认的 QoS1 消息，重连即重投。（broker 侧还需 persistence=true 才扛 broker 重启。）
#   · **背压**（max_inflight）：broker 对未 ack 的 QoS1 最多在途 max_inflight 条，消费端不 ack
#     它就停发 → 内存 buf 天然有界（≤max_inflight）；DI 库 持续宕时不会涨爆，也顺带
#     消除了突发把 broker 队列打满而丢消息的老毛病。
# ── 写库节奏（可用环境变量覆盖，无需改代码）──────────────────────────────────
#
# 运维定的规则（2026-07-28）：**每秒写一次，单次不超过 50 万行；超了就该加机器**。
#   · FLUSH_MS=1000     → 定时器每秒 flush 一次，无论攒了多少行（这是主节奏）
#   · BATCH_MAX_ROWS    → 单批**上限**，不是常规触发点。一秒内攒够 50 万就立刻插，
#                         并打印★加机器★告警——这条告警就是扩容信号。
#
# ★★ 必须与 MAX_INFLIGHT 一起看，否则上面两条全是摆设 ★★
# persist-then-ack 的背压：未 ack 的 QoS1 消息占住 broker 的在途窗口，窗口满了 broker
# 就停发 → 内存 buf 天然有界（≤ max_inflight）。所以 **buf 的真正上限是 max_inflight，
# 不是 batch**。之前 max_inflight=500 时，batch 设成 50 万也永远够不着，规则等于没设。
# 同一个坑踩过一次：broker 端 max_inflight_messages 默认 20，吞吐被锁死在 40 行/s
# 且**无任何报错**（见 center_sink/README.md「broker 三个坑」）。
# ★改 MAX_INFLIGHT 必须同步改 broker 的 max_inflight_messages，两边取小者生效★
#
# 内存：max_inflight 是**上限计数，不是预分配**，实际占用随真实在途量走。稳态
# 3000 台×5s ≈ 600 行/秒，断网重连排空时（每边缘盒 replay_rate_ms=50 ≈20 行/s）
# 3000 盒同时排空 ≈ 6 万行/秒 —— 都远在 50 万以下，50 万是留给"该加机器"的头寸。
FLUSH_MS       = int(os.environ.get("SINK_FLUSH_MS",    "1000"))
BATCH_MAX_ROWS = int(os.environ.get("SINK_BATCH_MAX",   "500000"))
MAX_INFLIGHT   = int(os.environ.get("SINK_MAX_INFLIGHT", "500000"))

CONSUMER_CLIENT_ID = "center_sink_history"     # ★固定★：持久会话身份，勿随进程变

def run_consumer(broker: str, port: int, topic_prefix: str,
                 devmap: Dict[str, Tuple[str, str, str]],
                 ch: Dict[str, str],
                 username: str = "", password: str = "",
                 batch: int = BATCH_MAX_ROWS, flush_ms: int = FLUSH_MS,
                 max_inflight: int = MAX_INFLIGHT) -> None:
    import paho.mqtt.client as mqtt

    ch_check_identity(ch)          # ★先核身份再连 broker★ 身份不对就不该开始消费
    stats = Stats()
    # buf 元素 = (mid, qos, 目标表, row)：mid/qos 用于落库后精确 ack 这条消息。
    # 三个主题（history / diagnosis / review_event）共用一个缓冲，按表分组灌库。
    buf: List[Tuple[int, int, str, Dict]] = []
    lock = threading.Lock()
    flush_lock = threading.Lock()          # 串行化 flush（定时器线程 + 满批触发）
    stop = threading.Event()

    def flush(client):
        with flush_lock:                    # 同一时刻只允许一个 flush，避免重复插/重复 ack
            with lock:
                if not buf:
                    return
                pending, buf[:] = list(buf), []
            # 按目标表分组（一次 INSERT 只能进一张表）
            groups: Dict[str, List[Tuple[int, int, str, Dict]]] = {}
            for item in pending:
                groups.setdefault(item[2], []).append(item)
            done, failed = [], []
            for table, items in groups.items():
                try:
                    ch_insert([r for (_m, _q, _t, r) in items], ch, table)
                    done.extend(items)
                except Exception as e:      # ★该表落库失败：不 ack、放回 buf★ → broker 之后仍会重投，不丢
                    failed.extend(items)
                    print(f"[consumer] ★灌库失败({table})，{len(items)} 行未 ack 留待重试★: {e}",
                          flush=True)
            if failed:
                with lock:
                    buf[:0] = failed
            if not done:
                return
            for mid, qos, _t, _r in done:   # 落库确认后才 PUBACK
                client.ack(mid, qos)
            stats.written += len(done)
            per_table = "+".join(f"{t}:{len(v)}" for t, v in groups.items() if v)
            print(f"[consumer] 已灌 {stats.written}（本批 {len(done)} [{per_table}]，已ack） "
                  f"未映射{stats.dropped_unmapped} 解析失败{stats.dropped_parse} "
                  f"控制帧{stats.control}", flush=True)

    def flusher(client):
        while not stop.is_set():
            time.sleep(flush_ms / 1000.0)
            flush(client)

    def _t(suffix):
        return f"{topic_prefix}/{suffix}" if topic_prefix else suffix
    topic_history = _t("history")
    topic_diag    = _t("diagnosis")        # 结论上送（result_uploader.py）
    topic_review  = _t("review_event")

    def on_connect(client, userdata, flags, reason_code, properties=None):
        # 持久会话：仅首次（flags.session_present=False）需重新订阅；重连若会话仍在则订阅已留存。
        client.subscribe([(topic_history, 1), (topic_diag, 1), (topic_review, 1)])
        sp = getattr(flags, "session_present", None)
        print(f"[consumer] 已连接 {broker}:{port}，订阅 {topic_history} / {topic_diag} / "
              f"{topic_review}（qos1，session_present={sp}）", flush=True)

    def on_message(client, userdata, msg):
        payload = msg.payload.decode("utf-8")
        if msg.topic == topic_history:
            row = history_msg_to_row(payload, devmap, topic_prefix, stats)
            table = "readings"
        else:                                   # 结论主题：diagnosis / review_event
            table, row = result_msg_to_row(payload, stats)
        if row is None:
            # 控制帧/未映射/解析失败：无行可存，★立即 ack★（否则占住在途窗口、被无限重投）
            client.ack(msg.mid, msg.qos)
            return
        with lock:
            buf.append((msg.mid, msg.qos, table, row))
            n = len(buf)
        if n >= batch:
            # ★扩容信号★ 一秒之内就攒满了单批上限 —— 按既定口径，这时候该加机器了。
            # 不静默：静默的后果是积压慢慢涨、延迟慢慢大，而看板上一切正常。
            print(f"[consumer] ★单批达上限 {batch} 行（不到 {flush_ms}ms 就攒满）——"
                  f"入库速率已超设计口径，考虑扩容/加机器★", flush=True)
            flush(client)

    # ★持久会话 + 手动 ack★（VERSION2 回调，去掉 v1 弃用告警）
    if not hasattr(mqtt, "CallbackAPIVersion"):
        # ★给一句看得懂的话★ 原来是 AttributeError，systemd 里每 3 秒刷一屏回溯，
        # 看不出是"包版本低"。paho 2.0 起才有这个接口。
        raise SystemExit("★paho-mqtt 版本过低（需要 >=2.0，当前 %s）★ 装：sudo pip3 install "
                         "'paho-mqtt>=2' --break-system-packages"
                         % getattr(__import__("paho.mqtt", fromlist=["x"]), "__version__", "1.x"))
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=CONSUMER_CLIENT_ID,
                         clean_session=False, manual_ack=True)
    # ★背压：buf ≤ max_inflight★（与 broker 的 max_inflight_messages 取小者生效）
    client.max_inflight_messages_set(max_inflight)
    print(f"[consumer] 写库节奏：每 {flush_ms}ms 一批，单批上限 {batch} 行，"
          f"在途窗口 {max_inflight}（★broker 侧 max_inflight_messages 需 ≥ 此值，"
          f"否则以 broker 为准、上限形同虚设★）", flush=True)
    if username:
        client.username_pw_set(username, password)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(broker, port, 60)

    t = threading.Thread(target=flusher, args=(client,), daemon=True)
    t.start()
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        flush(client)
        print(f"[consumer] 退出，累计入库 {stats.written}", flush=True)


# ---------------------------------------------------------------------------
# 离线自测：纯函数（无需 broker / DI 库）
# ---------------------------------------------------------------------------
def _selftest() -> bool:
    devmap = {"dga_tx1": ("DEMO-A", "ST-01", "T1"),
              "dga_tx2": ("DEMO-A", "ST-01", "T2")}
    prefix = "substation/st01"
    st = Stats()

    def msg(points, ew=0, ea=0, dev="substation/st01/dga_tx1",
            ts="2026-07-26T09:40:21.789Z", cursor=5):
        return json.dumps({"cursor": cursor, "device": dev, "ts": ts,
                           "topic": dev + "/batch",
                           "data": {"timestamp": ts, "points": points,
                                    "event_warn": ew, "event_alarm": ea}})

    def pt(v, q="GOOD"):
        return {"value": v, "quality": q}

    cases = []

    # ① 正常：映射 + 数值抽取 + 掩码 + ts 归一
    r = history_msg_to_row(msg({"h2": pt(12.3), "c2h2": pt(0.5), "oil_temp": pt(56.7)},
                               ew=3, ea=0), devmap, prefix, st)
    ok = (r and r["company_id"] == "DEMO-A" and r["transformer_id"] == "T1"
          and r["h2"] == 12.3 and r["c2h2"] == 0.5 and r["oil_temp"] == 56.7
          and r["event_warn"] == 3 and r["event_alarm"] == 0
          and r["ts"] == "2026-07-26 09:40:21.789" and r["cursor"] == 5)
    cases.append(("① 正常报文 -> 业务键+数值列+掩码+ts 归一", bool(ok)))

    # ② ★归档保留：气体缺失/坏质量 -> 该列 NULL，但整行仍入库（不像诊断桥那样整条丢）★
    r = history_msg_to_row(msg({"h2": pt(1.0), "c2h2": pt(9.9, q="BAD")}), devmap, prefix, st)
    ok = (r is not None and r["h2"] == 1.0 and r["c2h2"] is None   # 坏质量 -> NULL,不取 9.9
          and r["ch4"] is None)                                    # 缺失 -> NULL,绝不补 0
    cases.append(("② 坏质量/缺失 -> 该列 NULL 但整行保留(归档语义)", bool(ok)))

    # ③ points_raw 原样保真（含被判 NULL 的坏质量点）
    r = history_msg_to_row(msg({"c2h2": pt(9.9, q="BAD")}), devmap, prefix, st)
    raw = json.loads(r["points_raw"])
    cases.append(("③ points_raw 原样存档(坏质量点也在)", raw.get("c2h2", {}).get("value") == 9.9))

    # ④ 未登记设备 -> 丢弃并计数
    before = st.dropped_unmapped
    r = history_msg_to_row(msg({"h2": pt(1.0)}, dev="substation/st01/unknown"), devmap, prefix, st)
    cases.append(("④ 未映射设备 -> 丢弃并计数", r is None and st.dropped_unmapped == before + 1))

    # ⑤ prefix 剥离
    cases.append(("⑤ strip_prefix 取出 device_id",
                  strip_prefix("substation/st01/dga_tx2", prefix) == "dga_tx2"))

    # ⑥ 掩码缺省 -> 0（老库 v2 行 data 无 event 字段）
    r = history_msg_to_row(json.dumps({"cursor": 1, "device": "substation/st01/dga_tx1",
                                       "ts": "2026-07-26T00:00:00Z",
                                       "data": {"timestamp": "2026-07-26T00:00:00Z",
                                                "points": {"h2": pt(1.0)}}}),
                           devmap, prefix, st)
    cases.append(("⑥ data 无 event 字段 -> 掩码 0(老行兼容)",
                  r is not None and r["event_warn"] == 0 and r["event_alarm"] == 0))

    # ⑦ ★_replay 结束标记 = 控制帧，跳过且不计解析失败（否则误报丢数据）★
    before_parse, before_ctrl = st.dropped_parse, st.control
    r = history_msg_to_row('{"_replay":"done","count":6,"cursor":210254}', devmap, prefix, st)
    cases.append(("⑦ _replay 控制帧 -> 跳过,计控制帧不计解析失败",
                  r is None and st.dropped_parse == before_parse and st.control == before_ctrl + 1))

    # ⑧ 结论上送：diagnosis 报文 -> center.diagnosis 行（edge_id=cursor 作去重键）
    dmsg = json.dumps({"table": "diagnosis", "cursor": 42, "row": {
        "id": 42, "company_id": "DEMO-A", "station_id": "ST-01", "transformer_id": "T1",
        "run_ts": "2026-07-27T10:00:00", "reading_ts": "2026-07-27T02:00:00.000Z",
        "job_type": "snapshot", "decision": "REVIEW", "route": "PD_CONFIRM",
        "gate_stage": "snapshot", "suspected_type": None, "reason": "放电嫌疑",
        "h2_rate": None, "h2_dev_sigma": None, "temp_rate": None}})
    t, r = result_msg_to_row(dmsg, st)
    cases.append(("⑧ diagnosis 报文 -> 行(edge_id/时间处理)",
                  t == "diagnosis" and r["edge_id"] == 42 and r["decision"] == "REVIEW"
                  and r["reading_ts"] == "2026-07-27 02:00:00.000"
                  and r["run_ts"] == "2026-07-27T10:00:00"      # ★本地时间原样存★
                  and r["suspected_type"] == ""))               # None -> "" (String 列不收 NULL)

    # ⑨ review_event 报文
    rmsg = json.dumps({"table": "review_event", "cursor": 7, "row": {
        "id": 7, "item_id": "DEMO-A/ST-01/T1#x", "company_id": "DEMO-A",
        "station_id": "ST-01", "transformer_id": "T1", "event_ts": "2026-07-27T10:00:00",
        "status": "OPEN", "diagnosis_id": 42, "operator": None, "note": ""}})
    t, r = result_msg_to_row(rmsg, st)
    cases.append(("⑨ review_event 报文 -> 行", t == "review_event" and r["edge_id"] == 7
                  and r["status"] == "OPEN" and r["diagnosis_id"] == 42
                  and r["operator"] == ""))

    # ⑩ 非法表名被拒（防止乱主题写错表）
    bad = json.dumps({"table": "readings", "cursor": 1, "row": {"id": 1}})
    t, r = result_msg_to_row(bad, st)
    cases.append(("⑩ 非法 table 被拒", t is None and r is None))

    print("=" * 72)
    print("history 消费端 离线自测（纯函数，无需 broker / DI 库）")
    print("=" * 72)
    passed = 0
    for name, good in cases:
        print(f"{'OK ' if good else '!! '}{name}")
        passed += good
    print(f"\n自测通过 {passed}/{len(cases)}")
    print("注：② 是归档 vs 诊断输入的分界——档案保留坏质量/缺失(标 NULL)，不套五气 drop。")
    return passed == len(cases)


if __name__ == "__main__":
    if "--selftest" in sys.argv or len(sys.argv) == 1:
        sys.exit(0 if _selftest() else 1)
    cfg_path = sys.argv[sys.argv.index("--config") + 1]
    devmap, prefix = load_devmap(cfg_path)
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    mq = cfg.get("mqtt", {})
    broker = os.environ.get("MQTT_BROKER", mq.get("broker", "127.0.0.1"))
    port = int(os.environ.get("MQTT_PORT", mq.get("port", 1883)))
    run_consumer(broker, port, prefix, devmap, ch_conf(),
                 mq.get("username", ""), mq.get("password", ""))
