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
#: 模拟数据源的演示场景，渲进 dga-61850-source.service。
#: ★默认 tour★：steady 那套的报警掩码几乎恒定（T1 恒 0、T3 全程恒定越一级、
#: 只有 T2 的乙炔跨 danger 那一下会动），装完中心 SOE 页是空的，**而且不报错**。
#: steady 不删 —— 它是 SOE 去抖那组实测数字的夹具，要用就显式指定。
#: 这套场景到底跨不跨阈值，由 edge_datasource/tests/test_demo_scenario.py
#: 拿**采集器自己那份评估器**算出来钉住，不靠人读台阶表。
IC_DGA_SCENARIO="${IC_DGA_SCENARIO:-tour}"
#: tour 的台阶秒数（9 个台阶一轮）。★必须 > poll_interval × SOE_HOLD_SAMPLES
#: = 5×5 = 25 秒★，否则"退回正常"跨不过去抖窗，CLEAR 事件会被静默吃掉。
#: 想快点看完一轮：IC_DGA_TOUR_STEP_SEC=60（9 分钟一轮）。
IC_DGA_TOUR_STEP_SEC="${IC_DGA_TOUR_STEP_SEC:-600}"

_G='\033[0;32m'; _Y='\033[1;33m'; _R='\033[0;31m'; _N='\033[0m'
_info() { echo -e "${_G}[INFO]${_N}  $*"; }
_warn() { echo -e "${_Y}[WARN]${_N}  $*"; }
_die()  { echo -e "${_R}[FAIL]${_N}  $*"; return 1; }
_step() { echo -e "\n${_G}══${_N} $* ${_G}══${_N}"
          echo "   源码=$IC_SRC  产物=$IC_OUT  运行=$IC_RUN"; }

# ── 分组：一台机器只装它该装的那几个 ─────────────────────────────────────────
# ★中心侧不默认启用★：边缘机装上 center-* 只会得到三个连不上 DI 库 的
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
        pkg-config gcc-9 g++-9 autoconf automake libtool python3 python3-pip \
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
        # ★不装 python3-paho-mqtt★ 发行版自带的是 1.x，而代码用 2.x 才有的
        # mqtt.CallbackAPIVersion —— 装了它，下面"在不在"的判断就会放行，
        # 两个北向服务随即以 3 秒一次的节奏崩溃重启（2026-12-09 实测 672 次）。
        # paho 是纯 Python，没有 numpy/pandas 那种二进制耦合，交给 pip 装最新即可。
        for p in python3-numpy python3-pandas python3-openpyxl python3-flask; do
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
    # ★paho 的判据是"有没有 2.x 的接口"，不是"在不在"★ 同 numpy/pandas 那条：
    # 装着不等于能用。1.x 也能 import，只是没有 CallbackAPIVersion。
    python3 -c "import paho.mqtt.client as c; c.CallbackAPIVersion" 2>/dev/null \
        || missing+=('paho-mqtt>=2')
    if [ ${#missing[@]} -gt 0 ]; then
        _info "用 pip 补：${missing[*]}"
        # ★必须 sudo★ 不带 sudo 时 pip 会 "Defaulting to user installation"
        # 装进 ~/.local —— 那是**第三层遮挡**（~/.local 比 /usr/local 还靠前），
        # 本来只有两层不一致，装完变三层，更难查。
        sudo pip3 install "${missing[@]}" --break-system-packages \
            || sudo pip3 install "${missing[@]}"
    fi

    if _py_abi_check; then
        # 装完回头核一遍：pip 说成功，不等于 import 到的就是新的那份（路径顺序会遮挡）
        if ! python3 -c "import paho.mqtt.client as c; c.CallbackAPIVersion" 2>/dev/null; then
            _die "paho-mqtt 装了但 import 到的仍是 1.x：$(python3 -c 'import paho.mqtt as m;print(m.__file__)' 2>&1)"
            return 1
        fi
        _info "numpy / pandas / flask / paho($(python3 -c 'import paho.mqtt as m;print(m.__version__)')) 就位"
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
    # ★中心侧 DI 库 凭据：不进仓库，只落在本机 chmod 600 的文件里★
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
            { echo "# $svc 的 DI 库 凭据（chmod 600，★绝不入库★）"
              echo "$p"; } | sudo tee "$f" >/dev/null
            _info "$envf ← 从 $svc.service 抢救出来"
        else
            { echo "# $svc 的 DI 库 凭据（chmod 600，★绝不入库★）"
              echo "DI_USER="; echo "DI_PASSWORD="; } | sudo tee "$f" >/dev/null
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
    # ★场景名拼错要在这里炸，不能等运行时★ 模拟源对不认识的名字返回 2，
    # 而单元是 Restart=always —— 表现是无穷重启，journal 里刷同一行，
    # 而 `systemctl is-enabled` 还是 enabled、status 一眼看过去像"在起"。
    case "$IC_DGA_SCENARIO" in
        steady|tour) ;;
        *) _die "IC_DGA_SCENARIO=$IC_DGA_SCENARIO 不认识（只能 steady 或 tour）"
           return 1 ;;
    esac
    # ★DI_URL 会被渲进单元文件★ 单元文件是 644、systemctl cat 谁都看得见，
    # 所以 URL 里不许带 user:pass@ —— 口令只能在 600 的 EnvironmentFile 里。
    case "$DI_URL" in
        *://*:*@*|*://*@*) _die "DI_URL 里带了账号口令（user:pass@），不能渲进单元文件；口令请放配置文件的 DI_ADMIN_PASSWORD"; return 1 ;;
    esac
    install_credentials || return 1
    local n=0
    while read -r u; do
        local tpl="$IC_SRC/scripts/systemd/$u.in"
        [ -f "$tpl" ] || { _warn "没有模板 $u.in，跳过"; continue; }
        # ★整文件替换，不逐行处理★ 多行 ExecStart 带续行反斜杠，
        # 逐行 sed / while read 会把续行和缩进弄坏，而 systemd 对缩进敏感。
        sudo mkdir -p "$IC_UNIT_DIR"
        python3 - "$tpl" "$IC_SRC" "$IC_BUILD" "$IC_RUN" \
                 "$IC_DGA_SCENARIO" "$IC_DGA_TOUR_STEP_SEC" "$DI_URL" "$DI_DB_NAME" \
                 <<'PY' | sudo tee "$IC_UNIT_DIR/$u" >/dev/null
