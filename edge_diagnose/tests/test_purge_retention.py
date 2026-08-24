"""留存清理的召回安全回归测试。

验证 storage.purge() 的三条不可违反规则 + 时区正确性。
用 UTC 带 Z 的 ts（与 C++ DgaWriter 写入格式一致），不是本地时间。
"""
import datetime
import os
import tempfile
import sys

import os as _os, sys as _sys
# 仓库根 = 本文件上两级(<repo>/<模块>/tests/x.py)。★用绝对路径★
# 原先是 sys.path.insert(0, "..")，依赖当前工作目录 —— 换个目录跑就 ImportError。
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.dirname(_os.path.abspath(__file__)))))
from edge_diagnose.pipeline.service import record_snapshot          # noqa: E402
from edge_diagnose.pipeline.snapshot_runner import run_once         # noqa: E402
from edge_diagnose.pipeline.storage import Reading, SqliteStore     # noqa: E402

DB = os.path.join(tempfile.gettempdir(), "_purge_retention_test.db")
if os.path.exists(DB):
    os.remove(DB)
store = SqliteStore(DB)

UTC = datetime.datetime.utcnow()


def ts(days_ago, sec=0):
    """UTC 带 Z —— 与 C++ 侧格式一致"""
    t = UTC - datetime.timedelta(days=days_ago, seconds=sec)
    return t.isoformat(timespec="milliseconds") + "Z"


def rd(tid, days_ago, sec=0, c2h2=0.0, h2=20.0):
    return Reading("DEMO-A", "ST-01", tid, ts(days_ago, sec),
                   h2=h2, ch4=6.0, c2h6=3.0, c2h4=2.0, c2h2=c2h2, oil_temp=55.0)


print("=" * 70)
print("留存清理 召回安全回归")
print("=" * 70)

# ── 布数据：T1 正常台（20天前~今天），T2 有一条 20 天前的放电读数 ──
for d in (20, 15, 10, 6, 3, 1, 0):
    store.insert_reading(rd("T1", d))
store.insert_reading(rd("T2", 20, c2h2=5.0, h2=150.0))   # 老的放电 -> 会开复检单
store.insert_reading(rd("T2", 1))                        # 新的正常读数

s = run_once(store, verbose=False)
print(f"\n初判: {s['judged']} 条 (正常 {s['normal']} / 复检 {s['review']})")

q = store.open_review_queue()
assert len(q) == 1 and q[0]["transformer_id"] == "T2", f"应有一张 T2 复检单: {q}"
old_diag_id = q[0]["diagnosis_id"]
print(f"T2 复检单已开: item={q[0]['item_id']} -> diagnosis.id={old_diag_id}")

n_read0 = store.conn.execute("select count(*) from readings").fetchone()[0]
n_diag0 = store.conn.execute("select count(*) from diagnosis").fetchone()[0]
n_rev0 = store.conn.execute("select count(*) from review_event").fetchone()[0]
print(f"清理前: readings={n_read0} diagnosis={n_diag0} review_event={n_rev0}")

# ── 清理：保留 7 天 ──
p = store.purge(retention_days=7.0)
print(f"\npurge(7天) -> readings -{p['readings']}, diagnosis -{p['diagnosis']}, "
      f"保护 {p['protected']} 条")

# 规则1：OPEN 复检单引用的老 diagnosis 行必须还在
alive = store.conn.execute("select count(*) from diagnosis where id=?",
                           (old_diag_id,)).fetchone()[0]
assert alive == 1, "★规则1违反★ OPEN 复检单引用的 diagnosis 行被删了"
print("规则1 OK: 20天前的 diagnosis 行因被 OPEN 复检单引用而保留")

# 规则2：review_event 一行没少
n_rev1 = store.conn.execute("select count(*) from review_event").fetchone()[0]
assert n_rev1 == n_rev0, f"★规则2违反★ review_event 被动了 {n_rev0}->{n_rev1}"
assert len(store.open_review_queue()) == 1, "★规则2违反★ 复检单被清理关掉了"
print("规则2 OK: review_event 未被触碰，复检单仍 OPEN")

# 时区：7天以内的必须全留，7天以外的必须删干净
left = [r["ts"] for r in store.conn.execute(
    "select ts from readings where transformer_id='T1' order by ts").fetchall()]
assert len(left) == 4, f"T1 应剩 6/3/1/0 天共4条，实际 {len(left)}: {left}"
oldest_days = (UTC - datetime.datetime.fromisoformat(
    left[0].replace("Z", ""))).days
assert oldest_days <= 7, f"★时区错★ 还留着 {oldest_days} 天前的数据"
print(f"时区 OK: T1 剩 {len(left)} 条，最老 {oldest_days} 天前（截止 {p['cutoff']}）")

# 规则3：清理后重跑判别，不得把幸存读数当成"没判过"而重判
s2 = run_once(store, verbose=False)
assert s2["judged"] == 0, f"★规则3违反★ 清理后重判了 {s2['judged']} 条（会重开已关的单）"
print("规则3 OK: 清理后重跑判别，0 条重判")

# ── 人工关单后，那条老 diagnosis 就不再受保护，下次清理应被删掉 ──
store.acknowledge(q[0]["item_id"], operator="张工", note="测试关单")
assert len(store.open_review_queue()) == 0
p2 = store.purge(retention_days=7.0)
gone = store.conn.execute("select count(*) from diagnosis where id=?",
                          (old_diag_id,)).fetchone()[0]
assert gone == 0, "人工关单后老 diagnosis 行应可被清理"
print(f"\n关单后再清理 -> diagnosis -{p2['diagnosis']}，老行已释放（保护随关单解除）")

# 关单后重跑判别，不得把已 ACK 的复检单重新开出来
s3 = run_once(store, verbose=False)
assert len(store.open_review_queue()) == 0, \
    "★严重★ 清理+重判把人工已确认的复检单又开出来了"
print(f"重跑判别 {s3['judged']} 条，已 ACK 的复检单未被重开")

# ── 行数上限兜底 ──
for i in range(50):
    store.insert_reading(rd("T3", 0, sec=i))
run_once(store, verbose=False)
p3 = store.purge(retention_days=7.0, max_rows_per_device=10)
n_t3 = store.conn.execute(
    "select count(*) from readings where transformer_id='T3'").fetchone()[0]
assert n_t3 <= 10, f"行数上限失效: T3 还剩 {n_t3} 条"
d_t3 = store.conn.execute(
    "select count(*) from diagnosis where transformer_id='T3'").fetchone()[0]
print(f"行数上限 OK: T3 readings={n_t3} diagnosis={d_t3}（同进同退）")
assert d_t3 <= 10, f"★规则3违反★ diagnosis({d_t3}) 与 readings({n_t3}) 未同步清理"

s4 = run_once(store, verbose=False)
assert s4["judged"] == 0, f"★规则3违反★ 行数上限清理后重判了 {s4['judged']} 条"
print("行数上限清理后重跑判别，0 条重判")

store.close()
os.remove(DB)
print("\n" + "=" * 70)
print("全部通过")
print("=" * 70)
