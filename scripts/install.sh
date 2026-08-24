#!/bin/bash
# =============================================================================
# scripts/install.sh — 编译与安装的**函数库**（可 source，也可当命令用）
#
#   source scripts/install.sh          # 只加载函数，什么都不做
#   bash   scripts/install.sh list     # 列出所有可调用的步骤
#   bash   scripts/install.sh build_collector
#   bash   scripts/install.sh all_edge # 一台边缘机需要的全部步骤
#
# ★为什么拆成函数★
# 换一台机器时，需要的往往只是其中几步：边缘机不装中心那三个服务，
# 只改前端的机器不必重编 C++，重装一次服务不该把第三方库重编 25 分钟。
# 每个函数**独立可跑、幂等**，跑两遍不会坏。
#
# ─────────────────────────────────────────────────────────────────────────────
# 路径（三个根，全部可用环境变量覆盖）
#   IC_SRC    源码树   —— 由本脚本位置推导，一般不用改
#   IC_OUT    产物树   —— build/ third_party/ run/ dist/ 全在这里，可整个删掉重来
#   IC_RUN    运行目录 —— 默认 $IC_OUT/run
# ★每个函数开头都会把解析后的三个根打出来★：覆盖写错了要在开编之前看见，
# 而不是编完 25 分钟发现装到了别的地方。
# =============================================================================

IC_SRC="${IC_SRC:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
# 默认值保持本机现状（换机器时用 IC_OUT=... 覆盖即可）
IC_OUT="${IC_OUT:-/projects/91_transformer_algorithm}"
IC_RUN="${IC_RUN:-$IC_OUT/run}"
# ★这两个也允许单独覆盖★，且必须与 stack.sh 用同一个名字 ——
# 一个脚本认 IC_BUILD、另一个自己拼 $IC_OUT/build 的话，只覆盖其中一个就会
# "装到了 A、查的是 B"，而两边都不报错。
IC_BUILD="${IC_BUILD:-$IC_OUT/build}"
# ★依赖的源码在源码树，编译产物在产物树★（2026-08-03 按用户要求调整）
#   IC_TP          源码/头文件 —— 跟着代码一起搬，换机器不用再下载
#   IC_TP_INSTALL  编译出来的静态库 ┐ 都在产物树里，
#   IC_TP_BUILD    中间构建树       ┘ ★源码树里一个编译产物都不落★
IC_TP="${IC_TP:-$IC_SRC/third_party}"
IC_TP_INSTALL="${IC_TP_INSTALL:-$IC_OUT/third_party/install}"
IC_TP_BUILD="${IC_TP_BUILD:-$IC_OUT/third_party/build}"
#: 中心侧凭据目录。★不在仓库里★，chmod 600，由 install_credentials 生成。
#: ★一个服务一个文件，绝不合并★ —— consumer 用可写账号、center_web 用只读账号，
#: 塞进同一个文件里两组同名变量，systemd 只保留最后一组，两个服务会拿到张冠李戴
#: 的用户名+口令。实测过：合并之后 consumer 灌库 403、center_web 报
#: "Authentication failed"。合并看起来更整洁，代价是两个服务同时坏掉。
IC_CRED_DIR="${IC_CRED_DIR:-/etc/dga}"
#: systemd 单元的落地目录。★可覆盖，唯一的目的是让回归测试跑**真的渲染代码**★
#: —— 测试若自己抄一份替换逻辑，本文件改了而测试照旧通过，那种测试等于没有。
#: 覆盖成别的目录时自动不 daemon-reload（那是对真实 systemd 的操作）。
IC_UNIT_DIR="${IC_UNIT_DIR:-/etc/systemd/system}"

_G='\033[0;32m'; _Y='\033[1;33m'; _R='\033[0;31m'; _N='\033[0m'
_info() { echo -e "${_G}[INFO]${_N}  $*"; }
_warn() { echo -e "${_Y}[WARN]${_N}  $*"; }
_die()  { echo -e "${_R}[FAIL]${_N}  $*"; return 1; }
_step() { echo -e "\n${_G}══${_N} $* ${_G}══${_N}"
          echo "   源码=$IC_SRC  产物=$IC_OUT  运行=$IC_RUN"; }