import sys
t = open(sys.argv[1], encoding='utf-8').read()
for k, v in (('@SRC@', sys.argv[2]), ('@BUILD@', sys.argv[3]), ('@RUN@', sys.argv[4]),
             ('@SCENARIO@', sys.argv[5]), ('@TOURSTEP@', sys.argv[6]),
             ('@DI_URL@', sys.argv[7]), ('@DI_DB@', sys.argv[8])):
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
    _warn "  · DI 库 本身（本机是系统服务，不由本脚本安装）"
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


# ═══════════════════════════════════════════════════════════════════════════
#  演示环境：一键装 / 一键停 / 一键清
# ═══════════════════════════════════════════════════════════════════════════
#
# ★为什么是 install.sh 里的函数而不是单独一个脚本★
#   路径根（IC_SRC/IC_OUT/IC_RUN/IC_BUILD）、单元分组、凭据目录这些定义只许有
#   一份。另起一个 demo.sh 就是第二个入口，两边的默认值早晚会漂 ——
#   而漂移的表现是"demo.sh 装到了 A，stack.sh 查的是 B"，两边都不报错。
#
# ★这一组函数不碰"库本身"★
#   DI 库的安装、启动、磁盘规划归现场运维（用户说会提前准备好）。
#   这里只做三件事：连上去、建表、建最小权限账号。所以全程只走 HTTP，
#   ★不调用任何客户端二进制★ —— fork 版的客户端叫什么名字我们不该假设。

