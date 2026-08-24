"""
业务服务层 —— 两种判别节拍 + 结果查询。全部是对已有模型的**薄封装**，不含诊断逻辑。

对应说明书三问：
    Q1 数据入口   -> ingest_reading()：每15分钟一条，写 readings 表，并顺手跑一次
                     "实时快照判别"（triage_snapshot）给出即时告警。
    Q2 定时任务   -> run_daily_discrimination()：每日批处理，拉该台历史 + 最新读数，
                     调 RecallFirstScheme.diagnose（趋势闸门 AND 快照绝对闸门）给出
                     "审慎结论"。这是需要 30 天窗口、无法在单点上算的那类判别。
    Q3 结果查看   -> device_status(公司,站点,变压器) / review_queue()：查最新结论与待复检清单。

两个结论并存、谁权威：
    · snapshot（实时）= 即时告警，延迟低、只用单点，可能偏保守（多报）。
    · daily（每日）  = 审慎结论，用满历史趋势，是复检定级的依据。
    二者写同一张 diagnosis 表、以 job_type 区分，互不覆盖。

召回安全性在持久化后仍成立（关键）：
    · 复检只会"开单"，关单只有人工 acknowledge() 一个入口；
    · 日常复算即使判 NORMAL，也**绝不**关闭已 OPEN 的复检项（open_review 复用已有
      OPEN、NORMAL 分支根本不碰 review_event）——避免"今天正常"把昨天的真故障洗掉。
"""

import datetime
from typing import List, Optional

from edge_diagnose.models.recall_first_scheme import RecallFirstScheme
from edge_diagnose.models.recall_first_triage import triage_snapshot
from edge_diagnose.pipeline.storage import SqliteStore, Reading

_scheme = RecallFirstScheme()


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


# ---- Q1：15分钟采样入口（写库 + 实时快照判别）------------------------------
def ingest_reading(store: SqliteStore, r: Reading,
                   oil_temp_abnormal: Optional[bool] = None) -> dict:
    """Python 侧入口：写库 + 快照判别（采集器不直写库时用）。"""
    store.insert_reading(r)
    return record_snapshot(store, r, oil_temp_abnormal)


def record_snapshot(store: SqliteStore, r: Reading,
                    oil_temp_abnormal: Optional[bool] = None) -> dict:
    """只做快照判别与结果落库，**不写 readings**。

    用于采集器(C++)已经直写 readings 的主路径：由 snapshot_runner 拉取新读数
    后调用本函数补判别。判别逻辑只此一份，ingest_reading 也走这里——避免
    "同一条闸门规则在两处各写一遍"而慢慢漂移。
    """
    t = triage_snapshot(r.h2, r.ch4, r.c2h6, r.c2h4, r.c2h2, oil_temp_abnormal)
    decision = "NORMAL" if t.decision == "CLEAR_NORMAL" else "REVIEW"
    diag_id = store.insert_diagnosis(
        company_id=r.company_id, station_id=r.station_id,
        transformer_id=r.transformer_id, run_ts=_now(),
        reading_ts=r.ts, job_type="snapshot", decision=decision, route=t.route,
        gate_stage="snapshot", suspected_type=None, reason=t.reason)
    if decision == "REVIEW":
        store.open_review(r.company_id, r.station_id, r.transformer_id, _now(),
                          diag_id, note=f"实时快照:{t.reason}")
    return {"decision": decision, "route": t.route, "reason": t.reason}


