"""诊断 —— 三比值 + 产气速率 + 最近一次判别结论 + 未关闭复检单。

═══════════════════════════════════════════════════════════════════════════
★本页一行判据都不自己写★
═══════════════════════════════════════════════════════════════════════════
三比值走 `shared.iec60599_table.get_fault_code`，速率走
`edge_diagnose.pipeline.rate_baseline.evaluate_device` —— 与**真正在跑的那条
判别流水线是同一份代码**，不是照它重写一遍。

理由见 `common/alerts.py` 顶部那段：柱子上色不得不写第二份报警评估器，
于是就得配一个 `cross_check()` 天天对账。那是**没有办法时的办法**，不是范式。
这里有办法：判据是纯函数 + 只读查询，直接调即可。
★谁要在这个文件里 `r1 = c2h2 / c2h4` 手算一遍，就是在造第三份口径★ ——
它会和流水线在边界上分叉（EPS 取值、四舍五入、缺值语义），
而分叉的表现是"页面说 T2、复检单说 D1"，没有任何报错。

═══════════════════════════════════════════════════════════════════════════
★只读，而且必须只读★
═══════════════════════════════════════════════════════════════════════════
`SqliteStore` 会以**读写**方式开库、还会 `makedirs`。web 进程不该持有写句柄：
本服务与采集器、判别服务共用一个 stack.db，多一个写句柄就多一份锁竞争，
而 web 是最容易被人反复刷新的那个。

所以这里用 `_ReadOnlyStore` 这个鸭子类型的壳：只提供 `.conn`，指向
`common/db.py` 那条 `mode=ro` 的连接。`evaluate_device` 全程只用 `store.conn`
做 SELECT（`_latest_reading` / `_baseline_near`），不写库 —— 已逐行确认。
★哪天 evaluate_device 开始写库，这里会立刻抛 readonly 错误，而不是静默污染★，
这正是要的：只读连接是护栏，不是巧合。

═══════════════════════════════════════════════════════════════════════════
★"没判过"与"判过且正常"必须分开★
═══════════════════════════════════════════════════════════════════════════
三比值有一个非常容易被误读的返回值：`get_fault_code` 返回 `None` 的含义是
**"三个比值不落在表里任何一条规则上"**，不是"确认正常"（那个函数的 docstring
自己写了这句）。低浓度样本尤其常见 —— 五种气体都接近 0 时，比值是 0/0 的
噪声，落不进任何区间。
所以本页把它显式渲染成「比值法未给出倾向」并附上原因，
★绝不显示成"正常"★。同理，速率没有基线时是"不可判"不是"没超标"。
"""
import datetime
import os
from typing import Any, Dict, List, Optional

from ..common import db
from ..common.route import api, page_blueprint
from ..common.scope import identity_of, scope_device

from edge_diagnose.models.recall_first_triage import _ratios as triage_ratios
from edge_diagnose.pipeline import rate_baseline as RB
from shared.iec60599_table import get_fault_code

bp = page_blueprint("diag")

#: 三比值的输入。★五种必须齐★ —— 缺一条比值就不成立（见 api/gas.py 同一条注释）。
RATIO_GASES = ("h2", "ch4", "c2h6", "c2h4", "c2h2")

#: IEC 60599 故障编码 → 中文。★措辞与 edge_diagnose 的判别报告保持一致★，
#: 同一个 T2 在页面上和复检单上叫两个名字，值班员会以为是两回事。
FAULT_NAMES: Dict[str, str] = {
    "PD": "局部放电",
    "D1": "低能放电",
    "D2": "高能放电",
    "T1": "低温过热（<300℃）",
    "T2": "中温过热（300–700℃）",
    "T3": "高温过热（>700℃）",
}

#: 运行中的 stack.json（速率阈值与铭牌油量都在里面）。
#: ★与采集器同一份配置★ —— 另开一份"页面用的阈值"就是第二个真源。
CONFIG_PATH = os.environ.get(
    "ADV_EDGE_STACK_JSON", "/projects/91_transformer_algorithm/run/stack.json")


class _ReadOnlyStore:
    """`evaluate_device` 只用 `store.conn`，这里就只给它 `.conn`。

    ★不要图省事直接 `SqliteStore(path)`★ —— 那是读写连接，理由见文件头。
    """

    def __init__(self, conn):
        self.conn = conn


