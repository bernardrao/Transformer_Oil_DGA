#!/usr/bin/env python3
"""
scripts/gen_web.py  <web_dir>  <output_header.h>

编译时由 CMake 调用，将 web/ 目录下的静态资源打包成 C++ 头文件。

★资源清单是自动扫描出来的，不需要手工登记★
    以前这里是一张硬编码的 ASSETS 表，新增文件忘了加就会：debug 模式（整个
    web/ 目录挂载伺服）一切正常，生产的内嵌模式却 404 —— 开发时好好的、装到
    现场白页，最难查。现在改成递归扫描 web/ 目录，少一个人工环节就少一处失误。

生成内容：
  - 每个文件一个字节数组（含结尾 '\0'）
  - industrial::WEB_ASSETS[]：{ url_path, mime, data, size } 表
  - industrial::WEB_ASSET_COUNT

服务器据此自动注册路由。
"""
import sys, os

# 白名单：只有这些后缀会被打包。
# ★用白名单而不是"全都要"★ 自动扫描省掉了漏登记，但换来一个新风险——有人往
# web/ 里丢个大文件（截图、备份、临时数据），它会被无声无息编进二进制。白名单
# 让这类文件默认进不来，且下面会把跳过的文件打出来，不是静默忽略。
MIME_BY_EXT = {
    ".html":  "text/html; charset=utf-8",
    ".css":   "text/css; charset=utf-8",
    ".js":    "application/javascript; charset=utf-8",
    ".json":  "application/json; charset=utf-8",
    ".svg":   "image/svg+xml",
    ".ico":   "image/x-icon",
    ".png":   "image/png",
    ".jpg":   "image/jpeg",
    ".jpeg":  "image/jpeg",
    ".woff":  "font/woff",
    ".woff2": "font/woff2",
}

# 目录/文件名里带这些的一律不扫（编辑器残留、依赖目录、版本控制）
SKIP_DIRS  = {".git", "node_modules", "__pycache__", ".idea", ".vscode"}
SKIP_SUFFIX = ("~", ".swp", ".swo", ".bak", ".orig", ".rej", ".tmp")

# 单文件体积上限（字节）：超过就报错而不是默默把二进制撑大。
MAX_FILE_BYTES = 2 * 1024 * 1024


def discover(web_dir):
    """递归扫描 web/，返回 [(磁盘相对路径, URL 路径, MIME), ...]。

    ★顺序必须稳定★ 用 sorted 保证每次生成的头文件字节一致，否则同样的输入
    会产出不同的 web_assets_gen.h，触发无谓的重新编译、也让构建不可复现。
    """
    assets, skipped = [], []
    for root, dirs, names in os.walk(web_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(names):
            rel = os.path.relpath(os.path.join(root, name), web_dir).replace(os.sep, "/")
            ext = os.path.splitext(name)[1].lower()
            if name.startswith(".") or name.endswith(SKIP_SUFFIX):
                skipped.append((rel, "临时/隐藏文件"))
                continue
            if ext not in MIME_BY_EXT:
                skipped.append((rel, f"后缀 {ext or '(无)'} 不在白名单"))
                continue
            assets.append((rel, "/" + rel, MIME_BY_EXT[ext]))

    if not any(rel == "index.html" for rel, _, _ in assets):
        sys.exit(f"[gen_web] 错误：{web_dir}/index.html 不存在，前端无法伺服")
    # 首页额外挂到 "/"
    assets.append(("index.html", "/", MIME_BY_EXT[".html"]))
    assets.sort(key=lambda a: a[1])

    for rel, why in skipped:
        print(f"[gen_web] 跳过 {rel}（{why}）")
    return assets

def c_ident(path):
    return "asset_" + "".join(c if c.isalnum() else "_" for c in path)

def main():
    if len(sys.argv) != 3:
        print(f"用法: {sys.argv[0]} <web_dir> <output.h>", file=sys.stderr)
        sys.exit(1)
    web_dir, out = sys.argv[1], sys.argv[2]
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)

    ASSETS = discover(web_dir)

    # 去重：同一磁盘文件只生成一个字节数组（如 index.html 对应 "/" 和 "/index.html"）
    files = {}
    for disk, _, _ in ASSETS:
        if disk not in files:
            path = os.path.join(web_dir, disk)
            size = os.path.getsize(path)
            if size > MAX_FILE_BYTES:
                sys.exit(f"[gen_web] 错误：{disk} 有 {size} 字节，超过上限 "
                         f"{MAX_FILE_BYTES}。前端资源会整个编进可执行文件，"
                         f"不该放这么大的东西；如确需请调整 MAX_FILE_BYTES。")
            with open(path, "rb") as f:
                files[disk] = f.read()

    with open(out, "w", encoding="utf-8") as f:
        f.write("// AUTO-GENERATED — do not edit; modify web/ files instead\n")
        f.write("#pragma once\n#include <cstddef>\n")
        f.write("namespace industrial {\n")

        # 各文件字节数组
        for disk, data in files.items():
            ident = c_ident(disk)
            f.write(f"// {disk} ({len(data)} bytes)\n")
            f.write(f"static const unsigned char {ident}[] = {{\n")
            for i, b in enumerate(data):
                f.write(f"0x{b:02x},")
                if (i + 1) % 16 == 0:
                    f.write("\n")
            f.write("0x00\n};\n")

        # 资源表
        f.write("\nstruct WebAsset { const char* path; const char* mime;"
                " const char* data; size_t size; };\n")
        f.write("static const WebAsset WEB_ASSETS[] = {\n")
        for disk, url, mime in ASSETS:
            ident = c_ident(disk)
            size  = len(files[disk])
            f.write(f'    {{ "{url}", "{mime}", '
                    f"reinterpret_cast<const char*>({ident}), {size} }},\n")
        f.write("};\n")
        f.write(f"static const size_t WEB_ASSET_COUNT = {len(ASSETS)};\n")
        f.write("} // namespace industrial\n")

    total = sum(len(d) for d in files.values())
    # 把实际打包了什么打出来 —— 自动扫描最怕"以为它扫到了"，构建日志里能对账。
    for disk, url, _ in ASSETS:
        print(f"[gen_web]   {url:32s} <- {disk} ({len(files[disk])} B)")
    print(f"[gen_web] {len(files)} 文件 / {len(ASSETS)} 路由 / {total} bytes → {out}")

if __name__ == "__main__":
    main()