# ── 分组：一台机器只装它该装的那几个 ─────────────────────────────────────────
# ★中心侧不默认启用★：边缘机装上 center-* 只会得到三个连不上 ClickHouse 的
# 服务，日志里刷认证失败 —— 噪声会淹掉真问题。
IC_UNITS_EDGE=(dga-61850-source.service industrial-collector.service
               edge-web.service adv-edge-web.service edge-diagnose-runner.service)
IC_UNITS_NORTH=(edge-result-uploader.service)
IC_UNITS_CENTER=(center-sink-broker.service center-sink-consumer.service
                 center-web.service)
IC_UNITS_TIMERS=(dga-rate-baseline.service dga-rate-baseline.timer
                 dga-db-maintenance.service dga-db-maintenance.timer)

_units_of() {   # 组名... → 单元名列表
    local g out=()
    for g in "$@"; do
        case "$g" in
            edge)   out+=("${IC_UNITS_EDGE[@]}") ;;
            north)  out+=("${IC_UNITS_NORTH[@]}") ;;
            center) out+=("${IC_UNITS_CENTER[@]}") ;;
            timers) out+=("${IC_UNITS_TIMERS[@]}") ;;
            all)    out+=("${IC_UNITS_EDGE[@]}" "${IC_UNITS_NORTH[@]}"
                          "${IC_UNITS_CENTER[@]}" "${IC_UNITS_TIMERS[@]}") ;;
            *)      out+=("$g") ;;   # 也允许直接点名某个单元
        esac
    done
    printf '%s\n' "${out[@]}"
}

# ═══ 编译 ════════════════════════════════════════════════════════════════════

deps_system() {   # 系统包（bootstrap.sh 自己也会装，单独跑用于提前把网络问题暴露出来）
    _step "系统依赖"
    sudo apt-get update -qq || _warn "apt-get update 有源失败，用缓存索引继续"
    sudo apt-get install -y --no-install-recommends \
        build-essential cmake git wget curl ca-certificates unzip perl \
        pkg-config gcc-9 g++-9 autoconf libtool python3 python3-pip \
        || _warn "有包没装上：若已存在可忽略，否则手动装"
}

_py_spec() {   # 这个包**在不在**（不执行它，坏掉的包也算"在"）
    python3 -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec(sys.argv[1]) else 1)" "$1" 2>/dev/null
}

_py_abi_check() {
    # ★numpy 与 pandas 是二进制耦合的★ pandas 的 .so 是按某个 numpy 的 C ABI 编译的，
    # 两者来源不同（一个 pip、一个发行版）就会炸：
    #     ValueError: numpy.dtype size changed, expected 96 from C header, got 88
    # 这句话看着像"文件坏了"，其实是"两个包不是一套的"。
    python3 - <<'PY'
import sys
try:
    import numpy, pandas          # noqa: F401
except Exception as e:            # noqa: BLE001
    import traceback; traceback.print_exc()
    print("\n★numpy / pandas 二进制不兼容★", file=sys.stderr)
    try:
        import numpy as _n
        print(f"  numpy  {_n.__version__}  {_n.__file__}", file=sys.stderr)
    except Exception: pass
    sys.exit(1)
print(f"  numpy  {numpy.__version__}  {numpy.__file__}")
print(f"  pandas {pandas.__version__}  {pandas.__file__}")
PY
}