def _ratios(row: Dict[str, Any]) -> Dict[str, Any]:
    """三比值 + 编码。任一气体缺失 → 明说"不可判"，不拿 0 顶上。

    ★缺值填 0 会静默造出一个结论★：c2h4 缺失时 `c2h2/0` 被 EPS 兜成一个巨大的
    r1，落进 D2（高能放电）——一台只是某个通道没采到的机器，页面上写着"高能放电"。
    """
    missing = [g for g in RATIO_GASES if row.get(g) is None]
    if missing:
        return {"available": False, "reason": f"缺 {'/'.join(missing)}，比值不成立",
                "r1": None, "r2": None, "r3": None, "code": None, "name": None}

    vals = {g: float(row[g]) for g in RATIO_GASES}
    # ★调 edge_diagnose 的那份，别在这里重算★（见文件头）
    # 它叫 `_ratios`（下划线私有）。★宁可 import 一个私有名，也不复制三行公式★ ——
    # 复制出来的那份会在 EPS 取值上与流水线分叉，而分叉不报错。
    # 它若哪天改名，这里是 ImportError（当场炸），不是静默不一致。
    r1, r2, r3 = triage_ratios(vals["h2"], vals["ch4"], vals["c2h6"],
                               vals["c2h4"], vals["c2h2"])
    code = get_fault_code(r1, r2, r3)
    return {
        "available": True, "reason": "",
        "r1": r1, "r2": r2, "r3": r3,
        "code": code,
        # ★code 为 None 不是"正常"★ 见文件头。名字也不能编一个"正常"出来。
        "name": FAULT_NAMES.get(code) if code else None,
        "inputs": vals,
    }


def _rates(dev_identity) -> Dict[str, Any]:
    """四个窗口的速率判据，整份交给流水线算。"""
    try:
        cfg = RB.load_rate_limits(CONFIG_PATH)
        cfg["nameplates"] = RB.load_nameplates(CONFIG_PATH)
    except Exception as e:                       # 配置缺失/自相矛盾
        # ★声明式不可用★：说清为什么，不要返回一堆空窗口伪装成"都没超标"
        return {"available": False, "reason": f"速率阈值配置读不出来：{e}"}

    con = db.connection()
    try:
        # ★gas_baseline 是留存定时器第一次跑时才建的表★，只读连接建不了它。
        # 新装的盒子在第一次触发前没有这张表，evaluate_device 会抛
        # "no such table" 让整页 500。缺表 = 还没有任何基线 = "不可判"，
        # 不是"没超标"，也不是服务器错误 —— 如实说明并告知何时会有。
        has = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='gas_baseline'").fetchone()
        if not has:
            return {"available": False,
                    "reason": "速率基线表尚未建立（留存定时器 dga-rate-baseline 还没跑过）；"
                              "此前速率判据不可判，不代表没超标"}
        return RB.evaluate_device(_ReadOnlyStore(con), tuple(dev_identity), cfg)
    finally:
        con.close()


@bp.get("/api/diag")
@api
def diag():
    dev = scope_device()
    ident = identity_of(dev)

    row = db.run(
        "SELECT * FROM readings WHERE company_id = :c AND station_id = :s "
        "AND transformer_id = :t ORDER BY ts DESC LIMIT 1",
        {"c": ident[0], "s": ident[1], "t": ident[2]})
    latest = row[0] if row else {}

    # 最近一次判别结论。★可以为 null，界面必须显示"暂无结论"而不是"正常"★
    diag_rows = db.run(
        "SELECT run_ts, reading_ts, job_type, decision, route, gate_stage, "
        "       suspected_type, reason, h2_rate, h2_dev_sigma, temp_rate "
        "FROM diagnosis WHERE transformer_id = :t ORDER BY id DESC LIMIT 1",
        {"t": ident[2]})

    # 未关闭的复检单 —— ★速率判据的结论只在这里露头★（不占报警掩码的位，
    # 理由见 rate_baseline.py 顶部那一大段）。页面不列它就等于把速率结论藏了。
    #
    # ★口径与 /api/home 逐字一致：`status != 'CLOSED'`★
    # 不要写成 `status = 'OPEN'` —— 表里现有的状态是 OPEN / ACK，将来多一个
    # 中间态（比如 'PENDING'）时，`= 'OPEN'` 会把它**漏掉**而 `!= 'CLOSED'`
    # 会把它算进未关单。两处口径不同的表现是：首页角标写着 3 张、
    # 点进诊断页只列出 1 张，而没有任何报错。
    reviews = db.run(
        "SELECT id, item_id, event_ts, status, diagnosis_id, operator, note "
        "FROM review_event WHERE transformer_id = :t AND status != 'CLOSED' "
        "ORDER BY id DESC LIMIT 20",
        {"t": ident[2]})

    return {
        "device": dev,
        "reading_ts": latest.get("ts"),
        "ratios": _ratios(latest),
        "rates": _rates(ident),
        "latest_diagnosis": diag_rows[0] if diag_rows else None,
        "open_reviews": reviews,
    }
