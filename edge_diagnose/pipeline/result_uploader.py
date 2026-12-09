"""result_uploader.py — 诊断结论北向上送（TODO P1 · C）

把边缘的 `diagnosis` / `review_event` 经 MQTT 回传中心，由 center_sink 消费入
DI 库。**只读这两张表 + 只写 upload_cursor**，不碰任何诊断逻辑。

★可靠性做法与 C++ 侧 mqtt_publisher::doReplay 完全一致（有意对齐）★
    · 两张表都是**严格追加式**（insert_diagnosis / open_review / acknowledge 都只 INSERT，
      ACK 也是追加新行不改旧行），AUTOINCREMENT 的 id 天生单调 → 拿它当续传游标。
    · **整块等 PUBACK 再推进游标**：一块里任何一条超时/失败，整块都不算送达、游标不动。
      这样结构上就是"连续前缀"，不存在跳过缺口 —— QoS1 的 PUBACK 乱序回来也不会误判
      （取 max(已确认) 会把还在飞的那条当成已送达，之后被保留期删掉 = 静默漏报）。
    · 游标存 `upload_cursor` 表（Python 侧自有），**不写 C++ 的 meta 表**，维持"写入方
      按表分离"这条多进程共用一个 SQLite 的并发前提。
    · 配合 `SqliteStore.purge()` 的规则4：未上送(id > 游标)的 diagnosis 一行都不删 ——
      中心断网超过保留期也不会把还没送出去的结论删掉。

幂等：中心侧按业务键去重（DedupSkStore），重投不会重复计数，所以宁可重发不可漏发。

用法：
    python3 -m edge_diagnose.pipeline.result_uploader --selftest       # 纯函数自测，无需 broker
    python3 -m edge_diagnose.pipeline.result_uploader --db /path/stack.db \
        --broker 127.0.0.1 --port 15631 --prefix substation/st01 --interval 30
"""

import argparse
import json
import sys
import time
from typing import Dict, List, Optional

from edge_diagnose.pipeline.storage import Reading, SqliteStore

# 上送的两张表 -> 主题后缀。中心侧订阅 {prefix}/diagnosis 与 {prefix}/review_event。
# ★顺序有讲究：review_event 必须排在前面★ 它是**未关闭的复检工单**（召回链最关键的一环，
# 一台一次故障才两行），而 diagnosis 每条读数一行、积压可达几十万。若按大表在先的顺序排空，
# 一次长时间断网后复检单会被压在几十万条结论后面，迟迟到不了中心 —— 告警送达被"数据搬运"
# 饿死。小而关键的先走。
UPLOAD_TABLES = ("review_event", "diagnosis")
DEFAULT_CHUNK = 200
DEFAULT_ACK_TIMEOUT_S = 10.0


def row_to_payload(table: str, row: Dict) -> str:
    """一行 -> 上送报文（纯函数，离线可测）。

    原样带上所有列 + 表名 + cursor(=id)，中心侧自行取用；边缘不做裁剪，避免以后中心
    想要某列却发现边缘早就丢掉了。id 同时是断点游标。
    """
    return json.dumps({"table": table, "cursor": row["id"], "row": row},
                      ensure_ascii=False, default=str)


def _publish_chunk(client, topic: str, rows: List[Dict], table: str,
                   qos: int, ack_timeout_s: float) -> Optional[int]:
    """发一块并等全部 PUBACK。全部确认返回本块最大 id；任一失败返回 None（游标不动）。"""
    infos = []
    for r in rows:
        info = client.publish(topic, row_to_payload(table, r), qos=qos)
        if info.rc != 0:
            return None
        infos.append((info, r["id"]))

    deadline = time.time() + ack_timeout_s
    for info, _rid in infos:
        remain = deadline - time.time()
        if remain <= 0:
            return None
        try:
            info.wait_for_publish(timeout=remain)
        except (ValueError, RuntimeError):
            return None
        if not info.is_published():
            return None
    return max(rid for _i, rid in infos)


