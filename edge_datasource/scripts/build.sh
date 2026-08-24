#!/bin/bash
# 编译 libiec61850 自带的 server_example_basic_io 作为本机 IEC 61850 测试服务端。
# 依赖已由 scripts/bootstrap.sh 编好的静态库：
#   third_party/install/libiec61850/lib/{libiec61850.a, libhal.a}
#
# 用法：
#   bash test/iec61850_server/build.sh
#   ./test/iec61850_server/iec61850_server [port]    # 默认 102，建议非特权端口如 15637
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
# 与 scripts/bootstrap.sh 同一套环境变量覆盖（不设时行为完全不变）：
#   IC_TP_DIR         第三方**源码**位置（现在在源码树里）
#   IC_TP_INSTALL_DIR 第三方**编译产物**位置（在产物树里，源码树不落编译产物）
#   IC_BUILD_DIR      本脚本产物输出目录
# ★变量名必须与 bootstrap.sh 一字不差★ —— 一边认 IC_TP_INSTALL_DIR、另一边自己
# 拼 $TP/install 的话，只设了其中一个就会去一个空目录里找库，而报错只说"缺少 .a"。
INST="${IC_TP_INSTALL_DIR:-${IC_TP_DIR:-$ROOT/third_party}/install}/libiec61850"
OUTDIR="${IC_BUILD_DIR:-$HERE}"

CC="${CC:-gcc-9}"
[[ -f "$INST/lib/libiec61850.a" ]] || { echo "缺少 libiec61850.a，请先运行 scripts/bootstrap.sh"; exit 1; }

"$CC" -O2 \
    -I"$HERE/../src" -I"$INST/include" \
    "$HERE/../src/server_example_basic_io.c" "$HERE/../src/static_model.c" \
    "$INST/lib/libiec61850.a" "$INST/lib/libhal.a" \
    -lpthread -lm \
    -o "$OUTDIR/iec61850_server"

echo "OK: $OUTDIR/iec61850_server"
echo "启动: $OUTDIR/iec61850_server 15637   （非特权端口；102 需 root）"

# ── 变压器 DGA 服务端（运行时动态建模，三台变压器 × 6 个气体点）─────────────
# 自带 example 的静态模型只有 4 个浮点节点，凑不出 DGA 需要的 5 气体+油温。
"$CC" -O2 \
    -I"$INST/include" \
    "$HERE/../src/dga_61850_server.c" \
    "$INST/lib/libiec61850.a" "$INST/lib/libhal.a" \
    -lpthread -lm \
    -o "$OUTDIR/dga_61850_server"

echo "OK: $OUTDIR/dga_61850_server"
echo "启动: $OUTDIR/dga_61850_server 15638"
