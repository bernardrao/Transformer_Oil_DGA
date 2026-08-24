"""
存储层（DAO）—— 召回优先诊断流水线的落地存储。

设计要点（务必保持，直接关系到"漏报清零"在持久化后仍成立）：
    1. **薄 DAO，可替换后端**：所有 SQL 都在本文件里，业务层（service.py）只调方法、
       不写 SQL。后期换 ClickHouse 只改本文件的实现，调用点不动。
    2. **数据按 公司(company) + 站点(station) + 变压器(transformer) 三级组织**：
       company_id 区分不同项目/演示数据集，站点下挂多台变压器，故
       (company_id, station_id, transformer_id) 一起构成一台设备的身份，三张表都带
       这三个字段，主键/索引都用它们加时间。
    3. **复检队列用"追加式状态事件"，不做原地 UPDATE**：
         · 每次"开单/人工确认"都是往 review_event 表 **追加一行**，从不改旧行；
         · 某复检项的"当前状态"= 该项最近一条事件的 status；
         · 这样 (a) SQLite→ClickHouse(MergeTree 不擅长原地更新) 迁移平滑；
           (b) "只有人工确认才能关单、日常复算判正常绝不自动关单" 这条召回安全
           性质自然成立——因为关单只有一个入口 acknowledge()，日常复算根本不写
           review_event。
    4. 诊断结果表带 job_type 列，让"实时快照告警"与"每日趋势复算"两种结论并存，
       互不覆盖。

三张表：
    readings        —— 每15分钟采样入口（Q1：数据入到哪里）
    diagnosis       —— 每次判别任务的结果（Q2 产出 / Q3 查看）
    review_event    —— 复检项的追加式状态流水（复检队列 = 最近状态为 OPEN 的项）
"""

import os
import sqlite3
import datetime
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

# 数据库位置：三级优先 —— 显式传参 > 环境变量 > 默认值。
# 采集器(C++)与本流水线(Python)可指向**同一个文件**共用（见类注释）。
DEFAULT_DB_PATH = os.environ.get("TRANSFORMER_DGA_DB", "pipeline/dga.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    company_id     TEXT NOT NULL,          -- 公司/项目（区分不同演示数据集）
    station_id     TEXT NOT NULL,          -- 站点编号
    transformer_id TEXT NOT NULL,          -- 变压器编号（站点内）
    ts             TEXT NOT NULL,          -- ISO8601，采样时刻
    h2  REAL, ch4 REAL, c2h6 REAL, c2h4 REAL, c2h2 REAL,
    -- ★co/co2 是可空的，不进"五气缺一整条丢弃"那条规则★（2026-08-03 追加）
    -- 它们是固体绝缘（纸）的指示气体，也是 TDCG 的第六个组分。加进硬性要求
    -- 会让 CO 传感器一坏，整台的气体行全部被丢 —— 凭空开出一条新的漏数通道，
    -- 而那五种气体明明是好的。缺失写 NULL，由用它们的判据各自"组分不全则不判"。
    co  REAL, co2 REAL,
    oil_temp       REAL,                   -- 油温（现场完整；无则 NULL）
    core_current   REAL,                   -- 铁芯接地电流（同一采样时刻；无则 NULL）
    clamp_current  REAL,                   -- 夹件接地电流（同一采样时刻；无则 NULL）
    PRIMARY KEY (company_id, station_id, transformer_id, ts)
);
CREATE INDEX IF NOT EXISTS idx_readings_dev_ts
    ON readings(company_id, station_id, transformer_id, ts);

CREATE TABLE IF NOT EXISTS diagnosis (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    company_id     TEXT NOT NULL,
    station_id     TEXT NOT NULL,
    transformer_id TEXT NOT NULL,
    run_ts         TEXT NOT NULL,          -- 判别任务运行时刻
    reading_ts     TEXT,                   -- 本次判别所依据的最新采样时刻
    job_type       TEXT NOT NULL,          -- 'snapshot'(实时) | 'daily'(每日趋势复算)
    decision       TEXT NOT NULL,          -- 'NORMAL' | 'REVIEW'
    route          TEXT,
    gate_stage     TEXT,
    suspected_type TEXT,
    reason         TEXT,
    h2_rate REAL, h2_dev_sigma REAL, temp_rate REAL   -- 趋势指标（快照为 NULL）
);
CREATE INDEX IF NOT EXISTS idx_diag_dev_run
    ON diagnosis(company_id, station_id, transformer_id, run_ts);