#: ── 配置文件：$DI_CONF（默认 $IC_CRED_DIR/di-admin.env）──────────────────────
#: 内容就是 KEY=VALUE 几行（DI_URL / DI_ADMIN_USER / DI_ADMIN_PASSWORD /
#: DI_DB_NAME / DI_SINK_USER / DI_WEB_USER），模板见 `install.sh init_config`。
#: ★优先级：环境变量 > 配置文件 > 内置默认★ 临时改一次不必动文件。
#: ★不用 source 去读★：配置文件是人手写的，被当成 shell 执行的话，
#:   口令里带个 `$` 或反引号就会被展开/执行；这里只按行解析、只认白名单键。
#: ★这份是"管理员"凭据，与 center-{sink,web}.env 是两码事★：
#:   那两份是服务运行时用的最小权限账号，systemd 会读；本文件只给装机脚本读，
#:   ★任何 .service 模板都不许 EnvironmentFile 它★（否则服务拿到管理员权限）。
DI_CONF="${DI_CONF:-$IC_CRED_DIR/di-admin.env}"
_DI_CONF_KEYS="DI_URL DI_ADMIN_USER DI_ADMIN_PASSWORD DI_DB_NAME DI_SINK_USER DI_WEB_USER"
_load_di_conf() {
    [ -r "$DI_CONF" ] || return 0
    # ★权限不对要出声，不拦★：拦了会让"能用的演示"因为一个 chmod 起不来，
    # 但管理员口令躺在 644 的文件里，该让人知道。
    local mode; mode=$(stat -c '%a' "$DI_CONF" 2>/dev/null)
    case "$mode" in
        600|400) ;;
        *) echo -e "${_Y}[WARN]${_N}  $DI_CONF 权限是 $mode，含管理员口令应为 600：sudo chmod 600 $DI_CONF" >&2 ;;
    esac
    local line k v
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%$'\r'}"
        case "$line" in ''|'#'*) continue ;; esac
        k="${line%%=*}"; v="${line#*=}"
        k="${k//[[:space:]]/}"
        case " $_DI_CONF_KEYS " in *" $k "*) ;; *)
            echo -e "${_Y}[WARN]${_N}  $DI_CONF 里有不认识的键 '$k'，已忽略（认：$_DI_CONF_KEYS）" >&2
            continue ;; esac
        # 首尾空白去掉（`KEY = value` 的写法）；引号里的空白留着
        v="${v#"${v%%[![:space:]]*}"}"; v="${v%"${v##*[![:space:]]}"}"
        # 去掉成对的外层引号；其余原样，不做任何展开
        case "$v" in
            \"*\") v="${v#\"}"; v="${v%\"}" ;;
            \'*\') v="${v#\'}"; v="${v%\'}" ;;
        esac
        # ★环境变量已给就不覆盖★
        [ -z "${!k:-}" ] && printf -v "$k" '%s' "$v"
    done < "$DI_CONF"
}
_load_di_conf

#: DI 库连接参数（★只在本组函数内用★，与 stack.sh 的 IC_DI_* 同名同义）
DI_URL="${DI_URL:-${IC_DI_URL:-http://localhost:8123}}"
#: 管理员账号 —— 建库建表建账号要它。演示环境常是 default。
DI_ADMIN_USER="${DI_ADMIN_USER:-default}"
DI_ADMIN_PASSWORD="${DI_ADMIN_PASSWORD:-}"
#: 目标库名。★可改成临时库名来做演练★，建表语句里的 center. 会一起改写。
DI_DB_NAME="${DI_DB_NAME:-center}"
#: 两个最小权限账号的名字（演练时可加后缀，避免动到线上账号）
DI_SINK_USER="${DI_SINK_USER:-center_sink}"
DI_WEB_USER="${DI_WEB_USER:-center_web}"
#: 非交互：设成 1 就不再 read 任何东西（CI / 脚本串联用）
DI_YES="${DI_YES:-0}"

#: 问管理员口令。★只在真要用的时候问，且不回显、不打印★
_di_need_admin() {
    [ -n "$DI_ADMIN_PASSWORD" ] && return 0
    if [ "$DI_YES" = 1 ] || [ ! -t 0 ]; then
        _die "缺 DI_ADMIN_PASSWORD（非交互模式下必须由环境变量给）"
        _warn "  export DI_ADMIN_PASSWORD=…   然后重跑"
        return 1
    fi
    printf "  DI 库管理员 [%s] 的口令: " "$DI_ADMIN_USER" >&2
    read -rs DI_ADMIN_PASSWORD; echo >&2
    [ -n "$DI_ADMIN_PASSWORD" ] || { _die "口令为空"; return 1; }
}

#: 会话 id。★建表必须带它★ —— schema.sql 第一条是
#:   SET allow_experimental_window_functions = 1
#: 而 HTTP 接口**每个请求就是一个独立会话**，不带 session_id 的话这条 SET
#: 只对它自己那一个请求生效，后面两条 CREATE VIEW 照样会被顶回来：
#:   "The support for window functions is experimental…"。
#: 走客户端二进制时是一个连接一路到底，所以老文档那条命令没踩到这个。
#: ★不要改成在 URL 里硬塞 allow_experimental_window_functions★：
#: 那是把某个版本特有的设置名写死进脚本，换版本就变成 "Unknown setting"。
#: 用会话的话，SET 仍然来自 schema.sql 自己，版本不认就在那一条上报错 —— 对位。
DI_SESSION="${DI_SESSION:-}"

#: 执行一条 SQL（管理员身份）。stdout = 结果，非 0 = 失败。
#: ★口令走 -u 不拼进 URL★ —— URL 会进 curl 的进程名、也会进库的 query_log。
_di_sql() {
    local sql="$1" out rc url="$DI_URL/"
    [ -n "$DI_SESSION" ] && url="$DI_URL/?session_id=$DI_SESSION"
    out=$(curl -s --max-time 60 -u "$DI_ADMIN_USER:$DI_ADMIN_PASSWORD" \
               "$url" --data-binary "$sql" 2>&1); rc=$?
    printf '%s' "$out"
    [ $rc -eq 0 ] || return $rc
    # ★库把错误也用 200 返回过★，所以不能只看 curl 的退出码
    case "$out" in *"DB::Exception"*|*"Code: "*) return 1 ;; esac
    return 0
}

init_config() {   # 生成 DI 库连接配置模板（不覆盖已有文件）
    _step "DI 库连接配置 → $DI_CONF"
    if [ -e "$DI_CONF" ]; then
        _info "已存在，不覆盖：$DI_CONF（想重来请先自己删掉）"
        return 0
    fi
    sudo mkdir -p "$(dirname "$DI_CONF")" || return 1
    # ★口令留空，不填占位词★ 填个 changeme 之类的，没改就会被当成真口令去登录，
    # 失败原因是"认证失败"而不是"你没填"。
    sudo tee "$DI_CONF" >/dev/null <<'EOF'
# DI 库连接参数（装机脚本 install.sh 读；★管理员凭据，chmod 600，不入库★）
# 优先级：环境变量 > 本文件 > 内置默认。只认 KEY=VALUE，不做 shell 展开。
# ★服务运行时用的是 center-sink.env / center-web.env，与本文件无关，也不许互相合并★
DI_URL=http://localhost:8123
DI_ADMIN_USER=default
DI_ADMIN_PASSWORD=
# DI_DB_NAME=center
# DI_SINK_USER=center_sink
# DI_WEB_USER=center_web
EOF
    sudo chmod 600 "$DI_CONF"
    _info "已生成模板（600）。填好 DI_URL / DI_ADMIN_PASSWORD 后：bash $0 show_config 核对，bash $0 preflight 自检"
}