# ---- Q2：每日定时趋势复算（审慎结论）--------------------------------------
def run_daily_discrimination(store: SqliteStore, company_id: str,
                             station_id: str, transformer_id: str) -> Optional[dict]:
    """每日一次：拉该台历史 + 最新读数，跑完整方案。返回结论；数据不足则跳过。"""
    h = store.fetch_history(company_id, station_id, transformer_id)
    if h["latest"] is None or h["n"] < 8 * 96:   # 少于约8天历史，趋势判别意义不大
        return None
    lt = h["latest"]
    d = _scheme.diagnose(lt["h2"], lt["ch4"], lt["c2h6"], lt["c2h4"], lt["c2h2"],
                         history_gas=h["gas"], history_oil_temp=h["oil_temp"])
    diag_id = store.insert_diagnosis(
        company_id=company_id, station_id=station_id,
        transformer_id=transformer_id, run_ts=_now(),
        reading_ts=lt["ts"], job_type="daily", decision=d.decision, route=d.route,
        gate_stage=d.gate_stage, suspected_type=d.suspected_type, reason=d.reason)
    if d.decision == "REVIEW":
        store.open_review(company_id, station_id, transformer_id, _now(), diag_id,
                          note=f"每日复算:{d.reason}")
    # 注意：d.decision == "NORMAL" 时**什么都不做**，不碰 review_event（召回安全）。
    return {"decision": d.decision, "route": d.route,
            "suspected_type": d.suspected_type, "reason": d.reason}


def run_daily_all(store: SqliteStore) -> dict:
    """调度器每日调一次：遍历全部在册（公司,站点,变压器）。"""
    out = {}
    for company_id, station_id, transformer_id in store.list_devices():
        out[(company_id, station_id, transformer_id)] = run_daily_discrimination(
            store, company_id, station_id, transformer_id)
    return out


# ---- Q3：结果查看 ----------------------------------------------------------
def device_status(store: SqliteStore, company_id: str, station_id: str,
                  transformer_id: str) -> dict:
    return {"company_id": company_id, "station_id": station_id,
            "transformer_id": transformer_id,
            "latest_snapshot": store.latest_diagnosis(company_id, station_id,
                                                      transformer_id, "snapshot"),
            "latest_daily": store.latest_diagnosis(company_id, station_id,
                                                   transformer_id, "daily")}


def review_queue(store: SqliteStore) -> List[dict]:
    return store.open_review_queue()