deps_python() {   # ★不含 torch★ 那 2GB 是中心融合模型才用的，边缘不装照样全跑
    _step "Python 依赖"
    # ═════════════════════════════════════════════════════════════════════════
    # ★为什么不是一句 pip install★（这条踩过，值得写下来）
    #   `pip3 install numpy pandas … --break-system-packages` 在一台**已经带着
    #   发行版 pandas** 的机器上，会：
    #     · numpy  → 装进 /usr/local/lib/python3.x/dist-packages（新版，2.x）
    #     · pandas → 报 "Requirement already satisfied"（认的是 /usr/lib 里那个
    #                发行版包）于是**跳过不动**
    #   而 /usr/local 在 sys.path 里排在 /usr/lib 前面 —— 结果是 numpy 2.x 配上
    #   一个按 numpy 1.x 编的 pandas，import 就炸。
    #   ★铁律：numpy 和 pandas 必须来自同一个来源，绝不单独升级其中一个★
    # ═════════════════════════════════════════════════════════════════════════
    # 首选发行版包：它们由同一次构建产出，ABI 天生一致，也不会去动 /usr/local。
    if command -v apt-get >/dev/null 2>&1; then
        # ★一个一个装，不要写成一行★ `apt-get install a b c` 里只要有一个包名
        # 在这个发行版上不存在，**整条命令失败、一个都不装** —— 然后下面的 pip
        # 分支会把 numpy 单独装进 /usr/local，正好制造出本函数要防的那个坑。
        for p in python3-numpy python3-pandas python3-openpyxl python3-flask \
                 python3-paho-mqtt; do
            sudo apt-get install -y --no-install-recommends "$p" >/dev/null 2>&1 \
                && echo "    apt $p" || _warn "本发行版没有 $p，稍后用 pip 补"
        done
    fi
    # ── 只补发行版没提供的 ───────────────────────────────────────────────────
    # ★用 find_spec 而不是 import★：ABI 坏掉的 pandas 是**装着的**，只是 import
    # 会抛异常。拿 import 当"在不在"的判据，会把"装了但坏了"误判成"没装"，
    # 于是跑一趟 pip，pip 说 "Requirement already satisfied" 什么也不做 ——
    # 白跑一圈，真正的问题一点没动。find_spec 不执行模块，只回答"找不找得到"。
    local missing=()
    _py_spec numpy  || missing+=(numpy)
    _py_spec pandas || missing+=(pandas)
    # ★这两个只要缺一个，就两个一起装★（同一来源才能保证 ABI 一致）
    [ ${#missing[@]} -gt 0 ] && missing=(numpy pandas)
    _py_spec openpyxl        || missing+=(openpyxl)
    _py_spec flask           || missing+=(flask)
    _py_spec paho.mqtt       || missing+=(paho-mqtt)
    if [ ${#missing[@]} -gt 0 ]; then
        _info "用 pip 补：${missing[*]}"
        # ★必须 sudo★ 不带 sudo 时 pip 会 "Defaulting to user installation"
        # 装进 ~/.local —— 那是**第三层遮挡**（~/.local 比 /usr/local 还靠前），
        # 本来只有两层不一致，装完变三层，更难查。
        sudo pip3 install "${missing[@]}" --break-system-packages \
            || sudo pip3 install "${missing[@]}"
    fi

    if _py_abi_check; then
        _info "numpy / pandas / flask / paho 就位"
    else
        _die "★Python 依赖装坏了，往下走没有意义★ 两种修法，任选其一："
        cat >&2 <<'EOF'
    ① 把 pip 那份拿掉，让发行版的露出来（推荐，动得最少）：
         sudo pip3 uninstall -y numpy          # ★重复执行到它说 not installed★
         ls -d /usr/local/lib/python3.*/dist-packages/numpy* 2>/dev/null   # 应为空
       ★只卸 numpy，不要卸 pandas★ —— pandas 是 apt 装的，pip 卸不掉它
       （会报 "Cannot uninstall ... distutils installed project"），
       而 apt 的 numpy/pandas 本来就是一套的，pip 那份一走就自动配对。

    ② 反过来，全部交给 pip（想留 numpy 2 时走这条）：
         sudo pip3 install --upgrade --force-reinstall numpy pandas --break-system-packages
       ★两个一起换★，只换 numpy 就是眼下这个局面。

    验证：python3 -c "import numpy,pandas;print(numpy.__file__);print(pandas.__file__)"
    两个 __file__ 必须在同一棵树下（同为 /usr/lib，或同为 /usr/local）。
EOF
        return 1
    fi
}

build_collector() {   # 采集器 + 边缘 Web（一次 make 出两个二进制）
    _step "编译采集器（全静态，约 20~25 分钟；重编加 --clean）"
    # 依赖的两个根现在是分开的，编之前先亮出来 —— 弄反了会编 25 分钟才发现
    echo "   依赖源码=$IC_TP"
    echo "   依赖产物=$IC_TP_INSTALL  (中间树 $IC_TP_BUILD)"
    # ★先查源码全不全，再开编★ 缺一块的话 bootstrap 会一路编到 openssl 那步
    # 才炸，报错还伪装成"少装 perl 模块"。查一遍只要一秒。
    vendor_check >/dev/null 2>&1 || { vendor_check; return 1; }
    ( cd "$IC_SRC/edge_collector" \
      && IC_TP_DIR="$IC_TP" IC_TP_INSTALL_DIR="$IC_TP_INSTALL" \
         IC_TP_BUILD_DIR="$IC_TP_BUILD" IC_BUILD_DIR="$IC_BUILD" bash scripts/bootstrap.sh "$@" ) \
      || return 1
    _info "产出 $IC_BUILD/industrial_collector"
    _info "产出 $IC_BUILD/edge_web/edge_web_server"
}

build_datasource() {  # ★独立一步，最容易漏★ 没有它采集器没数据可采
    _step "编译 61850 模拟数据源"
    ( cd "$IC_SRC/edge_datasource" \
      && IC_TP_DIR="$IC_TP" IC_TP_INSTALL_DIR="$IC_TP_INSTALL" \
         IC_TP_BUILD_DIR="$IC_TP_BUILD" IC_BUILD_DIR="$IC_BUILD" bash scripts/build.sh ) || return 1
    _info "产出 $IC_BUILD/dga_61850_server"
}

build_tests() {       # C++ 回归测试（EXCLUDE_FROM_ALL，默认不编）
    _step "编译 C++ 回归测试"
    ( cd "$IC_BUILD" && cmake --build . -j"$(nproc)" \
        --target dlt_frame_test iec104_quality_test dga_throttle_test \
                 alert_codes_test config_roundtrip_test cache_hotcfg_test \
                 snapshot_ipc_test alert_fixture_dump ) || return 1
}

_need_node() {
    # ★先查再编★ Ubuntu 自带的 npm 常常老到跑不动 Vite，而 all_edge 是用 && 串起来的：
    # 采集器先编 25 分钟，然后死在一句 "npm: command not found" 上。
    # 所以这里明说要装什么，而不是让它编到一半才炸。
    command -v npm >/dev/null 2>&1 || {
        _die "没有 npm。前端构建需要 Node 18+（发行版自带的常常太旧跑不动 Vite）：
       curl -fsSL https://deb.nodesource.com/setup_18.x | sudo -E bash - && sudo apt-get install -y nodejs
       ★运行时不需要 Node★，只有构建这一步需要 —— 也可以在别的机器上构建好把 dist/ 拷过来"
        return 1
    }
}

build_frontend_center() {
    _step "构建中心看板前端（运行时不需要 Node）"
    _need_node || return 1
    ( cd "$IC_SRC/center_web/frontend" && npm install && npm run build ) || return 1
    python3 "$IC_SRC/center_web/gen_types.py" || _warn "契约类型未重新生成"
}

build_frontend_adv() {
    _step "构建边缘高级版前端（运行时不需要 Node）"
    _need_node || return 1
    ( cd "$IC_SRC/adv_edge_web/frontend" && npm install && npm run build ) || return 1
    python3 "$IC_SRC/adv_edge_web/gen_types.py" || _warn "契约类型未重新生成"
}

build_frontends() { build_frontend_center && build_frontend_adv; }

deps_node_test() {
    # 前端渲染回归用的 Playwright（自带 chromium）。★不装的话 stack.sh test 会
    # 把这几项报成"跳过"而不是"失败"★ —— 又一个"不看就发现不了"的形态：
    # 汇总行仍然是 0 失败，而页面能不能看根本没测。
    _step "前端回归依赖（Playwright，只有跑测试才需要）"
    _need_node || return 1
    for d in center_web/test adv_edge_web/test edge_web/test; do
        [ -f "$IC_SRC/$d/package.json" ] || continue
        _info "$d"
        ( cd "$IC_SRC/$d" && npm install ) || _warn "$d 装依赖失败"
    done
}

# ═══ 第三方依赖源码：打包 / 落地（让 bootstrap 不再需要网络）════════════════
#
# bootstrap.sh 的每一步都是"文件在就跳过，不在就 wget"。所以只要把源码先放进
# $IC_TP，整个拉取阶段就一步不走网络 —— 现场机器、内网机器、网络差的机器都能编。
# ★源码放 $IC_OUT/third_party，编译产物也在 $IC_OUT 之下，源码树一个字节不碰★
# （$IC_OUT 默认 /projects/91_transformer_algorithm，与源码树是两棵独立的树）

#: 打包时要剔掉的东西。★install/ 是最危险的那个★（见 vendor_pack 注释）
_VENDOR_EXCLUDE=(--exclude=build --exclude=install
                 --exclude='*.o' --exclude='*.a' --exclude='*.so*')

#: 每个依赖挑一个**深处**的文件当哨兵。★不能只看顶层目录在不在★ ——
#: 传输被截断、拷了一半、同步工具漏文件，表现都是"目录在、内容缺一块"，
#: 而 bootstrap 的存在判据只看一个文件（openssl 只看 Configure），
#: 于是它会兴高采烈地开始编，直到 Configure 报一句
#: `Can't locate OpenSSL/Glob.pm` —— 那句话看着像"少装了 perl 模块"，
#: 实际是"源码没拷全"。★两个 openssl 哨兵是特意挑的深路径★。
_VENDOR_SENTINELS=(
    "nlohmann/json.hpp"
    "httplib.h"
    "spdlog/include/spdlog/spdlog.h"
    "libmodbus-src/configure.ac"
    "paho-c-src/CMakeLists.txt"
    "paho-cpp-src/CMakeLists.txt"
    "libiec61850-src/CMakeLists.txt"
    "open62541-src/CMakeLists.txt"
    "sqlite-src/sqlite3.c"
    "openssl-src/Configure"
    "openssl-src/util/perl/OpenSSL/Glob.pm"
    "openssl-src/include/crypto/bn_conf.h.in"
)

vendor_check() {   # 依赖源码完整吗（比"目录在不在"深一层）
    _step "检查依赖源码完整性：$IC_TP"
    local bad=0 f
    for f in "${_VENDOR_SENTINELS[@]}"; do
        if [ -e "$IC_TP/$f" ]; then echo "    ✓ $f"
        else echo "    ✗ $f"; bad=$((bad+1)); fi
    done
    if [ $bad -gt 0 ]; then
        _die "★$bad 个哨兵文件缺失 —— 依赖源码没拷全★"
        cat >&2 <<EOF
    最常见的原因是传输被截断或同步工具漏了文件。修法：
      · 重新把整个 third_party/ 拷一遍，或
      · 用打包/落地那对函数（自带 sha256 校验）：
          【有源的机器】bash scripts/install.sh vendor_pack
          【本机】      bash scripts/install.sh vendor_unpack <包路径>
      · 实在没有源，删掉那个依赖的目录让 bootstrap 联网重新下：
          rm -rf $IC_TP/openssl-src   # 举例
EOF
        return 1
    fi
    _info "12 个哨兵文件齐全（$(find "$IC_TP" -type f | wc -l) 个文件）"
}

vendor_pack() {   # 【在有网、已经编过的那台机器上跑】
    local out="${1:-$IC_OUT/dist/third_party-src.tar.gz}"
    _step "打包第三方依赖源码 → $out"
    [ -d "$IC_TP" ] || { _die "$IC_TP 不存在：先在这台机器上跑通一次 build_collector"; return 1; }

    # ═════════════════════════════════════════════════════════════════════════
    # ★★ third_party/install/ 绝对不能打进去 ★★
    # bootstrap 的跳过判据不是"源码在不在"，而是**编译产物在不在**：
    #     [[ ! -f "$TP_INSTALL/sqlite3/lib/libsqlite3.a" ]] && 编译…
    #     [[ ! -f "$TP_INSTALL/openssl/lib/libssl.a"     ]] && 编译…
    # 带上 install/ 的话，目标机会把**这台机器**用 gcc-9/本机 glibc 编出来的静态库
    # 直接链进去，而且**编译全过、一句警告都没有**。能不能跑起来看运气，
    # 跑不起来时的现象还和依赖毫无关系。所以：只带源码，让它自己编那 20 分钟。
    # build/ 只是白占地方，install/ 是会**悄悄改变构建结果**的那个。
    #
    # ★用排除法而不是点名法★：不写 "只打包 libmodbus-src paho-c-src …"。
    # 白名单在这个项目里已经咬过好几次（appConfigToJson、NUMERIC_COLS、
    # 物化视图那个冻结的 SELECT）—— 下次有人往 bootstrap 里加一个依赖，
    # 白名单不会跟着改，目标机就会"悄悄回去联网下载那一个"。
    # ═════════════════════════════════════════════════════════════════════════
    mkdir -p "$(dirname "$out")"
    tar czf "$out" -C "$(dirname "$IC_TP")" "${_VENDOR_EXCLUDE[@]}" \
        "$(basename "$IC_TP")" || return 1
    ( cd "$(dirname "$out")" && sha256sum "$(basename "$out")" > "$(basename "$out").sha256" )
    _info "$(du -sh "$out" | cut -f1)  $out"
    _info "包含的顶层条目（少了什么要在这里看出来）："
    tar tzf "$out" | awk -F/ 'NF>1 && $2!=""{print $2}' | sort -u | sed 's/^/      /'
}

vendor_unpack() {  # 【在目标机上跑，bootstrap 之前】
    local tarball="${1:-$IC_OUT/dist/third_party-src.tar.gz}"
    _step "落地第三方依赖源码 ← $tarball"
    [ -f "$tarball" ] || { _die "找不到 $tarball（先从有网的机器 vendor_pack 拷过来）"; return 1; }
    if [ -f "$tarball.sha256" ]; then
        ( cd "$(dirname "$tarball")" && sha256sum -c "$(basename "$tarball").sha256" ) \
            || { _die "校验和对不上，传输过程中坏了 —— 重传，不要凑合用"; return 1; }
    else
        _warn "没有 .sha256，跳过校验（拷贝坏掉的源码会在编译中途报一堆无关的错）"
    fi
    mkdir -p "$(dirname "$IC_TP")"
    tar xzf "$tarball" -C "$(dirname "$IC_TP")" || return 1
    _info "已落地到 $IC_TP："
    ls "$IC_TP" | sed 's/^/      /'
    vendor_check || return 1
    _info "现在跑 build_collector，拉取阶段应当一步不走网络（全部打印「已存在，跳过」）"
}

# ═══ 安装 ════════════════════════════════════════════════════════════════════

setup_run() {   # 运行目录 + stack.json 里的四处绝对路径
    _step "创建运行目录"
    IC_RUN_DIR="$IC_RUN" bash "$IC_SRC/scripts/setup_run.sh" "$@"
}

install_credentials() {
    # ★中心侧 ClickHouse 凭据：不进仓库，只落在本机 chmod 600 的文件里★
    # 已有就不动（现场改过的口令不能被脚本覆盖）；没有就从**正在跑的单元**里
    # 抢救出来 —— 那可能是这台机器上口令仅存的一份，模板一渲染就没了。
    _step "中心侧凭据 $IC_CRED_DIR/"
    sudo mkdir -p "$IC_CRED_DIR"
    local svc envf f p
    for pair in "center-sink-consumer:center-sink.env" "center-web:center-web.env"; do
        svc="${pair%%:*}"; envf="${pair##*:}"; f="$IC_CRED_DIR/$envf"
        if [ -f "$f" ]; then _info "$envf 已存在，保持不动"; continue; fi
        p=$(grep -h '^Environment=CLICKHOUSE_\(USER\|PASSWORD\)=' \
                 "/etc/systemd/system/$svc.service" 2>/dev/null | sed 's/^Environment=//')
        if [ -n "$p" ]; then
            { echo "# $svc 的 ClickHouse 凭据（chmod 600，★绝不入库★）"
              echo "$p"; } | sudo tee "$f" >/dev/null
            _info "$envf ← 从 $svc.service 抢救出来"
        else
            { echo "# $svc 的 ClickHouse 凭据（chmod 600，★绝不入库★）"
              echo "CLICKHOUSE_USER="; echo "CLICKHOUSE_PASSWORD="; } | sudo tee "$f" >/dev/null
            _warn "★$envf 没有可抢救的凭据，写了空模板★ $svc 在填好之前会一直认证失败"
            _warn "  （边缘机根本不需要中心侧服务，看到这条可以忽略）"
        fi
        sudo chmod 600 "$f"
    done
    sudo ls -l "$IC_CRED_DIR" | sed 's/^/    /'
}

install_units() {   # 渲染模板 → /etc/systemd/system。参数：组名或单元名，默认 edge+timers
    local groups=("$@"); [ $# -eq 0 ] && groups=(edge timers)
    _step "安装 systemd 单元：${groups[*]}"
    install_credentials || return 1
    local n=0
    while read -r u; do
        local tpl="$IC_SRC/scripts/systemd/$u.in"
        [ -f "$tpl" ] || { _warn "没有模板 $u.in，跳过"; continue; }
        # ★整文件替换，不逐行处理★ 多行 ExecStart 带续行反斜杠，
        # 逐行 sed / while read 会把续行和缩进弄坏，而 systemd 对缩进敏感。
        sudo mkdir -p "$IC_UNIT_DIR"
        python3 - "$tpl" "$IC_SRC" "$IC_BUILD" "$IC_RUN" <<'PY' | sudo tee "$IC_UNIT_DIR/$u" >/dev/null
import sys
t = open(sys.argv[1], encoding='utf-8').read()
for k, v in (('@SRC@', sys.argv[2]), ('@BUILD@', sys.argv[3]), ('@RUN@', sys.argv[4])):
    t = t.replace(k, v)
sys.stdout.write(t)
PY
        n=$((n+1)); echo "    $u"
    done < <(_units_of "${groups[@]}")
    # ★装完必须回头查有没有漏替换的占位符★ 漏一个的表现是服务起不来 +
    # 一句看不懂的报错，属于"不看就发现不了"的那一类。
    local left
    left=$(grep -l '@[A-Z]*@' "$IC_UNIT_DIR"/*.service "$IC_UNIT_DIR"/*.timer 2>/dev/null || true)
    [ -z "$left" ] || { _die "★这些单元里还留着未替换的占位符★：$left"; return 1; }
    if [ "$IC_UNIT_DIR" = /etc/systemd/system ]; then
        sudo systemctl daemon-reload
        _info "已安装 $n 个单元并 daemon-reload"
    else
        _info "已渲染 $n 个单元到 $IC_UNIT_DIR（非系统目录，不 daemon-reload）"
    fi
}

enable_units() {    # enable --now。参数同 install_units
    local groups=("$@"); [ $# -eq 0 ] && groups=(edge timers)
    _step "启用并启动：${groups[*]}"
    while read -r u; do
        # oneshot 的 .service 由 .timer 触发，不单独 enable
        case "$u" in dga-rate-baseline.service|dga-db-maintenance.service) continue ;; esac
        sudo systemctl enable --now "$u" >/dev/null 2>&1 \
            && echo "    $u  $(systemctl is-active "$u" 2>/dev/null)" \
            || _warn "$u 启用失败：systemctl status $u"
    done < <(_units_of "${groups[@]}")
    case " $* " in *center*)
        _warn "center-sink-broker 需要本机 docker 和**本地构建的** docker_mqtt:latest 镜像；"
        _warn "  镜像不在仓库里，缺它的话该单元会停在 docker run 那一步" ;;
    esac
}

uninstall_units() { # 只停用+删单元，★不动任何数据★
    # ★不给默认值★ 装的时候默认保守（edge timers）无所谓，卸载的默认值若是 all，
    # 手一抖少打一个参数就把采集器停了 —— 采集停摆是漏报通道，不能靠"少打字"触发。
    if [ $# -eq 0 ]; then
        _die "uninstall_units 必须显式给组名或单元名（不给默认值：空手一敲就会停掉采集器）"
        echo "    可用组：edge / north / center / timers / all" >&2
        return 1
    fi
    local groups=("$@")
    _step "卸载单元：${groups[*]}（不删数据库、不删运行目录）"
    while read -r u; do
        sudo systemctl disable --now "$u" >/dev/null 2>&1
        sudo rm -f "$IC_UNIT_DIR/$u" && echo "    $u"
    done < <(_units_of "${groups[@]}")
    sudo systemctl daemon-reload
}

# ═══ 组合与验证 ══════════════════════════════════════════════════════════════

all_edge() {    # 一台边缘机从零到能跑（★不含结论上送，见结尾提示★）
    deps_system && deps_python && build_collector && build_datasource \
      && build_frontend_adv && setup_run && install_units edge timers \
      && enable_units edge timers && verify
    local rc=$?
    # ★上送不在 edge 组里，必须说出来★ 装完之后采集/诊断/页面全是好的，
    # 只是结论一条都到不了中心 —— 而 stack.sh status 要有人去看才发现。
    _warn "★结论上送(edge-result-uploader)不在 edge 组里，本次没装★"
    _warn "  要送到中心：bash $0 install_units north && bash $0 enable_units north"
    _warn "  （它需要能连上 MQTT broker；独立运行、不接中心的机器可以不装）"
    return $rc
}

all_center() {  # 中心机：★只是前端 + 三个单元，不是"从零到能用"★
    _warn "★all_center 不包含这些，需要另行准备★："
    _warn "  · ClickHouse 本身（本机是系统服务，不由本脚本安装）"
    _warn "  · center 库的建库建表，以及 center_sink / center_web 两个最小权限账号"
    _warn "  · docker_mqtt:latest 镜像（本地构建的，★不在仓库里★）"
    _warn "  · /etc/dga/center-{sink,web}.env 里的凭据（新机器上是空模板）"
    deps_python && build_frontend_center && install_units center \
      && enable_units center
}

verify() {
    _step "验证"
    bash "$IC_SRC/scripts/stack.sh" status
    echo
    _info "跑全部回归：bash $IC_SRC/scripts/stack.sh test"
}

list() {
    cat <<'EOF'
可调用的步骤（bash scripts/install.sh <名字>）：

  编译
    deps_system            系统包（build-essential/cmake/…）
    deps_python            numpy pandas openpyxl flask paho-mqtt（★不含 torch★）
    build_collector [--clean]   采集器 + 边缘 Web，全静态，约 20~25 分钟
    build_datasource       61850 模拟数据源（★独立一步，最容易漏★）
    build_tests            C++ 回归测试（默认不编）
    build_frontend_center  中心看板前端 + 契约类型（需 Node 18+，★仅构建期★）
    build_frontend_adv     边缘高级版前端 + 契约类型（同上）
    build_frontends        上面两个
    deps_node_test         Playwright（不装的话前端回归会被报成"跳过"而非失败）

  第三方依赖源码（让 bootstrap 不联网）
    vendor_pack   [包路径]  【有网的机器】打包 $IC_OUT/third_party 的**源码**
                            ★不含 install/★——带上它目标机会跳过编译、
                            直接链本机编出来的静态库，而且一句警告都没有
    vendor_unpack [包路径]  【目标机】落地 + sha256 校验，然后 build_collector
    vendor_check            查依赖源码完整性（12 个深处哨兵文件，比看目录靠谱）

  安装
    setup_run [--force]    运行目录 + stack.json 的四处绝对路径
    install_credentials    中心侧 ClickHouse 凭据 → /etc/dga/center-{sink,web}.env
                           （各 chmod 600，★不入库、一服务一文件绝不合并★）
    install_units  [组…]   渲染 systemd 单元模板并安装（默认 edge timers）
    enable_units   [组…]   enable --now（默认 edge timers）
    uninstall_units 组…    停用并删除单元（★不动数据★；★必须显式给组名★）

  组合
    all_edge               边缘机：编译 → 运行目录 → 单元 → 启用 → 验证
                           ★不含 north(结论上送)★，要送中心另跑 install_units north
    all_center             中心机：前端 + 三个中心服务
                           ★不含 ClickHouse/建表/账号/broker 镜像★，不是"从零到能用"
    verify                 stack.sh status

  组名：edge / north / center / timers / all，也可直接写单元名。

  路径用环境变量覆盖：
    IC_SRC=… IC_OUT=… IC_RUN=… bash scripts/install.sh all_edge
EOF
}

# ── 被 source 时到此为止（★不能 set -e★：那会让调用者的 shell 一失败就退出）──
if [ "${BASH_SOURCE[0]}" != "${0}" ]; then
    return 0 2>/dev/null || true
else
    set -uo pipefail
    if [ $# -eq 0 ]; then list; exit 0; fi
    fn="$1"; shift
    if ! declare -F "$fn" >/dev/null; then
        echo "没有这一步：$fn"; echo; list; exit 1
    fi
    "$fn" "$@"
fi