show_config() {   # 打出生效的连接参数及来源（口令不打印）
    _step "DI 库连接参数（生效值）"
    echo "    配置文件   $DI_CONF  $([ -r "$DI_CONF" ] && echo 已读到 || echo ★没有这个文件★)"
    echo "    DI_URL            $DI_URL"
    echo "    DI_ADMIN_USER     $DI_ADMIN_USER"
    echo "    DI_ADMIN_PASSWORD $([ -n "$DI_ADMIN_PASSWORD" ] && echo "已设（${#DI_ADMIN_PASSWORD} 个字符）" || echo ★未设★)"
    echo "    DI_DB_NAME        $DI_DB_NAME"
    echo "    DI_SINK_USER      $DI_SINK_USER    DI_WEB_USER $DI_WEB_USER"
}

db_check() {    # DI 库通不通 + 什么版本
    _step "检查 DI 库：$DI_URL"
    local p
    p=$(curl -s --max-time 10 "$DI_URL/ping" 2>&1)
    case "$p" in
        Ok*) _info "/ping 正常" ;;
        *)   _die "连不上 $DI_URL —— 先确认 DI 库已启动（本机单元名 ${IC_DI_UNIT:-skd-server}）"
             return 1 ;;
    esac
    _di_need_admin || return 1
    local v
    v=$(_di_sql "SELECT version()") || { _die "管理员认证失败：$v"; return 1; }
    _info "版本 $v"
    # ★版本不是装饰★ SOE 视图依赖窗口函数的行为，建表语法也随大版本变
    # （4.x 起 建表 ORDER BY→SORT BY、引擎名 上游的 MergeTree 一族→SkStore 一族，认证头也改名）。
    # 已验证：21.8（老写法，已不再维护）、4.20.03（2026-12-09 在隔离实例上
    # 把 db_schema / db_users / soe_debounce_check / center_web 接口全跑过）。
    # 别的版本必须先跑 soe_debounce_check 再信那套 SOE（见 schema.sql 顶部）。
    case "$v" in
        4.20.*) : ;;
        *) _warn "★本项目的建表语句与 SOE 视图只在 Skd 4.20.x 上验证过，当前是 $v★"
           _warn "  建表语句用的是 4.x 写法（SORT BY / DedupSkStore），旧版会语法错误"
           _warn "  装完务必跑：bash $IC_SRC/scripts/stack.sh test  看 soe_debounce 那条" ;;
    esac
}

db_schema() {   # 建库建表建视图。参数：可选的库名（默认 $DI_DB_NAME）
    local target="${1:-$DI_DB_NAME}"
    _step "建表 → 库 $target"
    _di_need_admin || return 1
    # ★整个建表过程共用一个会话★，否则 schema.sql 的第一条 SET 传不到建视图那两条。
    local DI_SESSION="dga_schema_$$_$(date +%s)"
    local f n=0
    for f in schema.sql schema_current.sql schema_waveform.sql migrate_v4_reserved.sql; do
        local path="$IC_SRC/center_sink/di/$f"
        [ -f "$path" ] || { _warn "没有 $f，跳过"; continue; }
        echo "  ── $f"
        # ★一条语句一个请求★ 这个库的 HTTP 接口不收多语句（见 schema_current.sql
        # 顶部那行注释）。原来文档让人走客户端二进制，而 fork 版叫什么我们不知道，
        # 所以改成在这里拆开发 —— 顺带把注释里的 `;` 和视图体里的 `--` 处理掉。
        # python 直接吐出 NUL 分隔的语句，bash 用 read -d '' 收 —— 不用 tr 来回倒腾。
        # ★用进程替换不用管道★：管道会把 while 丢进子 shell，计数器 n 加完就没了。
        local st r
        while IFS= read -r -d '' st; do
            [ -n "${st//[[:space:]]/}" ] || continue
            if ! r=$(_di_sql "$st"); then
                _die "这条失败了：$(printf '%.90s' "$st")…"
                echo "    $r" >&2
                return 1
            fi
            n=$((n+1))
        done < <(python3 - "$path" "$target" <<'PY'
import re, sys
src, target = sys.argv[1], sys.argv[2]
s = open(src, encoding="utf-8").read()
# ★只去整行注释★ 行尾的 `--` 不能碰：视图体里有带 -- 的表达式，
# 一刀切会把 SQL 砍断，而砍断之后报的错和注释毫无关系。
s = "\n".join(l for l in s.split("\n") if not l.lstrip().startswith("--"))
if target != "center":
    # 演练库：把写死的 center. 前缀整体改写，这样建表脚本能指向临时库，
    # ★绝不让演练跑到生产库上★（soe_debounce_check 用的是同一招）。
    s = re.sub(r"\bcenter\.", target + ".", s)
    s = re.sub(r"(DATABASE IF NOT EXISTS )center\b", r"\1" + target, s)
for st in s.split(";"):
    if st.strip():
        sys.stdout.write(st.strip() + ";\0")
PY
)
    done
    _info "执行了 $n 条语句"
    # ★视图必须回头验★ CREATE VIEW IF NOT EXISTS 对**已存在**的视图是静默空操作：
    # 改了 SOE 口径却忘了 DROP，库里跑的还是老视图，而脚本一路绿灯。
    local views
    views=$(_di_sql "SELECT name FROM sk_info.tables WHERE database='$target' AND engine='View' ORDER BY name FORMAT TSV")
    _info "视图：$(echo "$views" | tr '\n' ' ')"
    _warn "★改过 SOE 口径的话，视图要先 DROP 再建★ —— 本函数不会替你删"
    _warn "  验证：bash $IC_SRC/scripts/stack.sh test   看 soe_debounce 那条"
}