def upload_once(store: SqliteStore, client, prefix: str,
                chunk: int = DEFAULT_CHUNK, qos: int = 1,
                ack_timeout_s: float = DEFAULT_ACK_TIMEOUT_S,
                verbose: bool = True) -> Dict[str, int]:
    """把两张表的待送行排空一轮。返回各表本轮确认送达的行数。"""
    sent = {t: 0 for t in UPLOAD_TABLES}
    for table in UPLOAD_TABLES:
        # 首次运行：游标不存在 -> 建为 0（这一步同时"启用"了 purge 的规则4 水位线）
        cur = store.upload_cursor(table)
        if cur is None:
            store.set_upload_cursor(table, 0)
            cur = 0
        topic = f"{prefix}/{table}" if prefix else table
        while True:
            rows = store.fetch_for_upload(table, cur, chunk)
            if not rows:
                break
            last = _publish_chunk(client, topic, rows, table, qos, ack_timeout_s)
            if last is None:                       # ★整块不算送达，游标不动，下轮重来★
                if verbose:
                    print(f"[uploader] {table}: 本块 {len(rows)} 条未全部确认，游标不推进"
                          f"（当前 {cur}）", flush=True)
                break
            store.set_upload_cursor(table, last)
            sent[table] += len(rows)
            cur = last
            if verbose:
                print(f"[uploader] {table}: 已确认送达 {len(rows)} 条，游标 -> {last}",
                      flush=True)
    return sent


