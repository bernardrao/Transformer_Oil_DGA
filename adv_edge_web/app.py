"""adv_edge_web —— 边缘"高级版"页面（Flask 托管 Vite 静态产物）。

    python3 -m adv_edge_web.app          # 默认 :15681

★本文件不含任何 SQL★ —— 查询在 api/<页面>.py，公共层在 common/。
结构照搬 center_web（用户 2026-07-31 拍板），差异见 README.md 顶部。

★运行时不需要 Node★：前端是 Vite 构建好的静态文件，本进程只负责发。
边缘盒子上这条尤其重要 —— 现场不会有 npm。

依赖方向：本进程**只读** stack.db 与采集器配置，绝不写。
页面挂了不影响采集与北向；采集停了页面要如实显示"没有数据"，而不是假装正常。
"""
import gzip
import os

from flask import Flask, Response, jsonify, request, send_from_directory

from .api import all_blueprints

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(HERE, "frontend", "dist")
PORT = int(os.environ.get("ADV_EDGE_PORT", "15681"))

app = Flask(__name__, static_folder=None)
for bp in all_blueprints():
    app.register_blueprint(bp)


@app.get("/")
def index():
    return _send("index.html")


@app.get("/<path:path>")
def spa(path: str):
    """静态文件；不存在就回 index.html 交给前端路由（SPA 直接刷新子页要用）。"""
    full = os.path.join(DIST, path)
    if os.path.isfile(full):
        return _send(path)
    if path.startswith("api/"):
        return jsonify({"error": "接口不存在"}), 404
    return _send("index.html")


def _send(path: str):
    if not os.path.isdir(DIST):
        return Response(
            "前端尚未构建：请在 adv_edge_web/frontend 下执行 npm install && npm run build",
            status=503, mimetype="text/plain; charset=utf-8")
    resp = send_from_directory(DIST, path)

    # 带内容指纹的资源可以长缓存；index.html 绝不缓存，否则发版后拿到旧壳子。
    if "/assets/" in f"/{path}":
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        resp.headers["Cache-Control"] = "no-cache"

    if "gzip" in request.headers.get("Accept-Encoding", "") and \
            path.endswith((".js", ".css", ".html", ".json", ".svg")):
        # ★send_from_directory 的响应是 direct_passthrough=True★（文件流直通），
        # 此时 get_data() 拿不到内容。必须先关掉直通，否则这段压缩静默失效。
        resp.direct_passthrough = False
        data = gzip.compress(resp.get_data(), 6)
        resp.set_data(data)
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Content-Length"] = str(len(data))
        resp.headers.add("Vary", "Accept-Encoding")
    return resp


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, threaded=True)
