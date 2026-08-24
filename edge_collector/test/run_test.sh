#!/bin/bash
# =============================================================================
# test/run_test.sh  —  一键测试：编译 + 起模拟器 + 跑采集器
#
# 覆盖六协议端到端：Modbus / IEC104 / IEC61850 / OPC UA / DLT645 / DLT698
# 采集器跑在【宿主机】，MQTT broker 与协议模拟器跑在 Docker，IEC61850
# 测试服务端用 libiec61850 自带 server_example 在宿主机本地起。
#
# 用法：
#   bash test/run_test.sh build      # 仅编译（采集器 + IEC61850 服务端）
#   bash test/run_test.sh up         # 起 docker 模拟器 + IEC61850 服务端
#   bash test/run_test.sh run        # 前台运行采集器（Ctrl-C 停止）
#   bash test/run_test.sh sub        # 订阅 MQTT 查看实时数据
#   bash test/run_test.sh down       # 停止全部（docker + IEC61850 服务端）
#   bash test/run_test.sh all        # build + up + run（最常用）
#
# 端口配置位置见 test/TESTING.md。
# =============================================================================
set -e

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
BUILD="${IC_BUILD_DIR:-$ROOT/build}"
TP="${IC_TP_DIR:-$ROOT/third_party}"
# IEC61850 服务端产物同样可放到源码树外（默认仍在 test/iec61850_server/）
IED_BIN="${IC_BUILD_DIR:-$HERE/iec61850_server}/iec61850_server"
DOCKER_DIR="$HERE/docker"
CFG="$HERE/docker/config.docker.json" 
IED_PORT=15637

CC="${CC:-gcc-9}"
CXX="${CXX:-g++-9}"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
info(){ echo -e "${GREEN}[INFO]${NC} $*"; }
warn(){ echo -e "${YELLOW}[WARN]${NC} $*"; }
die(){  echo -e "${RED}[FAIL]${NC} $*"; exit 1; }

# docker compose v2 / v1 兼容
dc(){ if docker compose version &>/dev/null; then docker compose "$@"; else docker-compose "$@"; fi; }

do_build(){
    info "编译采集器（$CXX）…"
    mkdir -p "$BUILD"
    ( cd "$BUILD" && cmake "$ROOT" \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_C_COMPILER="$CC" -DCMAKE_CXX_COMPILER="$CXX" \
        -DTHIRD_PARTY_DIR="$TP" >/dev/null && make -j"$(nproc)" )
    [[ -x "$BUILD/industrial_collector" ]] || die "采集器编译失败"
    info "采集器：$BUILD/industrial_collector"

    info "编译 IEC61850 测试服务端…"
    CC="$CC" bash "$HERE/iec61850_server/build.sh" >/dev/null
    info "IEC61850 服务端：$IED_BIN"

    info "（可选）DLT 字节级单元测试：cd build && make dlt_frame_test && ./dlt_frame_test"
}

do_up(){
    info "启动 Docker 模拟器 + MQTT broker…"
    ( cd "$DOCKER_DIR" && dc up -d --build )
    info "启动 IEC61850 服务端（:$IED_PORT）…"
    [[ -x "$IED_BIN" ]] || die "IEC61850 服务端未编译，先 build"
    pkill -f "iec61850_server $IED_PORT" 2>/dev/null || true
    nohup "$IED_BIN" "$IED_PORT" >/tmp/ic_ied.log 2>&1 &
    sleep 3
    info "全部就绪。Web 界面: http://127.0.0.1:15680"
}

do_run(){
    [[ -x "$BUILD/industrial_collector" ]] || die "采集器未编译，先 build"
    info "前台运行采集器（Ctrl-C 停止）…"
    exec "$BUILD/industrial_collector" "$CFG" "--debug"
}

do_sub(){
    info "订阅 test/docker/#（Ctrl-C 退出）…"
    docker exec ic_mqtt mosquitto_sub -t 'test/docker/#' -v
}

do_down(){
    info "停止 IEC61850 服务端…"
    pkill -f "iec61850_server $IED_PORT" 2>/dev/null || true
    info "停止 Docker…"
    ( cd "$DOCKER_DIR" && dc down ) || true
    info "已全部停止。"
}

case "${1:-all}" in
    build) do_build ;;
    up)    do_up ;;
    run)   do_run ;;
    sub)   do_sub ;;
    down)  do_down ;;
    all)   do_build; do_up; do_run ;;
    *) echo "用法: $0 {build|up|run|sub|down|all}"; exit 1 ;;
esac