db_users() {    # 建两个最小权限账号 + 写凭据文件
    _step "最小权限账号：$DI_SINK_USER(读写) / $DI_WEB_USER(只读)"
    _di_need_admin || return 1
    local target="${1:-$DI_DB_NAME}"
    # ★先看库支不支持 SQL 建账号★ 账号也可能是 users.xml 管的，那就不是脚本的活。
    local probe
    if ! probe=$(_di_sql "SELECT name FROM sk_info.users FORMAT TSV"); then
        _die "读不到 sk_info.users：$probe"
        _warn "  这台机器的账号可能由配置文件（users.xml 一类）管理 —— 那就不能用 SQL 建。"
        _warn "  请手工建两个账号并把口令写进 $IC_CRED_DIR/center-{sink,web}.env，然后跳过本步。"
        return 1
    fi
    local u pw f exists
    for pair in "$DI_SINK_USER:center-sink.env:INSERT,SELECT" "$DI_WEB_USER:center-web.env:SELECT"; do
        u="${pair%%:*}"; local rest="${pair#*:}"; f="$IC_CRED_DIR/${rest%%:*}"; local grants="${rest##*:}"
        exists=$(printf '%s\n' "$probe" | grep -Fx "$u" || true)
        if [ -n "$exists" ]; then
            # ★绝不改已存在账号的口令★ 一改，正在跑的服务立刻认证失败，
            # 而它们的日志只会说 Authentication failed，不会说"刚被人改了口令"。
            _info "$u 已存在，不动它的口令"
        else
            pw=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)
            local cerr
            if ! cerr=$(_di_sql "CREATE USER IF NOT EXISTS $u IDENTIFIED WITH plaintext_password BY '$pw'"); then
                _die "建账号 $u 失败"
                # ★把库的原话打出来★ 原来这里是 >/dev/null，只剩一句"失败"，
                # 看不出是没权限、语法不认还是账号由配置文件管。
                # 口令不能进输出：库有时会把整条语句回显在报错里，所以先抹掉。
                printf '    库返回：%s\n' "$(printf '%s' "$cerr" | sed "s/$pw/******/g" | head -c 400)" >&2
                _warn "  常见原因：① 管理员 $DI_ADMIN_USER 没有账号管理权限（GRANT ACCESS MANAGEMENT / access_management）"
                _warn "            ② 账号由 users.xml 一类配置文件管理，不能用 SQL 建"
                _warn "  处理：换一个有账号管理权限的 DI_ADMIN_USER，或手工建两个账号，"
                _warn "        把口令写进 $IC_CRED_DIR/center-{sink,web}.env（DI_USER=/DI_PASSWORD=，600）后跳过本步"
                return 1
            fi
            # 口令只往 600 的凭据文件里写，★不打印、不进日志★
            { echo "# $u 的 DI 库凭据（chmod 600，★绝不入库★）"
              echo "DI_USER=$u"; echo "DI_PASSWORD=$pw"; } | sudo tee "$f" >/dev/null
            sudo chmod 600 "$f"
            _info "$u 已建，口令写入 $f（600）"
        fi
        local gerr
        gerr=$(_di_sql "GRANT $grants ON $target.* TO $u") \
            || _warn "给 $u 授权失败：$(printf '%s' "$gerr" | head -c 200)"
    done
    _warn "★一个服务一份 env，绝不合并★ systemd 的 EnvironmentFile 后写的同名变量会覆盖先写的"
}

migrate_credentials() {   # 老机器：把 CLICKHOUSE_* 换成 DI_*
    _step "迁移凭据键名 CLICKHOUSE_* → DI_*"
    # ★install_credentials 见文件存在就跳过★，所以改名之后它不会帮你改键名：
    # 两个中心服务会拿着 CLICKHOUSE_PASSWORD 启动、读不到 DI_PASSWORD，
    # 然后以"Authentication failed"收场 —— 日志里没有一个字提到改名。
    local f n=0
    for f in "$IC_CRED_DIR"/center-sink.env "$IC_CRED_DIR"/center-web.env; do
        [ -f "$f" ] || { _info "$(basename "$f") 不存在，跳过"; continue; }
        if ! sudo grep -q '^CLICKHOUSE_' "$f" 2>/dev/null; then
            _info "$(basename "$f") 已经是新键名"; continue; fi
        # 备份就放在 /etc/dga 里、同样 600 —— ★不要备份到 /tmp★，那是口令外泄
        sudo cp -a "$f" "$f.bak.$(date +%Y%m%d%H%M%S)"
        sudo sed -i 's/^CLICKHOUSE_URL=/DI_URL=/; s/^CLICKHOUSE_USER=/DI_USER=/;
                     s/^CLICKHOUSE_PASSWORD=/DI_PASSWORD=/; s/^CLICKHOUSE_DB=/DI_DB=/' "$f"
        sudo chmod 600 "$f"
        n=$((n+1)); _info "$(basename "$f") 已改键名（原件留了 .bak，同为 600）"
    done
    [ "$n" = 0 ] && return 0
    _warn "★单元也要重渲染★ 它们的 Environment= 行里是老键名："
    _warn "  bash $0 install_units center north && sudo systemctl daemon-reload"
}

broker_image() {   # MQTT broker 的 docker 镜像
    _step "broker 镜像 docker_mqtt:latest"
    command -v docker >/dev/null || { _die "没有 docker —— broker 跑不起来，中心链路会断"; return 1; }
    if docker image inspect docker_mqtt:latest >/dev/null 2>&1; then
        _info "镜像已存在"; return 0; fi
    # ★Dockerfile 在仓库里，但基础镜像要联网拉★（FROM eclipse-mosquitto:2）
    # 离线机器走 docker save / docker load，不要在这里卡住。
    _info "本地没有，开始构建（基础镜像 eclipse-mosquitto:2 需要联网）"
    docker build -f "$IC_SRC/center_sink/mqtt/Dockerfile.mqtt" \
                 -t docker_mqtt:latest "$IC_SRC/center_sink/mqtt" \
      || { _die "构建失败"
           _warn "  离线机器：在有网的机器上 docker save docker_mqtt:latest | gzip > mqtt.tgz"
           _warn "            本机    gunzip -c mqtt.tgz | docker load"
           return 1; }
    _info "镜像已构建"
}