def run(db: Optional[str], broker: str, port: int, prefix: str, interval: float,
        username: str = "", password: str = "", qos: int = 1) -> int:
    import paho.mqtt.client as mqtt

    store = SqliteStore(db)
    if not hasattr(mqtt, "CallbackAPIVersion"):
        # ★给一句看得懂的话★ 原来是 AttributeError，systemd 里每 3 秒刷一屏回溯，
        # 看不出是"包版本低"。paho 2.0 起才有这个接口。
        raise SystemExit("★paho-mqtt 版本过低（需要 >=2.0，当前 %s）★ 装：sudo pip3 install "
                         "'paho-mqtt>=2' --break-system-packages"
                         % getattr(__import__("paho.mqtt", fromlist=["x"]), "__version__", "1.x"))
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id="edge_result_uploader")
    if username:
        client.username_pw_set(username, password)
    client.connect(broker, port, 60)
    client.loop_start()                    # 网络线程跑 PUBACK 回调；上送在主线程
    print(f"[uploader] 库={db} broker={broker}:{port} 前缀={prefix} 间隔={interval}s",
          flush=True)
    try:
        while True:
            try:
                upload_once(store, client, prefix, qos=qos)
            except Exception as e:         # 单轮异常不该拖死常驻进程；游标未推进，下轮重试
                print(f"[uploader] 本轮异常（游标未推进，将重试）: {e}", flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    finally:
        client.loop_stop()
        store.close()
    return 0


# ---------------------------------------------------------------------------
# 离线自测：纯函数 + 游标语义 + purge 水位线（无需 broker）
# ---------------------------------------------------------------------------
def _selftest() -> bool:
    import os
    import tempfile

    cases = []
    db = os.path.join(tempfile.mkdtemp(), "t.db")
    store = SqliteStore(db)

    # ① row_to_payload 带全列 + cursor
    p = json.loads(row_to_payload("diagnosis", {"id": 7, "decision": "REVIEW", "route": "PD_CONFIRM"}))
    cases.append(("① 报文含表名/游标/整行", p["table"] == "diagnosis" and p["cursor"] == 7
                  and p["row"]["route"] == "PD_CONFIRM"))

    # ② 未配置上送 -> 游标为 None（purge 据此保持原行为）
    cases.append(("② 未配置上送 -> upload_cursor()=None", store.upload_cursor("diagnosis") is None))

    # purge 是按设备循环的，设备清单取自 readings —— 没有 readings 就一台都不遍历，
    # 于是 diagnosis 一条也不会被删（⑥⑦ 会假过）。故先造一条对应的 readings。
    store.insert_reading(Reading(company_id="C", station_id="S", transformer_id="T",
                                 ts="2020-01-01T00:00:00.000Z",
                                 h2=1, ch4=1, c2h6=1, c2h4=1, c2h2=0))

    # 造 3 条 diagnosis
    ids = [store.insert_diagnosis(company_id="C", station_id="S", transformer_id="T",
                                  run_ts=f"2026-07-27T00:0{i}:00", reading_ts="2020-01-01T00:00:00.000Z",
                                  job_type="snapshot", decision="NORMAL", route="AUTO_NORMAL")
           for i in range(3)]

    # ③ fetch_for_upload 按 id 增序取待送
    rows = store.fetch_for_upload("diagnosis", 0, 10)
    cases.append(("③ 取待送行(id 升序)", [r["id"] for r in rows] == ids))
    rows = store.fetch_for_upload("diagnosis", ids[0], 10)
    cases.append(("④ 游标之后的才取", [r["id"] for r in rows] == ids[1:]))

    # ⑤ 游标单调不回退
    store.set_upload_cursor("diagnosis", ids[1])
    store.set_upload_cursor("diagnosis", ids[0])          # 试图回退
    cases.append(("⑤ 游标单调不回退", store.upload_cursor("diagnosis") == ids[1]))

    # ⑥ ★purge 规则4：未上送的不删★ reading_ts 是 2020 年，早已超期，
    #    但游标只到 ids[1]，故 ids[2] 必须留下。
    st = store.purge(retention_days=1.0)
    left = [r["id"] for r in store.conn.execute("SELECT id FROM diagnosis ORDER BY id")]
    cases.append(("⑥ purge 不删未上送的结论(水位线)", ids[2] in left and ids[0] not in left))

    # ⑦ 未配置上送时 purge 保持原行为（不因水位线而永不清理）
    db2 = os.path.join(tempfile.mkdtemp(), "t2.db")
    s2 = SqliteStore(db2)
    s2.insert_reading(Reading(company_id="C", station_id="S", transformer_id="T",
                              ts="2020-01-01T00:00:00.000Z",
                              h2=1, ch4=1, c2h6=1, c2h4=1, c2h2=0))
    i2 = s2.insert_diagnosis(company_id="C", station_id="S", transformer_id="T",
                             run_ts="2026-07-27T00:00:00", reading_ts="2020-01-01T00:00:00.000Z",
                             job_type="snapshot", decision="NORMAL", route="AUTO_NORMAL")
    s2.purge(retention_days=1.0)
    gone = s2.conn.execute("SELECT COUNT(*) c FROM diagnosis WHERE id=?", (i2,)).fetchone()["c"] == 0
    cases.append(("⑦ 未配置上送 -> purge 照常清理(不涨死磁盘)", gone))
    s2.close()

    # ⑧ review_event 也可上送
    did = store.insert_diagnosis(company_id="C", station_id="S", transformer_id="T",
                                 run_ts="2026-07-27T01:00:00", reading_ts="2026-07-27T01:00:00.000Z",
                                 job_type="snapshot", decision="REVIEW", route="PD_CONFIRM")
    store.open_review("C", "S", "T", "2026-07-27T01:00:00", did)
    cases.append(("⑧ review_event 可取待送", len(store.fetch_for_upload("review_event", 0, 10)) == 1))

    # ⑨ 表名白名单
    try:
        store.fetch_for_upload("readings", 0, 1)
        ok = False
    except ValueError:
        ok = True
    cases.append(("⑨ 非上送表被拒绝(防注入)", ok))
    store.close()

    print("=" * 72)
    print("结论上送 离线自测（纯函数 + 游标语义 + purge 水位线，无需 broker）")
    print("=" * 72)
    passed = 0
    for name, good in cases:
        print(f"{'OK ' if good else '!! '}{name}")
        passed += good
    print(f"\n自测通过 {passed}/{len(cases)}")
    print("注：⑥⑦ 是水位线回归——未上送的结论绝不能被保留期删掉，"
          "但没接中心的现场也不能因此永不清理。")
    return passed == len(cases)


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="诊断结论北向上送")
    ap.add_argument("--selftest", action="store_true", help="离线自测（无需 broker）")
    ap.add_argument("--db", default=None, help="SQLite 库（默认取 TRANSFORMER_DGA_DB）")
    ap.add_argument("--broker", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--prefix", default="substation/st01", help="主题前缀")
    ap.add_argument("--interval", type=float, default=30.0, help="排空间隔(秒)")
    ap.add_argument("--username", default="")
    ap.add_argument("--password", default="")
    a = ap.parse_args(argv)
    if a.selftest or (argv is None and len(sys.argv) == 1):
        return 0 if _selftest() else 1
    # db=None 时 SqliteStore 自己按 TRANSFORMER_DGA_DB / 默认值取
    return run(a.db, a.broker, a.port, a.prefix, a.interval, a.username, a.password)


if __name__ == "__main__":
    sys.exit(main())