CREATE TABLE IF NOT EXISTS review_event (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id        TEXT NOT NULL,          -- 复检项生命周期标识（一项可有多行事件）
    company_id     TEXT NOT NULL,
    station_id     TEXT NOT NULL,
    transformer_id TEXT NOT NULL,
    event_ts       TEXT NOT NULL,
    status         TEXT NOT NULL,          -- 'OPEN' | 'ACK'(人工确认关单)
    diagnosis_id   INTEGER,                -- 触发/关联的 diagnosis.id
    operator       TEXT,                   -- ACK 的操作人（OPEN 由系统写）
    note           TEXT
);
CREATE INDEX IF NOT EXISTS idx_review_item ON review_event(item_id, event_ts);
CREATE INDEX IF NOT EXISTS idx_review_dev
    ON review_event(company_id, station_id, transformer_id, event_ts);

-- 北向上送水位线（结论上送 C）。name ∈ {'diagnosis','review_event'}，
-- cursor = 已被中心 broker 确认(PUBACK)的最大 id —— 连续前缀语义，见 result_uploader。
-- ★为什么不写进 meta 表★：meta 是 C++ 侧(cache_ring/ring_seq)的地盘；本流水线只碰
-- readings/diagnosis/review_event/upload_cursor，维持"写入方按表分离"这条并发前提。
CREATE TABLE IF NOT EXISTS upload_cursor (
    name    TEXT PRIMARY KEY,
    cursor  INTEGER NOT NULL DEFAULT 0
);
"""


@dataclass
class Reading:
    company_id: str
    station_id: str
    transformer_id: str
    ts: str
    h2: float
    ch4: float
    c2h6: float
    c2h4: float
    c2h2: float
    oil_temp: Optional[float] = None
    core_current: Optional[float] = None      # 同一采样时刻的铁芯接地电流
    clamp_current: Optional[float] = None     # 同一采样时刻的夹件接地电流
    # ★可空★ 固体绝缘指示气体，也是 TDCG 的第六个组分（见 SCHEMA 里的说明）。
    # 放在参数表末尾是有意的：位置参数的调用点（collector_bridge、各测试）不受影响。
    co: Optional[float] = None
    co2: Optional[float] = None


class SqliteStore:
    """薄 DAO。后期换 ClickHouse 时，实现同名方法即可，业务层不变。

    **与采集器共用同一个 SQLite 文件**（边缘侧一库到底）：
        · 采集器(industrial_collector)只建/写 cache、meta 两张表；
          本流水线只建/写 readings、diagnosis、review_event —— **表名不冲突**。
        · 两侧都用 WAL 模式：允许多进程并发读 + 写串行化，可安全共用一个文件。
        · 必须设 busy_timeout，否则并发写会直接抛 "database is locked"。
        · 采集器侧无 VACUUM/DROP，不会破坏本流水线的表。

    path 优先级：显式传参 > 环境变量 TRANSFORMER_DGA_DB > DEFAULT_DB_PATH。
    """

    def __init__(self, path: Optional[str] = None, busy_timeout_ms: int = 5000):
        self.path = path or DEFAULT_DB_PATH
        d = os.path.dirname(self.path)
        if d:
            os.makedirs(d, exist_ok=True)
        # check_same_thread=False：调度线程与 MQTT 回调线程可能不同线程
        self.conn = sqlite3.connect(self.path, timeout=busy_timeout_ms / 1000.0,
                                    check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        # WAL + busy_timeout：与采集器共用同一文件时的并发前提
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA synchronous=NORMAL;")
        self.conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)};")
        self.conn.executescript(SCHEMA)
        self._ensure_columns()
        self.conn.commit()

    def _ensure_columns(self) -> None:
        """老 readings 表（无电流列）补齐。CREATE TABLE IF NOT EXISTS 不会给已存在
        的表加列 —— 与 C++ dga_writer.ensureColumns() 同一职责。谁先启动谁补，
        两边都幂等。已有行新列为 NULL（当时无此数据，NULL=缺失，绝不补 0）。
        ★与 C++ 侧的 kSchema/ensureColumns 是两份手写副本，改一处必须同步另一处★
        """
        have = {row[1] for row in self.conn.execute("PRAGMA table_info(readings)")}
        for col in ("core_current", "clamp_current", "co", "co2"):
            if col not in have:
                self.conn.execute(f"ALTER TABLE readings ADD COLUMN {col} REAL")

    # ---- Q1：15分钟采样入口 ------------------------------------------------
    def insert_reading(self, r: Reading) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO readings"
            "(company_id,station_id,transformer_id,ts,h2,ch4,c2h6,c2h4,c2h2,"
            "co,co2,oil_temp,core_current,clamp_current)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (r.company_id, r.station_id, r.transformer_id, r.ts,
             r.h2, r.ch4, r.c2h6, r.c2h4, r.c2h2,
             r.co, r.co2, r.oil_temp, r.core_current, r.clamp_current),
        )
        self.conn.commit()

    def fetch_history(self, company_id: str, station_id: str,
                      transformer_id: str) -> Dict[str, object]:
        """取该台全部历史，整理成 discriminate 需要的列式序列 + 最新一条读数。"""
        rows = self.conn.execute(
            "SELECT * FROM readings WHERE company_id=? AND station_id=? "
            "AND transformer_id=? ORDER BY ts",
            (company_id, station_id, transformer_id)).fetchall()
        gas = {"H2":   [row["h2"]   for row in rows],
               "CH4":  [row["ch4"]  for row in rows],
               "C2H6": [row["c2h6"] for row in rows],
               "C2H4": [row["c2h4"] for row in rows],
               "C2H2": [row["c2h2"] for row in rows]}
        oil_temp = [row["oil_temp"] for row in rows]
        has_temp = len(oil_temp) > 0 and all(v is not None for v in oil_temp)
        latest = dict(rows[-1]) if rows else None
        return {"gas": gas, "oil_temp": oil_temp if has_temp else None,
                "latest": latest, "n": len(rows)}

    def list_devices(self) -> List[Tuple[str, str, str]]:
        """在册设备清单：[(company_id, station_id, transformer_id), ...]。"""
        rows = self.conn.execute(
            "SELECT DISTINCT company_id, station_id, transformer_id FROM readings "
            "ORDER BY company_id, station_id, transformer_id").fetchall()
        return [(r["company_id"], r["station_id"], r["transformer_id"]) for r in rows]

    # ---- Q2/Q3：诊断结果 ---------------------------------------------------
    def insert_diagnosis(self, **cols) -> int:
        keys = ("company_id", "station_id", "transformer_id", "run_ts", "reading_ts", "job_type",
                "decision", "route", "gate_stage", "suspected_type", "reason",
                "h2_rate", "h2_dev_sigma", "temp_rate")
        vals = [cols.get(k) for k in keys]
        cur = self.conn.execute(
            f"INSERT INTO diagnosis({','.join(keys)}) VALUES ({','.join('?'*len(keys))})",
            vals)
        self.conn.commit()
        return cur.lastrowid

    def latest_diagnosis(self, company_id: str, station_id: str, transformer_id: str,
                         job_type: Optional[str] = None) -> Optional[dict]:
        sql = ("SELECT * FROM diagnosis WHERE company_id=? AND station_id=? "
               "AND transformer_id=?"
               + (" AND job_type=?" if job_type else "")
               + " ORDER BY run_ts DESC, id DESC LIMIT 1")
        args = (company_id, station_id, transformer_id) + ((job_type,) if job_type else ())
        row = self.conn.execute(sql, args).fetchone()
        return dict(row) if row else None

    # ---- 复检队列（追加式状态事件）----------------------------------------
    def _open_item_for(self, company_id: str, station_id: str,
                       transformer_id: str) -> Optional[str]:
        """返回该台当前处于 OPEN 的复检项 item_id；无则 None。"""
        row = self.conn.execute(
            "SELECT item_id, status FROM review_event "
            "WHERE company_id=? AND station_id=? AND transformer_id=? "
            "ORDER BY event_ts DESC, id DESC LIMIT 1",
            (company_id, station_id, transformer_id)).fetchone()
        return row["item_id"] if row and row["status"] == "OPEN" else None

    def open_review(self, company_id: str, station_id: str, transformer_id: str,
                    run_ts: str, diagnosis_id: int, note: str = "") -> str:
        """开复检单。若该台已有 OPEN 项则复用（不重复开单），只有人工 ACK 能关单。"""
        existing = self._open_item_for(company_id, station_id, transformer_id)
        if existing:
            return existing                      # 已在复检中，不重复开单
        item_id = f"{company_id}/{station_id}/{transformer_id}#{run_ts}"
        self.conn.execute(
            "INSERT INTO review_event"
            "(item_id,company_id,station_id,transformer_id,event_ts,status,diagnosis_id,note)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (item_id, company_id, station_id, transformer_id, run_ts, "OPEN",
             diagnosis_id, note))
        self.conn.commit()
        return item_id

    def acknowledge(self, item_id: str, operator: str, note: str = "") -> None:
        """人工确认关单——唯一的关单入口（追加一条 ACK 事件，不改旧行）。"""
        dev = self.conn.execute(
            "SELECT company_id, station_id, transformer_id FROM review_event "
            "WHERE item_id=? LIMIT 1", (item_id,)).fetchone()
        if dev is None:
            raise ValueError(f"未知复检项: {item_id}")
        self.conn.execute(
            "INSERT INTO review_event"
            "(item_id,company_id,station_id,transformer_id,event_ts,status,operator,note)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (item_id, dev["company_id"], dev["station_id"], dev["transformer_id"],
             datetime.datetime.now().isoformat(timespec="seconds"), "ACK", operator, note))
        self.conn.commit()

    def open_review_queue(self) -> List[dict]:
        """复检队列 = 每个复检项取最近事件，保留最近状态为 OPEN 的项。"""
        rows = self.conn.execute("""
            SELECT re.* FROM review_event re
            JOIN (SELECT item_id, MAX(id) AS mid FROM review_event GROUP BY item_id) last
              ON re.id = last.mid
            WHERE re.status = 'OPEN'
            ORDER BY re.company_id, re.station_id, re.transformer_id, re.event_ts
        """).fetchall()
        return [dict(r) for r in rows]

    # ---- 北向上送水位线（结论上送 C）--------------------------------------
    def upload_cursor(self, name: str) -> Optional[int]:
        """已确认送达中心的最大 id。返回 None = **从未配置上送**（与"已配置但还没送成
        功(=0)"必须分开）：前者 purge 不施加水位线约束，后者一行都不能删。"""
        row = self.conn.execute(
            "SELECT cursor FROM upload_cursor WHERE name=?", (name,)).fetchone()
        return int(row["cursor"]) if row else None

    def set_upload_cursor(self, name: str, cursor: int) -> None:
        """★只在整块 PUBACK 确认后调用★（见 result_uploader.doc）。单调不回退。"""
        self.conn.execute(
            "INSERT INTO upload_cursor(name,cursor) VALUES(?,?) "
            "ON CONFLICT(name) DO UPDATE SET cursor=MAX(cursor,excluded.cursor)",
            (name, int(cursor)))
        self.conn.commit()

    def fetch_for_upload(self, table: str, cursor: int, limit: int) -> List[dict]:
        """取 id > cursor 的待上送行（按 id 升序）。表名白名单，杜绝拼接注入。"""
        if table not in ("diagnosis", "review_event"):
            raise ValueError(f"不可上送的表: {table}")
        rows = self.conn.execute(
            f"SELECT * FROM {table} WHERE id>? ORDER BY id ASC LIMIT ?",
            (int(cursor), int(limit))).fetchall()
        return [dict(r) for r in rows]

    # ---- 边缘端留存清理 ----------------------------------------------------
    def purge(self, retention_days: float = 7.0,
              max_rows_per_device: int = 0) -> dict:
        """删除超期的 readings 与对应 diagnosis，控制边缘端磁盘。

        **为什么边缘只留几天是安全的**：长周期(趋势)诊断放在中心侧大服务器上跑，
        边缘只负责实时快照判别——快照判别只看单点、不需要历史。历史由北向 MQTT
        送到中心留存。(run_daily_discrimination 的逻辑保留不动，边缘上历史不足时
        它本来就返回 None；将来整体搬到数据中心。)

        ★★ 三条不可违反的规则（都直接关系到"漏报清零"）★★

        1. **仍处于 OPEN 的复检单所引用的 diagnosis 行，无论多老都不删。**
           /api/diagnosis 是靠 review_event.diagnosis_id 反查明细的，删掉等于把
           一张还挂着的告警删成了空壳。

        2. **review_event 一行都不动。** 它是追加式审计流水，体积极小(一台一次
           故障才两行)，没有清理的必要。删掉一条 OPEN 事件 = 凭空关掉一张复检
           单 = 直接制造漏报。

        4. **未上送到中心的 diagnosis 行，一行都不删。**（结论上送 C 的水位线）
           中心宕机/断网超过保留期时，若照常按时间删，结论就在"还没送出去"的状态下
           被永久删除，中心永远收不到、也没有任何报错 —— 与北向 cache_ring 覆写未上送
           数据同类的静默丢失。故删除条件额外加 `id <= 已确认送达的最大 id`。
           ★注意区分两种状态★：`upload_cursor()` 返回 None = 从未配置上送（保持原
           行为，否则没接中心的现场会因此永不清理、磁盘涨死）；返回 0 = 已配置但一条
           都还没送成功 → 一行都不能删。

        3. **readings 与 diagnosis 必须同进同退。** snapshot_runner 是靠
           diagnosis 里的 MAX(reading_ts) 判断"哪些读数还没判"的；若某条 reading
           活得比它的 diagnosis 行久，就会被当成"从没判过"而重判，进而把人工已
           经 ACK 掉的复检单重新开出来。所以下面用**同一个 per-device 截止点**
           删两张表，绝不各删各的。

        时区（同样会咬人）：readings.ts / diagnosis.reading_ts 是 C++ 写的 **UTC
        带 Z**；diagnosis.run_ts / review_event.event_ts 是 Python 写的**本地时间**。
        两者差一个时区偏移，所以这里一律用 UTC 截止点，且 diagnosis 只按
        reading_ts 比较——★不要改成 run_ts★，那是本地时间，会错整整一个时区。

        max_rows_per_device: >0 时作为兜底行数上限（保留最新 N 条）。清理进程若
        挂掉就没人删了，行数上限是第二道防线，与 DataCache 的 max_rows 同思路。

        注意：SQLite 的 DELETE **不会让文件变小**，只是把页面释放供后续写入复用
        ——库会稳定在一个大小不再涨，而不是缩回去。VACUUM 才会真正回收，但它要
        全库加锁，不适合在多进程共用的活库上跑。
        """
        cutoff = (datetime.datetime.utcnow()
                  - datetime.timedelta(days=retention_days)
                  ).isoformat(timespec="milliseconds") + "Z"

        # 规则1：当前 OPEN 的复检单所引用的 diagnosis.id —— 保护名单
        protected = {r["diagnosis_id"] for r in self.conn.execute("""
            SELECT re.diagnosis_id FROM review_event re
            JOIN (SELECT item_id, MAX(id) AS mid FROM review_event GROUP BY item_id) last
              ON re.id = last.mid
            WHERE re.status = 'OPEN' AND re.diagnosis_id IS NOT NULL
        """).fetchall()}

        # 规则4：北向上送水位线。None=未配置上送(不加约束)；有值=只删已确认送达的。
        up_cursor = self.upload_cursor("diagnosis")

        stats = {"readings": 0, "diagnosis": 0, "cutoff": cutoff,
                 "protected": len(protected), "upload_cursor": up_cursor}

        for company_id, station_id, transformer_id in self.list_devices():
            dev = (company_id, station_id, transformer_id)
            # 规则3：先算出这台的**唯一**截止点 —— 时间截止与行数上限取更严的那个
            eff = cutoff
            if max_rows_per_device > 0:
                # OFFSET N-1 取"第 N 新"的那条，配合下面的 ts<eff（严格小于）
                # 正好留下最新 N 条。★用 OFFSET N 会多留一条★
                # 严格小于是有意的：ts 撞车时宁可多留，不可多删。
                row = self.conn.execute(
                    "SELECT ts FROM readings WHERE company_id=? AND station_id=? "
                    "AND transformer_id=? ORDER BY ts DESC LIMIT 1 OFFSET ?",
                    dev + (max(0, max_rows_per_device - 1),)).fetchone()
                if row and row["ts"] > eff:
                    eff = row["ts"]        # 行数超限，比时间截止更靠后

            cur = self.conn.execute(
                "DELETE FROM readings WHERE company_id=? AND station_id=? "
                "AND transformer_id=? AND ts<?", dev + (eff,))
            stats["readings"] += cur.rowcount

            # 同一个 eff 删 diagnosis（规则3），跳过保护名单（规则1）。
            # reading_ts IS NULL 的行保守起见不删。
            sql = ("DELETE FROM diagnosis WHERE company_id=? AND station_id=? "
                   "AND transformer_id=? AND reading_ts IS NOT NULL AND reading_ts<?")
            args = dev + (eff,)
            if up_cursor is not None:          # 规则4：未上送的不删
                sql += " AND id<=?"
                args += (up_cursor,)
            if protected:
                sql += f" AND id NOT IN ({','.join('?' * len(protected))})"
                args += tuple(protected)
            cur = self.conn.execute(sql, args)
            stats["diagnosis"] += cur.rowcount

        self.conn.commit()
        return stats

    def close(self):
        self.conn.close()
