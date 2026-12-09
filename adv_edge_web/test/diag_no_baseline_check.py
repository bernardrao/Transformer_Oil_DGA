"""回归：stack.db 里没有 gas_baseline 表（留存定时器还没跑过）时，/api/diag 必须 200
且 rates.available=False，不许 500。用库的拷贝删表复现，不动真库。"""
import os, shutil, sqlite3, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
SRC = os.environ.get("ADV_EDGE_DB", "/projects/91_transformer_algorithm/run/stack.db")
if not os.path.exists(SRC):
    print("没跑：找不到 stack.db", SRC); sys.exit(2)
tmp = tempfile.mkdtemp()
dst = os.path.join(tmp, "s.db")
shutil.copy(SRC, dst)
c = sqlite3.connect(dst); c.execute("DROP TABLE IF EXISTS gas_baseline"); c.commit(); c.close()
from adv_edge_web.app import app
from adv_edge_web.common import db
db.DB_PATH = dst
r = app.test_client().get("/api/diag?device=substation/st01/dga_tx1")
j = r.get_json() or {}
ok = r.status_code == 200 and j.get("rates", {}).get("available") is False
print(("通过" if ok else "失败"), r.status_code, j.get("rates"))
shutil.rmtree(tmp)
sys.exit(0 if ok else 1)
