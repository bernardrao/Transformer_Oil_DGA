"""
common/db.py — ClickHouse 只读访问层（全局，所有页面共用）

## ★三条硬规矩，写任何新查询前先读★

1. **不许扫历史表**
   总览类查询一律走 `center.current_state` / `center.current_diagnosis`
   （每台恰好一行，见 `center_sink/clickhouse/schema_current.sql`）。
   对 `center.readings` 做"每台取最新一行"是**全表扫**：实测 3 台/6 天就要读
   273,005 行、164ms；3000 台/3 年外推 ≈ 189 秒。★而这在 3 台上完全看不出来★——
   功能测试全绿，到现场才炸。
   判据：**任何查询的读取行数应随"变压器台数"增长，而不是随"历史长度"增长。**

2. **所有查询必须收 company 作用域**
   公司-站点-变压器是天然的权限边界。现在只有一家公司，但参数从第一天就穿进来，
   否则日后加鉴权要回头改每一条 SQL。作用域的**取得**在 `common/scope.py`，
   本文件只负责把它拼进 WHERE。

3. **时间过滤/排序绝不能用 run_ts / event_ts**
   它们是边缘 Python 写的**本地时间字符串**（`reading_ts` / `ts` 才是 C++ 的 UTC）。
   跨时区、跨边缘都不可比。要按时间排序用 `ingest_ts`（中心接收时刻，UTC）或 `ts`。
   ★也不要用 `edge_id` 排序★——它是每个边缘各自的自增序列，多边缘不可比。
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

CH_URL = os.environ.get("CLICKHOUSE_URL", "http://localhost:8123")
CH_USER = os.environ.get("CLICKHOUSE_USER", "default")
CH_PASSWORD = os.environ.get("CLICKHOUSE_PASSWORD", "")
CH_DB = os.environ.get("CLICKHOUSE_DB", "center")

_SETTINGS = {
    # 21.8 的窗口函数（报警 SOE 用 lagInFrame）是实验特性，读也要带开关
    "allow_experimental_window_functions": "1",
    # ★64 位整数不要加引号★ ClickHouse 默认把 UInt64/Int64 输出成 **字符串**
    # （避免 JS 的 2^53 精度问题）。于是 count() 回来是 "3" 而不是 3 ——
    # 前端 `if (n > 0)`、`a + b` 全部静默出错（"3" > 0 是 false，"3"+"1" 是 "31"）。
    # 本项目的 64 位值只有计数和 edge_id，都远不到 2^53，关掉更安全。
    "output_format_json_quote_64bit_integers": "0",
}

# 任何分页端点的硬上限。★没有"全部返回"的接口★——3000 台的 SOE 事件流一天就能
# 淹掉浏览器（demo 里单台六天就 16,296 条）。
MAX_LIMIT = 500


class QueryError(RuntimeError):
    """ClickHouse 侧的失败。★路由层必须把它变成 503，绝不能吞成空数据★
       —— 空数据和"查不到"在界面上长得一样，含义却天差地别。"""


def run(sql: str, params: Optional[Dict[str, Any]] = None) -> List[Dict]:
    """执行查询，返回 dict 列表（JSONEachRow）。"""
    q = dict(_SETTINGS)
    q.update({"database": CH_DB, "user": CH_USER, "password": CH_PASSWORD})
    # ClickHouse 的服务端参数化：{name:Type}，由服务端做转义 —— ★不要字符串拼接★
    for k, v in (params or {}).items():
        q[f"param_{k}"] = str(v)
    url = CH_URL + "/?" + urllib.parse.urlencode(q)
    body = (sql.rstrip().rstrip(";") + " FORMAT JSONEachRow").encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise QueryError(e.read().decode("utf-8", "replace")[:500]) from e
    except Exception as e:                     # 连不上 ClickHouse
        raise QueryError(f"ClickHouse 不可达: {e}") from e
    return [json.loads(ln) for ln in text.splitlines() if ln.strip()]


def where_company(company: Optional[str], alias: str = "") -> tuple:
    """公司过滤片段 + 参数。company=None → 不过滤（★仅在显式打开跨公司查询时★）。"""
    p = f"{alias}." if alias else ""
    if not company:
        return "1", {}
    return f"{p}company_id = {{company:String}}", {"company": company}


def clamp(n: Any, default: int, hi: int = MAX_LIMIT) -> int:
    try:
        v = int(n)
    except (TypeError, ValueError):
        return default
    return max(1, min(v, hi))