preflight() {   # ★在那 25 分钟的编译之前，先把能挡路的全查一遍★
    _step "装机前自检"
    # 放在编译前的理由：编译 20~25 分钟，编完才发现没有 gcc-9 / 库连不上 / 没装
    # docker，是最打击人的失败方式。这里一次性把清单打出来。
    local bad=0 miss=()
    _chk() { # 名称 命令… ：成功打 ✓，失败打 ✗ 并记一笔
        local n="$1"; shift
        if "$@" >/dev/null 2>&1; then echo "    ✓ $n"
        else echo "    ✗ $n"; miss+=("$n"); bad=$((bad+1)); fi
    }
    _chk "gcc-9（bootstrap 里是硬指定，不是建议）" command -v gcc-9
    _chk "g++-9"            command -v g++-9
    _chk "cmake"            command -v cmake
    # ★libmodbus 的 configure 是现场 autoreconf 生成的★ 缺 automake（aclocal 在它里面）
    # 会一路编到第 5 个依赖才炸："aclocal: not found"。而 bootstrap 里
    # apt-get install 失败只是 warn，所以前面 4 个依赖照常编完、白等十几分钟。
    _chk "automake（aclocal）" command -v aclocal
    _chk "autoconf（autoreconf）" command -v autoreconf
    _chk "libtool"          command -v libtoolize
    _chk "python3"          command -v python3
    _chk "docker（broker 要用）" command -v docker
    _chk "DI 库 /ping"      bash -c "curl -s --max-time 5 '$DI_URL/ping' | grep -q Ok"
    # ★/ping 通 ≠ 能用★ /ping 是不带凭据的健康检查，口令错、账号没了它照样回 Ok。
    # 本机 2026-12-09 就是这个样子：ping 正常，而 default 和 center_sink 都认证失败。
    # 只验 ping 就打 ✓，等于把"口令不对"推到 25 分钟编译之后才爆 —— 那正是
    # preflight 要挡的那类失败。所以这里**真发一条查询**。
    if [ -n "$DI_ADMIN_PASSWORD" ]; then
        _chk "DI 库 管理员可登录" bash -c \
          "curl -s --max-time 10 -u '$DI_ADMIN_USER:$DI_ADMIN_PASSWORD' '$DI_URL/' \
             --data-binary 'SELECT 1' | grep -q '^1'"
    else
        echo "    ? DI 库 管理员口令未给 —— ★这一项没验★"
        echo "      给上 DI_ADMIN_PASSWORD 再跑一次，别等编译完才发现登不上"
    fi
    if [ -d "$IC_SRC/adv_edge_web/frontend/dist" ] && [ -d "$IC_SRC/center_web/frontend/dist" ]; then
        echo "    ✓ 前端 dist 已存在（可以不装 node）"
        _warn "      ★但它是上次构建的产物★：改过前端源码就必须重编，否则页面还是旧的"
    else
        _chk "npm（没有 dist 就必须现编前端）" command -v npm
    fi
    _chk "依赖源码完整（12 个哨兵）" bash -c "cd '$IC_SRC' && for f in nlohmann/json.hpp httplib.h sqlite-src/sqlite3.c openssl-src/Configure; do [ -e third_party/\$f ] || exit 1; done"
    echo
    if [ "$bad" -gt 0 ]; then
        _die "有 $bad 项不满足：${miss[*]}"
        _warn "  gcc-9 / cmake / automake / docker 缺 → bash $0 deps_system"
        _warn "  DI 库连不上          → 先把库装好起好（本脚本不装库）"
        return 1
    fi
    _info "自检全过，可以往下装"
}

