"""
app.py — 中心侧 Web（Flask，★只读★）

## 结构：每页一个后端，全局的单独放

    common/          全局层：ClickHouse 访问、公司作用域、异常出口
      db.py          run() / QueryError / clamp；★三条硬规矩写在这里★
      scope.py       scope_company()：没有作用域直接 400
      route.py       @api：QueryError → 503，ValueError → 400
    api/             ★一页一个文件★，自动发现并注册
      overview.py    ↔ frontend/src/pages/index.vue
      alerts.py      ↔ frontend/src/pages/alerts/index.vue
      reviews.py     ↔ frontend/src/pages/reviews/index.vue
      transformer.py ↔ 单台详情/趋势（下钻与弹窗）
      meta.py        ↔ 全局：健康检查、公司列表
    frontend/        Vue 3 + Element Plus，构建产物在 frontend/dist
    contract.py      ★API 字段契约，唯一真源★（gen_types.py 由它生成前端类型）

**加一个页面** = 加 `api/<名字>.py`（导出 bp）+ `frontend/src/pages/<名字>/index.vue`
+ `router.ts` 的 NAV 加一行。本文件不用改。

## 为什么不是 httplib、不是 Grafana

* **httplib** 是边缘的选择，前提是"单个静态二进制、无运行时依赖、塞进采集器盒子"。
  中心没有这个约束（已经有 ClickHouse、Python、systemd），却有边缘没有的需求：
  多用户、鉴权、按公司隔离、并发分析查询。而且它的 thread-per-SSE-connection 模型
  已经让我们付过一次 502 的代价（见 edge_web/README.md）。
* **Grafana** 零代码，但后期页面 style 统一麻烦，数千台的三级下钻/工单列表也正是
  它最别扭的地方（用户明确否掉）。

## 范围：★只读★

工单**不写回**。最终形态是"边缘申请 → 中心通过 → 边缘执行/申请关闭 → 中心通过"，
但当前系统不做审批，简化成**边缘侧填报数据后自行关闭**（用户拍板）。
所以中心不引南向通道，单一事实源仍在边缘 SQLite，两侧状态不会分叉。

## 规模：按数千台设计，不是 3 台

* 总览一律走 `center.current_state`（每台一行），**绝不扫历史表**。
* **不用 SSE**：数千台推流不现实，总览是**轮询聚合**；只有下钻到单台才谈实时。
  ★这与边缘侧正好相反★（边缘是少量设备全量推送），别照搬那边的范式。
* 所有列表端点**强制分页**，没有"返回全部"的接口。
"""
import gzip
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask, request, send_from_directory          # noqa: E402

from center_web.api import all_blueprints                      # noqa: E402

_HERE = os.path.dirname(os.path.abspath(__file__))
# Vue 版构建产物（npm run build 产出）。★运行时不需要 Node★，Node 只在构建时用。
BUILD = os.path.join(_HERE, "frontend", "dist")

app = Flask(__name__, static_folder=None)

# ── API ──────────────────────────────────────────────────────────────────────
# ★必须在静态兜底之前注册★：Flask 虽然按具体规则优先匹配，但把顺序写对能让
# "接口被兜底吞成 404 HTML"这类问题在读代码时就排除掉 —— 那种错在前端看到的
# 只是一个含义不明的 fetch 失败，不会指向路由。
for _bp in all_blueprints():
    app.register_blueprint(_bp)


# ── 静态前端 ─────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return send_from_directory(BUILD, "index.html")


# 实测（首屏 12 个资源）：不压缩 95.1 KB，gzip 后 37.0 KB。
# Flask 的 send_from_directory **不会**自动压缩，不加这段就是白白多传 60 KB。
@app.after_request
def _gzip(resp):
    if resp.status_code >= 300:
        return resp
    ctype = resp.mimetype or ""
    if not (ctype.startswith("text/") or ctype in
            ("application/javascript", "application/json", "image/svg+xml")):
        return resp
    if "gzip" not in request.headers.get("Accept-Encoding", ""):
        return resp
    # ★send_from_directory 返回的响应是 direct_passthrough=True★（文件流直通），
    # 此时 get_data() 拿不到内容。必须先关掉直通，否则这段压缩逻辑静默失效 ——
    # 表现为一切正常、只是每次多传 60 KB，没有任何报错。
    resp.direct_passthrough = False
    data = resp.get_data()
    if len(data) < 1024:                    # 小文件压了反而更大（实测 65B → 91B）
        return resp
    resp.set_data(gzip.compress(data, 6))
    resp.headers["Content-Encoding"] = "gzip"
    resp.headers["Content-Length"] = len(resp.get_data())
    resp.headers.add("Vary", "Accept-Encoding")
    return resp


@app.route("/<path:p>")
def static_files(p):
    """SPA：真实文件直出，其余一律回 index.html 交给前端路由。"""
    full = os.path.join(BUILD, p)
    if not os.path.isfile(full):
        return send_from_directory(BUILD, "index.html")
    resp = send_from_directory(BUILD, p)
    # 构建产物文件名带内容哈希，内容变文件名必变 → 可永久缓存
    if p.startswith("assets/"):
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


def main():
    port = int(os.environ.get("CENTER_WEB_PORT", "15690"))
    host = os.environ.get("CENTER_WEB_BIND", "0.0.0.0")
    # ★Flask 自带服务器是单线程开发服务器★，正式部署应挂 gunicorn/uwsgi。
    # 这里 threaded=True 至少让并发查询不互相排队；见 center_web/README.md。
    app.run(host=host, port=port, threaded=True, debug=False)


if __name__ == "__main__":
    main()