# ===========================================================================
# 端到端演示：合成 15 分钟数据入库 -> 每日复算 -> 查复检队列 -> 人工确认关单
# ===========================================================================
def _demo():
    import os
    import numpy as np

    db = "pipeline/_demo.db"
    if os.path.exists(db):
        os.remove(db)
    store = SqliteStore(db)

    SPD = 96                       # 15分钟 -> 每天96点
    days = 40
    t0 = datetime.datetime(2026, 6, 1)

    def feed(company_id, station_id, transformer_id, h2_fn, temp_fn, seed):
        rng = np.random.default_rng(seed)
        n = days * SPD
        for i in range(n):
            tday = i / SPD
            ts = (t0 + datetime.timedelta(minutes=15 * i)).isoformat(timespec="seconds")
            h2 = max(0.0, float(h2_fn(tday) + rng.normal(0, 1.5)))
            store.insert_reading(Reading(company_id, station_id, transformer_id, ts,
                                         h2, 5.0, 3.0, 3.0, 0.0,
                                         float(temp_fn(tday) + rng.normal(0, 0.8))))
        return ts  # 最新时刻

    print("=" * 74)
    print("召回优先诊断流水线 端到端演示（SQLite，按 公司+站点+变压器 组织）")
    print("=" * 74)
    print(f"入库：DEMO-A 公司 / 站点 ST-01 下 2 台变压器 × {days}天 × 每15分钟 = 每台 {days*SPD} 条采样 ...")
    feed("DEMO-A", "ST-01", "T1", lambda d: 20 + 0 * d, lambda d: 55 + 0 * d, 1)      # 稳定正常
    feed("DEMO-A", "ST-01", "T2", lambda d: 20 + (85 - 20) * d / days,
         lambda d: 55 + 0 * d, 2)                                                     # 发展型局放
    # 另一套演示数据：同样的站点/变压器编号，靠 company_id 隔离，互不干扰
    feed("DEMO-B", "ST-01", "T1", lambda d: 20 + 0 * d, lambda d: 55 + 0 * d, 7)
    print(f"  在册（公司,站点,变压器）: {store.list_devices()}\n")

    # Q1：实时快照节拍——每来一条读数即时判别（这里演示一条高氢读数即时告警）
    live = Reading("DEMO-A", "ST-02", "T1",
                   (t0 + datetime.timedelta(days=days)).isoformat(timespec="seconds"),
                   h2=140.0, ch4=5.0, c2h6=3.0, c2h4=3.0, c2h2=0.0)
    snap = ingest_reading(store, live)
    print(f"实时 ingest_reading(DEMO-A/ST-02/T1, H2=140) -> {snap['decision']} / {snap['route']}  "
          f"{snap['reason']}")
    assert snap["decision"] == "REVIEW", "高氢单点应即时告警"
    print()

    # Q2：每日定时复算（调度器每天调一次 run_daily_all）
    print("每日定时复算 run_daily_all() 结果：")
    for (cid, sid, tid), res in run_daily_all(store).items():
        if res is None:
            print(f"  {cid}/{sid}/{tid}: 历史不足，跳过每日复算（实时快照仍在保护）")
            continue
        print(f"  {cid}/{sid}/{tid}: {res['decision']:6} 路由={res['route']:14} "
              f"分型={res['suspected_type']}  {res['reason']}")

    def in_queue(q, cid, sid, tid):
        return any(it["company_id"] == cid and it["station_id"] == sid
                   and it["transformer_id"] == tid for it in q)

    # Q3：查复检队列
    print("\n复检队列 review_queue()：")
    q = review_queue(store)
    for it in q:
        print(f"  [{it['item_id']}] {it['company_id']}/{it['station_id']}/"
              f"{it['transformer_id']} 开单于 {it['event_ts']}  {it['note']}")
    assert in_queue(q, "DEMO-A", "ST-01", "T2"), "DEMO-A/ST-01/T2 发展型局放必须进复检队列"
    assert not in_queue(q, "DEMO-A", "ST-01", "T1"), "DEMO-A/ST-01/T1 稳定正常不应进队列"
    assert not in_queue(q, "DEMO-B", "ST-01", "T1"), "DEMO-B 的同名台是正常数据，不应进队列"

    # 召回安全回归：再跑一次每日复算（正常台仍 NORMAL），队列里 T2 不能被洗掉
    run_daily_all(store)
    q2 = review_queue(store)
    assert in_queue(q2, "DEMO-A", "ST-01", "T2"), "复算判正常绝不能关掉已 OPEN 的复检项"
    print("\n召回安全回归：再次每日复算后，DEMO-A/ST-01/T2 仍在复检队列（NORMAL 不自动关单）-> OK")

    # 人工确认关单（唯一关单入口）——关掉 ST-01/T2 这一项
    item = next(it["item_id"] for it in q2
                if it["company_id"] == "DEMO-A" and it["station_id"] == "ST-01"
                and it["transformer_id"] == "T2")
    store.acknowledge(item, operator="张工", note="现场局放测试确认，已处理")
    remaining = [f"{it['company_id']}/{it['station_id']}/{it['transformer_id']}"
                 for it in review_queue(store)]
    print(f"\n人工确认 acknowledge('{item}') 后，复检队列剩余：{remaining}")
    assert "DEMO-A/ST-01/T2" not in remaining, "人工确认后 DEMO-A/ST-01/T2 应移出队列"

    # 设备状态查看
    print("\n设备状态 device_status('DEMO-A','ST-01','T2')：")
    st = device_status(store, "DEMO-A", "ST-01", "T2")
    print(f"  最新每日结论: {st['latest_daily']['decision']} / {st['latest_daily']['route']}")
    print("\n演示通过：入库 -> 定时复算 -> 复检队列 -> 召回安全 -> 人工关单 全链路 OK")
    store.close()
    os.remove(db)


if __name__ == "__main__":
    _demo()