all_demo() {    # ★一键装演示环境★
    _step "演示环境一键安装"
    cat <<'TIP'
  这一步会做：自检 → 编译(20~25分钟) → 运行目录 → 建表 → 建账号 →
              broker 镜像 → 装单元 → 启用 → 验证
  ★不会做★：装 DI 库本身、装 docker 本身。那两样请提前准备好。

  连接参数（没给就会问）：
      export DI_URL=http://localhost:8123
      export DI_ADMIN_USER=default
      export DI_ADMIN_PASSWORD=…
TIP
    preflight          || return 1
    _di_need_admin     || return 1      # 早点问，别等编译完再卡在这
    deps_system        || return 1
    deps_python        || return 1
    build_collector    || return 1
    build_datasource   || return 1
    setup_run          || return 1
    db_schema          || return 1
    db_users           || return 1
    broker_image       || _warn "broker 镜像没搞定 —— 边缘链路照常，中心链路会断"
    install_units edge north center timers || return 1
    migrate_credentials
    enable_units  edge north center timers || return 1
    # ★不能无条件宣布"就绪"★ 单元 enable --now 成功只说明"起了"，
    # 不说明库连得上、broker 起得来。2026-12-09 就出现过：打着"就绪"，
    # 而 broker 没起、中心库读不到、两个北向服务在反复重启。
    _step "收尾核对"
    local notready=()
    curl -s --max-time 5 "$DI_URL/ping" | grep -q Ok || notready+=("DI 库 $DI_URL /ping 不通")
    ss -ltn 2>/dev/null | grep -q ":15631 " || notready+=("MQTT broker :15631 没在监听（北向会断）")
    for u in center-web center-sink-consumer edge-result-uploader; do
        [ "$(systemctl is-active "$u" 2>/dev/null)" = active ] || notready+=("$u 不是 active（$(systemctl is-active "$u" 2>/dev/null)）")
    done
    if [ ${#notready[@]} -gt 0 ]; then
        _step "★演示环境尚未完全就绪★"
        printf '    ✗ %s\n' "${notready[@]}"
        _warn "  查原因：journalctl -u <单元名> -n 30 --no-pager；总览：bash $IC_SRC/scripts/stack.sh status"
    else
        _step "演示环境就绪"
    fi
    bash "$IC_SRC/scripts/stack.sh" status
    _info "页面：:15680 边缘HMI  :15681 边缘高级版  :15690 中心看板"
    _info "模拟源场景 $IC_DGA_SCENARIO，台阶 ${IC_DGA_TOUR_STEP_SEC}s × 9 = 一轮 $((IC_DGA_TOUR_STEP_SEC * 9 / 60)) 分钟"
    _info "  T1 全程正常 / T2 局放逐级发展→检修复原 / T3 过热+一次负荷高峰"
    _warn "★中心 SOE 页要等事件攒出来★ 第一条 SET 在一两分钟内就有（乙炔检出），"
    _warn "  但一轮完整的升级+复原要 $((IC_DGA_TOUR_STEP_SEC * 9 / 60)) 分钟。想快点看完："
    _warn "  IC_DGA_TOUR_STEP_SEC=60 bash $0 install_units edge && sudo systemctl restart dga-61850-source"
    _warn "★这三个页面都没有鉴权★，别映射到公网"
}

demo_stop() {   # ★一键全停：不留任何常驻进程和定时器★
    _step "停止演示环境"
    bash "$IC_SRC/scripts/stack.sh" stop
    # ★定时器不在 stack.sh stop 的清单里★ 只停服务的话，
    # dga-rate-baseline / dga-db-maintenance 到点照样起来跑一次，
    # 而那时采集器已经停了 —— 看上去"停干净了"，其实还在定时读写库。
    _step "停定时器（★stack.sh stop 不管这两个★）"
    local t
    for t in dga-rate-baseline.timer dga-db-maintenance.timer; do
        sudo systemctl stop "$t" 2>/dev/null
        printf "    %-28s %s\n" "$t" "$(systemctl is-active "$t" 2>/dev/null)"
    done
    # docker 容器：单元是 --rm 的，stop 之后应该自己没了，查一下别留着占内存
    if command -v docker >/dev/null && [ -n "$(docker ps -q -f name=ic_mqtt 2>/dev/null)" ]; then
        _warn "ic_mqtt 容器还在，强制停"
        docker rm -f ic_mqtt >/dev/null 2>&1
    fi
    _step "确认没有残留"
    local left
    left=$(systemctl list-units --state=running 'dga-*' 'industrial-*' 'edge-*' 'center-*' \
             --no-legend --no-pager 2>/dev/null | awk '{print $1}')
    if [ -n "$left" ]; then _warn "还在跑：$left"; else _info "本项目的服务与定时器都已停"; fi
    docker ps --format '    docker: {{.Names}}' 2>/dev/null | grep -E 'ic_mqtt|ic_sims' || true
    # ★单元停了 ≠ 端口放了★ 本项目的端口可能被**别人的进程**占着。
    # 2026-12-09 本机实测：15631（MQTT）被一个跑了 19 天的 `python3 web/server.py`
    # 占着，与本项目无关。那种情况下 broker 根本 bind 不上，北向一直是断的，
    # 而 systemctl 看一切正常。★更坏的是 httplib 默认开 SO_REUSEPORT★ ——
    # 两个实例能同时 bind 成功，内核轮流分连接，于是"时好时坏"。
    # 所以停完要把端口再扫一遍，并且**说清楚占用者是不是我们自己的**。
    _step "端口是否放干净"
    local p who mine
    for p in 15631:MQTT 15638:模拟源 15680:边缘HMI 15681:边缘高级版 15690:中心看板; do
        who=$(ss -lntp 2>/dev/null | grep -w "${p%%:*}" | head -1)
        if [ -z "$who" ]; then
            printf "    %-6s %-12s ${_G}%s${_N}\n" "${p%%:*}" "${p##*:}" "已释放"
        else
            mine=$(printf '%s' "$who" | grep -cE 'industrial_coll|edge_web_server|dga_61850|docker|mosquitto' || true)
            if [ "$mine" != 0 ]; then
                printf "    %-6s %-12s ${_R}%s${_N}\n" "${p%%:*}" "${p##*:}" "仍被本项目占用 ← 没停干净"
            else
                printf "    %-6s %-12s ${_Y}%s${_N}\n" "${p%%:*}" "${p##*:}" "被别的程序占着（不是我们的，没动它）"
                printf "      %s\n" "$(printf '%s' "$who" | sed 's/.*users://')"
            fi
        fi
    done
    _info "★DI 库没有停★ —— 它是公共服务，要停请自己 systemctl stop ${IC_DI_UNIT:-skd-server}"
}

demo_purge() {  # ★清理：删数据，不删代码★
    local target="${1:-$DI_DB_NAME}"
    _step "清理演示环境（目标库：$target）"
    cat <<TIP
  会删掉：
    · 库 $target 的**全部表和视图**（整库 DROP）
    · 边缘 SQLite 库 $IC_DB 及其 WAL
    · docker 容器 ic_mqtt / ic_sims 和镜像 docker_mqtt:latest
    · systemd 单元（edge/north/center/timers）
  ★不会删★：源码、编译产物、$IC_CRED_DIR 里的凭据、DI 库本身
TIP
    # ★先把要删的东西摆出来再问★ "DROP DATABASE center" 这句话本身不含信息量：
    # 看不见里面是三张演示表还是三年归档。库名打错一个字母、或者 DI_DB_NAME
    # 被某个 env 文件改过，确认环节照样会通过 —— 因为要确认的只是那个名字。
    # ★_di_need_admin 的交互提问必须让人看见★ 它在没口令时会 read 一个口令；
    # 把它的 stderr 丢掉的话，提示语没了而脚本停在那儿等输入 —— 看起来是卡死。
    local inv irc
    if _di_need_admin; then
        inv=$(_di_sql "SELECT name, engine, formatReadableSize(total_bytes), total_rows
                       FROM sk_info.tables WHERE database='$target'
                       ORDER BY name FORMAT TSV"); irc=$?
        # ★必须看返回码★ _di_sql 失败时把库的报错原文打在 stdout 上
        # （这个库连错误也用 200 返回）。不看 rc 的话，"Authentication failed"
        # 会被当成表清单印在"库里现在有"底下 —— 读起来就是"库是空的/有张怪表"。
        if [ $irc -ne 0 ]; then
            _warn "列不出库里有什么：$(printf '%.120s' "$inv")"
            _warn "  ★下面的确认等于只核对了库名★"
        elif [ -n "$inv" ]; then
            echo "  ── 库 $target 现在有（名字 / 引擎 / 占用 / 行数）──"
            printf '%s\n' "$inv" | sed 's/^/    /'
        else
            echo "  ── 库 $target 里一张表都没有（或者这个库不存在）──"
        fi
    else
        _warn "没有管理员口令，列不出要删什么 —— 下面的确认等于只核对了库名"
    fi
    if [ "$DI_YES" != 1 ]; then
        if [ ! -t 0 ]; then _die "非交互模式要清理请显式 DI_YES=1"; return 1; fi
        printf "  确认清理？把库名打出来确认 [$target]: " >&2
        local ans; read -r ans
        [ "$ans" = "$target" ] || { _info "输入不符，已取消"; return 1; }
    fi
    demo_stop
    _step "删 systemd 单元"
    uninstall_units edge north center timers
    _step "删库 $target"
    if _di_need_admin; then
        _di_sql "DROP DATABASE IF EXISTS $target" >/dev/null \
            && _info "已 DROP DATABASE $target" || _warn "DROP 失败（可能本来就没有）"
    else
        _warn "没有管理员口令，库没删"
    fi
    _step "删边缘库与运行目录里的数据"
    sudo rm -f "$IC_DB" "$IC_DB-wal" "$IC_DB-shm" 2>/dev/null
    _info "已删 $IC_DB（★stack.json 等配置留着★）"
    _step "删 docker"
    if command -v docker >/dev/null; then
        docker rm -f ic_mqtt ic_sims >/dev/null 2>&1
        docker image rm -f docker_mqtt:latest >/dev/null 2>&1 && _info "镜像已删" || true
    fi
    _info "清理完成。重建：bash $0 all_demo"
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
    init_config            生成 DI 库连接配置模板 $DI_CONF（管理员凭据，600）
    show_config            打出生效的连接参数与来源（口令不打印）
    install_credentials    中心侧 DI 库 凭据 → /etc/dga/center-{sink,web}.env
                           （各 chmod 600，★不入库、一服务一文件绝不合并★）
    install_units  [组…]   渲染 systemd 单元模板并安装（默认 edge timers）
    enable_units   [组…]   enable --now（默认 edge timers）
    uninstall_units 组…    停用并删除单元（★不动数据★；★必须显式给组名★）

  演示环境（★一键★）
    all_demo               自检 → 编译 → 建表 → 建账号 → broker 镜像 → 单元 → 启用 → 验证
                           ★不装 DI 库本身、不装 docker★，那两样请提前准备好
    demo_stop              一键全停：9 个服务 + ★两个定时器★ + docker 容器
                           （stack.sh stop 不管定时器，停完它们到点照样起来读写库）
    demo_purge [库名]      清理：整库 DROP + 删边缘 SQLite + 删容器镜像 + 卸单元
                           ★只删数据不删代码★；要打出库名确认，或 DI_YES=1

  演示环境的零件（all_demo 会按序调用，也可单独跑）
    preflight              装机前自检（gcc-9/cmake/docker/库连通/前端 dist/依赖源码）
    db_check               DI 库通不通 + 版本（非 4.20.x 会提醒去验建表与 SOE 视图）
    db_schema  [库名]      建库建表建视图（HTTP 逐条发，★不依赖任何客户端二进制★）
    db_users   [库名]      建 center_sink(读写)/center_web(只读)，口令随机、只写 600 的 env
    migrate_credentials    老机器：把 /etc/dga/*.env 里的 CLICKHOUSE_* 换成 DI_*
    broker_image           构建或检查 docker_mqtt:latest

  组合
    all_edge               边缘机：编译 → 运行目录 → 单元 → 启用 → 验证
                           ★不含 north(结论上送)★，要送中心另跑 install_units north
    all_center             中心机：前端 + 三个中心服务
                           ★不含 DI 库/建表/账号/broker 镜像★，不是"从零到能用"
    verify                 stack.sh status

  DI 库连接（不给就交互问；非交互必须给）：
    DI_URL / DI_ADMIN_USER / DI_ADMIN_PASSWORD / DI_DB_NAME / DI_YES=1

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
