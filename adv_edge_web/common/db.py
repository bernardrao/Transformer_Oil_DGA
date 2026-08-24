"""adv_edge_web 的数据访问层 —— 只读边缘 SQLite（stack.db）。

═══════════════════════════════════════════════════════════════════════════
 ★三条硬约束★（与 center_web/common/db.py 同构，但判据不同）
═══════════════════════════════════════════════════════════════════════════

1. **只读，绝不写**。单一事实源是采集器与 edge_diagnose，本进程是旁观者。
   连接一律 `file:...?mode=ro`。写会破坏 [[依赖方向铁律]]：页面挂了不该影响采集。

2. **读取行数随"请求的时间窗"增长，不随环容量增长**。
   中心侧的判据是"随台数不随历史长度"，边缘不一样：本机就几台，
   但 `cache_ring` 是 300 万行的环。所以每条查询都必须
   **同时**带时间窗（或 seq 上界）**和** LIMIT，靠 `idx_ring_seq` 倒序早停。
   ★别写 `GROUP BY device_id` 求最新★ —— 那是整环扫描。

3. **缺失就是缺失，绝不补 0**。`cache_ring` 里 NULL 表示该点没采到，
   0 是一个有意义的测量值。把"没测到"显示成 0，越限判断会凭空多出一个正常读数。

═══════════════════════════════════════════════════════════════════════════
 为什么趋势可以直接查 cache_ring（而不是新建一张历史表）
═══════════════════════════════════════════════════════════════════════════
`readings` 表是 IEC 60599 诊断的输入，**刻意很窄**（五种气体 + 油温 + 铁芯/夹件），
没有 v4 那批预留位（绕组温度/环境温湿度/负荷）。而 `cache_ring` 按
`meta.cache_columns` 冻结清单建列，**新点位自动有列**。

容量核算（2026-07-31）：`cache.max_rows = 3_000_000`，
且 `cache.retention_hours` 是**已知死字段**（见 `cache_hotcfg.h:81`，只打印不生效），
所以环的真实深度就是 max_rows：
  · 演示节拍（3 台约 47,760 行/天）→ 约 **63 天**
  · 生产节拍（15 分钟 × 3 台 = 288 行/天）→ 数千天
参考界面最长的历史窗口是"最近一个月"，两种节拍都远远够。
★所以标量部分不需要新建历史表★（局放/振动是另一回事，它们要单独建表）。
"""

import os
import sqlite3
from typing import Any, Dict, List, Optional

DB_PATH = os.environ.get("ADV_EDGE_DB", "/projects/91_transformer_algorithm/run/stack.db")

# 单次查询返回行数上限。趋势图再密也不需要更多点，而这是防"整环扫描"的最后一道闸。
MAX_LIMIT = 2000


class QueryError(RuntimeError):
    """数据源不可用。★必须让它冒到 503，不许吞掉返回空数据★"""


def _connect() -> sqlite3.Connection:
    if not os.path.exists(DB_PATH):
        raise QueryError(f"边缘数据库不存在：{DB_PATH}")
    # ★mode=ro★ 只读打开。采集器用 WAL（已确认 journal_mode=wal），
    # 读写互不阻塞 —— 否则一个慢查询会卡住采集器的写入，进而拖垮北向。
    uri = f"file:{DB_PATH}?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5.0)
    con.row_factory = sqlite3.Row
    return con


def connection() -> sqlite3.Connection:
    """一条**只读**连接，给需要自带游标的调用方（用完自己 close）。

    ★存在的唯一理由：复用 edge_diagnose 的判据函数★
    `api/diag.py` 要调 `rate_baseline.evaluate_device`，那个函数签名收的是一个
    带 `.conn` 的 store。若为此在 web 进程里 new 一个 `SqliteStore`，就会多出
    一条**读写**句柄（它还会 makedirs），与采集器/判别服务抢锁 —— 而 web 是
    最容易被反复刷新的那个。这里给的是同一条 `mode=ro` 连接，
    ★写操作会当场抛 readonly，而不是静默污染现场库★。

    普通查询一律用 `run()`，别用这个 —— 它把连接生命周期交给了调用方。
    """
    try:
        return _connect()
    except QueryError:
        raise
    except Exception as e:  # noqa: BLE001
        raise QueryError(f"打开边缘数据库失败：{e}") from e


def run(sql: str, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    try:
        con = _connect()
    except QueryError:
        raise
    except Exception as e:  # noqa: BLE001
        raise QueryError(f"打开边缘数据库失败：{e}") from e
    try:
        cur = con.execute(sql, params or {})
        return [dict(r) for r in cur.fetchall()]
    except sqlite3.Error as e:
        raise QueryError(f"查询失败：{e}") from e
    finally:
        con.close()


def clamp(n: Any, default: int, hi: int = MAX_LIMIT) -> int:
    try:
        v = int(n)
    except (TypeError, ValueError):
        return default
    return max(1, min(v, hi))


def ring_columns() -> List[str]:
    """环的冻结列清单（运行期唯一权威 = meta.cache_columns）。

    ★不要从 CORE_POINTS 之类的常量重建★ —— 每个盒子的清单可能不同
    （升级前追加过配置测点的盒子，新核心量排在它们后面）。
    权威永远是这张表自己写下的那一份。
    """
    rows = run("SELECT value FROM meta WHERE key='cache_columns'")
    if not rows:
        raise QueryError("meta.cache_columns 不存在，无法确定测点列")
    import json
    return json.loads(rows[0]["value"])


def has_column(name: str) -> bool:
    return name in ring_columns()
