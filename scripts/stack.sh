#!/bin/bash
# stack.sh — 全流程总控：起停 / 全貌 / 测试
#
#   ./scripts/stack.sh status     全貌（默认）：8 个组件 + 数据流每一跳是否真的在动
#   ./scripts/stack.sh start      按依赖顺序拉起全部服务（幂等，已在跑的不动）
#   ./scripts/stack.sh stop       逆序停止（不停 DI 库 —— 那是本机公共服务）
#   ./scripts/stack.sh restart
#   ./scripts/stack.sh test       跑全部回归（C++ 纯函数 / Python 诊断 / 前端渲染）
#   ./scripts/stack.sh adopt      ★把裸 nohup 进程收编进 systemd★（一次性）
#   ./scripts/stack.sh logs [svc]
#
# 路径全部可覆盖（与 scripts/install.sh 同一组变量名）：
#   IC_SRC 源码树 / IC_OUT 产物树 / IC_RUN 运行目录 / IC_DB 边缘库 / IC_BUILD
#   IC_DI_URL / IC_DI_USER / IC_DI_PASSWORD  中心 DI 库
#   例：IC_OUT=/opt/dga/out ./scripts/stack.sh status
#
# ★为什么要有这个脚本★
# 全链路 8 个组件跨 3 种运行方式（systemd / docker / 裸进程），
# "看起来在跑"和"数据真的在流"是两回事：模拟源活着但采集器连不上、
# 采集器在写 readings 但诊断卡住、边缘上送成功但中心消费端堵住 ——
# 每一种都表现为"进程都在、界面不报错"。所以 status 不只看 PID，
# ★还要看每一跳的行数在不在涨★。
set -uo pipefail

# ── 路径：与 scripts/install.sh 用同一套环境变量名 ────────────────────────────
#   IC_SRC   源码树   —— 由本脚本位置推导（改名/搬家都不用管）
#   IC_OUT   产物树   —— build/ third_party/ run/ dist/
#   IC_RUN   运行目录 —— 默认 $IC_OUT/run
#   IC_DB    边缘库   —— 默认 $IC_RUN/stack.db
# ★默认值保持本机现状★，换机器时覆盖即可：
#   IC_OUT=/opt/dga/out ./scripts/stack.sh status
# ★两个脚本必须用同一组名字★ —— 一个叫 IC_RUN 另一个叫 RUN_DIR 的话，
# 覆盖了一个没覆盖另一个，表现是"装到了 A、查的是 B"，而两边都不报错。
IC_SRC="${IC_SRC:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
IC_OUT="${IC_OUT:-/projects/91_transformer_algorithm}"
IC_RUN="${IC_RUN:-$IC_OUT/run}"
IC_BUILD="${IC_BUILD:-$IC_OUT/build}"
IC_DB="${IC_DB:-$IC_RUN/stack.db}"
# 脚本内部沿用短名（下面几十处引用不必动）
SRC="$IC_SRC"; RUN="$IC_RUN"; DB="$IC_DB"; BUILD="$IC_BUILD"

# ── 中心库（DI 库）─────────────────────────────────────────────────────
# ★口令一个字节都不进仓库★ 用下面任一种给：
#     export IC_DI_PASSWORD=...          # 临时
#     . /etc/dga/center-web.env          # 只读账号，查看类脚本该用的权限
# 这里**不自动去读凭据文件**，因为 status 是"出问题时第一个跑的东西"，
# 不该因为凭据文件缺失而先把自己挂掉 —— 它得能在中心库连不上时照常报边缘那几跳。
#
# ★缺口令不是静默失败，是每一行都写明"未配置"★
# 曾经这里留了个默认口令。默认口令一旦对不上（换机器、改密码），curl 返回空串，
# 于是 "center.readings   行" 打成一片空白 —— 而"行数确实没涨"和"根本没查成"
# 长得一模一样。那正是本项目最怕的那类漏报：故障被显示成了正常。
#: ★按行解析，不 source★（口令里可能有 $ 与反引号）。只认一个键。
_env_get() { # 文件 键 → 值（没有则空）
    [ -r "$1" ] || return 0
    sed -n "s/^[[:space:]]*$2[[:space:]]*=[[:space:]]*//p" "$1" | tail -1 | sed 's/^"\(.*\)"$/\1/; s/^'"'"'\(.*\)'"'"'$/\1/'
}
_CRED_DIR="${IC_CRED_DIR:-/etc/dga}"
#: 地址：环境变量 > 装机配置文件 di-admin.env 的 DI_URL > 默认。
#: ★必须与 install.sh 用同一个来源★，否则装机连的是 A、status 查的是 B，两边都不报错。
IC_DI_URL="${IC_DI_URL:-$(_env_get "${DI_CONF:-$_CRED_DIR/di-admin.env}" DI_URL)}"
IC_DI_URL="${IC_DI_URL:-http://localhost:8123}"
#: 账号：环境变量 > ★只读账号 center-web.env★。status 只读，不该拿管理员去查；
#: 而且那份文件本来就在，不必再让人 export 一遍。
IC_DI_USER="${IC_DI_USER:-$(_env_get "$_CRED_DIR/center-web.env" DI_USER)}"
IC_DI_USER="${IC_DI_USER:-default}"
IC_DI_PASSWORD="${IC_DI_PASSWORD:-$(_env_get "$_CRED_DIR/center-web.env" DI_PASSWORD)}"
#: DI 库的 systemd 单元名。本机的 fork 叫 skd-server；现场若不同就覆盖它。
IC_DI_UNIT="${IC_DI_UNIT:-skd-server}"
CH="$IC_DI_URL/?user=$IC_DI_USER&password=$IC_DI_PASSWORD"

# 依赖顺序：数据从上往下流，起按此序，停按逆序
SERVICES=(
  center-sink-broker        # ⓪ MQTT broker :15631（docker 容器 ic_mqtt）
                            #    ★必须排在采集器之前★：采集器在 broker 未就绪时启动，
                            #    曾经会永远停在"首连失败"而北向静默中断（已修，见 TODO）。
                            #    真机上 broker 在中心、跨广域网，随时可能不可达 ——
                            #    所以顺序只是减少踩坑概率，不是那个 bug 的修复。
  dga-61850-source          # ① 模拟数据源 :15638
  industrial-collector      # ② 采集（不监听任何 HTTP 端口）
  edge-web                  # ②′ 边缘 HMI :15680（独立进程，可任意时刻起停）
  adv-edge-web              # ②″ 边缘高级版 :15681（只读 stack.db，同样可任意起停）
  edge-diagnose-runner      # ③ 诊断闸门 readings → diagnosis
  edge-result-uploader      #    边缘结论上送
  center-sink-consumer      # ⑤ 中心消费入库 → DI 库
  center-web                # ⑥ 中心看板 :15690
)

C_OK=$'\033[32m'; C_BAD=$'\033[31m'; C_WARN=$'\033[33m'; C_DIM=$'\033[2m'; C_0=$'\033[0m'
ok(){ printf "%s%s%s" "$C_OK" "$1" "$C_0"; }
bad(){ printf "%s%s%s" "$C_BAD" "$1" "$C_0"; }
warn(){ printf "%s%s%s" "$C_WARN" "$1" "$C_0"; }
hdr(){ printf "\n\033[1m%s\033[0m\n" "$1"; }

# 本机没有 sqlite3 CLI，用 python3 只读打开（★mode=ro★：绝不让查看脚本写生产库）
sq(){ python3 -c "
import sqlite3,sys
try:
    c=sqlite3.connect('file:$DB?mode=ro',uri=True,timeout=5)
    r=c.execute(sys.argv[1]).fetchone()
    print('' if r is None or r[0] is None else r[0])
except Exception:
    print('')
" "$1" 2>/dev/null; }
#: ★没配口令时返回空串，不是返回一句话★ —— 下面 hop() 对空串有专门分支
#: （打"读不到"），而返回文字会让它的 $((b-a)) 直接算术报错。
chq(){
  [ -n "$IC_DI_PASSWORD" ] || return 0
  curl -s --max-time 10 "$CH" --data "$1 FORMAT TSV" 2>/dev/null
}
#: 展示型调用走这个：★"没配口令"和"查了但没数"必须分得开★，
#: 两者都打成空白，就是把"看不见"当成了"没有"。
chqd(){
  local v
  [ -n "$IC_DI_PASSWORD" ] || { warn '未配置 IC_DI_PASSWORD'; return 0; }
  v=$(chq "$1")
  [ -n "$v" ] && echo "$v" || bad '查不到'
}

# ── start / stop ─────────────────────────────────────────────────────────────
cmd_start(){
  hdr "按依赖顺序拉起（幂等）"
  for s in "${SERVICES[@]}"; do
    if [ "$(systemctl is-active "$s" 2>/dev/null)" = active ]; then
      printf "  %-24s %s\n" "$s" "$(ok '已在运行')"
    else
      systemctl start "$s" 2>/dev/null
      sleep 1
      [ "$(systemctl is-active "$s")" = active ] \
        && printf "  %-24s %s\n" "$s" "$(ok '已启动')" \
        || printf "  %-24s %s\n" "$s" "$(bad '启动失败') $(systemctl is-active "$s")"
    fi
  done
  echo; echo "  等待数据流转 8 秒…"; sleep 8
  cmd_status
}

cmd_stop(){
  hdr "逆序停止（★不动 DI 库★——本机公共服务，别人也在用）"
  for ((i=${#SERVICES[@]}-1; i>=0; i--)); do
    s=${SERVICES[$i]}
    systemctl stop "$s" 2>/dev/null
    printf "  %-24s %s\n" "$s" "$(systemctl is-active "$s" 2>/dev/null || true)"
  done
}

# ── adopt：把裸进程收编 ───────────────────────────────────────────────────────
cmd_adopt(){
  hdr "收编裸 nohup 进程（模拟源 / 诊断闸门）"
  echo "  这两个组件此前没有 systemd 单元 —— ★机器一重启，数据链就断在第一环和第三环★。"
  echo "  收编 = 杀掉裸进程改由 systemd 拉起，会有数秒数据空档。"
  for pair in "dga_61850_server:dga-61850-source" "snapshot_runner:edge-diagnose-runner"; do
    pat=${pair%%:*}; svc=${pair##*:}
    # ★不要用 pkill -f★：模式会匹配到本脚本自己的命令行，把自己杀掉（栽过两次）
    pids=$(pgrep -f "$pat" | grep -v "^$$\$" || true)
    for p in $pids; do
      # 只杀不属于 systemd 的（cgroup 里没有该 service 名）
      if ! grep -qs "$svc" "/proc/$p/cgroup"; then
        kill "$p" 2>/dev/null && echo "  停掉裸进程 $pat (pid $p)"
      fi
    done
    sleep 1
    systemctl enable --now "$svc" >/dev/null 2>&1
    printf "  %-24s %s / %s\n" "$svc" "$(systemctl is-active $svc)" "$(systemctl is-enabled $svc)"
  done
}

# ── status：全貌 ─────────────────────────────────────────────────────────────
cmd_status(){
  # ★先把解析后的路径打出来★ 覆盖写错了要在这里看见 —— 否则 status 会去查一个
  # 不存在的库，"行数没在涨"看起来和"数据真的停了"一模一样，而后者是要出人命的。
  hdr "⓪ 路径（IC_SRC / IC_OUT / IC_RUN / IC_DB 可覆盖）"
  printf "  %-10s %s\n" 源码 "$IC_SRC"
  printf "  %-10s %s\n" 产物 "$IC_OUT"
  printf "  %-10s %s\n" 运行 "$IC_RUN"
  printf "  %-10s %s %s\n" 边缘库 "$IC_DB" \
    "$([ -f "$IC_DB" ] && ok 存在 || bad '★不存在★')"
  printf "  %-10s %s\n" 中心库 "$IC_DI_URL（用户 $IC_DI_USER）"

  hdr "① 服务（active / 开机自启）"
  for s in "${SERVICES[@]}"; do
    a=$(systemctl is-active "$s" 2>/dev/null); e=$(systemctl is-enabled "$s" 2>/dev/null)
    [ "$a" = active ] && A=$(ok "$a") || A=$(bad "${a:-missing}")
    [ "$e" = enabled ] && E=$(ok "$e") || E=$(warn "${e:-无单元}")
    printf "  %-24s %-20s %s\n" "$s" "$A" "$E"
  done
  #: ★DI 库的 systemd 单元名可覆盖★ 本机是 fork，单元叫 skd-server，
  #: 而同名的 clickhouse-server.service 也还在（enabled 但不是占着 8123 的那个）。
  #: 写死任何一个都会在另一类机器上报假"down"，所以留个 IC_DI_UNIT 给现场覆盖。
  #: ★库可能根本没做成 systemd 服务（手工起的进程）★ 那时 systemctl 一定说 inactive，
  #: 显示成 down 就是假象 —— 库明明在，页面也连得上。所以单元不存在时，
  #: 改按 /ping 判断，并写明"没有单元"。（/ping 只证明库在，不证明账号能登录 ——
  #: 账号那一层看下面 ⑤ 中心节的行数。）
  if systemctl cat "$IC_DI_UNIT" >/dev/null 2>&1; then
    printf "  %-24s %-20s %s\n" "$IC_DI_UNIT" \
       "$([ "$(systemctl is-active "$IC_DI_UNIT")" = active ] && ok active || bad down)" "$(warn 'DI 库·公共服务')"
  else
    printf "  %-24s %-20s %s\n" "DI 库（无 systemd 单元）" \
       "$(curl -s --max-time 3 "$IC_DI_URL/ping" | grep -q Ok && ok '/ping Ok' || bad '/ping 不通')" "$(warn "$IC_DI_URL")"
  fi

  # ★定时任务必须和常驻服务一起看★ 常驻服务倒了，界面立刻空白；
  # 定时任务没装，界面一切正常，只是那条判据从此再没运行过 —— 没有症状的漏报通道。
  for t in dga-rate-baseline.timer dga-db-maintenance.timer; do
    e=$(systemctl is-enabled "$t" 2>/dev/null)
    nx=$(systemctl show -p NextElapseUSecRealtime --value "$t" 2>/dev/null)
    lastres=$(systemctl show -p Result --value "${t%.timer}.service" 2>/dev/null)
    [ "$e" = enabled ] && E=$(ok "$e") || E=$(bad "${e:-未安装}")
    # 上次执行失败要看得见：oneshot 失败不会让 timer 变红
    [ -n "$lastres" ] && [ "$lastres" != success ] && R=$(bad "上次 $lastres") || R=""
    printf "  %-24s %-20s %s %s\n" "$t" "$E" "$(warn "${nx:-下次未定}")" "$R"
  done

  hdr "② 端口"
  for pp in "15638:sim-61850   模拟数据源" "15680:edge-web     边缘 HMI" \
            "15681:adv-edge-web 边缘高级版" \
            "15690:center-web   中心看板" "15631:mqtt         北向 broker" \
            "$(printf %s "${IC_DI_URL##*:}" | tr -dc 0-9):DI 库 中心库"; do
    p=${pp%%:*}; n=${pp##*:}
    if ss -ltn 2>/dev/null | grep -q ":$p "; then printf "  %-6s %s  %s\n" "$p" "$(ok '监听中')" "$n"
    else printf "  %-6s %s  %s\n" "$p" "$(bad '未监听')" "$n"; fi
  done

  hdr "③ ★数据流每一跳是否在动★（间隔 10 秒两次采样）"
  local r1 d1 c1 h1 r2 d2 c2 h2
  r1=$(sq "SELECT count(*) FROM readings"); d1=$(sq "SELECT count(*) FROM diagnosis")
  c1=$(sq "SELECT count(*) FROM cache_ring"); h1=$(chq "SELECT count() FROM center.readings")
  sleep 10
  r2=$(sq "SELECT count(*) FROM readings"); d2=$(sq "SELECT count(*) FROM diagnosis")
  c2=$(sq "SELECT count(*) FROM cache_ring"); h2=$(chq "SELECT count() FROM center.readings")
  hop(){ # 名称 前 后 是否要求增长
    local n=$1 a=$2 b=$3 need=$4 delta
    if [ -z "$a" ] || [ -z "$b" ]; then printf "  %-34s %s\n" "$n" "$(bad '读不到')"; return; fi
    delta=$((b-a))
    if [ "$delta" -gt 0 ]; then printf "  %-34s %10s 行  %s\n" "$n" "$b" "$(ok "+$delta ↑")"
    elif [ "$need" = must ]; then printf "  %-34s %10s 行  %s\n" "$n" "$b" "$(bad '未增长 ← 这一跳断了')"
    else printf "  %-34s %10s 行  %s\n" "$n" "$b" "$(warn '未变（可能正常）')"; fi
  }
  hop "① 模拟源 → 采集 (readings)"        "$r1" "$r2" must
  hop "② 采集 → 北向环 (cache_ring)"      "$c1" "$c2" must
  hop "③ 诊断产出 (diagnosis)"            "$d1" "$d2" ok
  hop "④ 上送 → 中心 (center.readings)"   "$h1" "$h2" must

  hdr "④ 边缘（SQLite）"
  printf "  未关闭复检工单        %s\n" "$(sq "SELECT count(*) FROM review_event re WHERE re.status='OPEN' AND NOT EXISTS(SELECT 1 FROM review_event r2 WHERE r2.item_id=re.item_id AND r2.id>re.id)")"
  printf "  最新 readings 时刻    %s\n" "$(sq "SELECT max(ts) FROM readings")"
  printf "  最新 diagnosis 结论   %s\n" "$(sq "SELECT decision||'  '||run_ts FROM diagnosis ORDER BY id DESC LIMIT 1")"

  hdr "⑤ 中心（DI 库）"
  printf "  center.readings       %s 行\n" "$(chqd 'SELECT count() FROM center.readings')"
  printf "  center.diagnosis      %s 行\n" "$(chqd 'SELECT count() FROM center.diagnosis')"
  printf "  当前状态表（每台一行）%s 行  %s\n" \
     "$(chqd 'SELECT count() FROM (SELECT 1 FROM center.current_state FINAL)')" \
     "$C_DIM★总览只读这张表，绝不扫历史表$C_0"
  printf "  未关闭工单            %s\n" "$(chqd 'SELECT count() FROM center.open_reviews')"

  hdr "⑥ 页面自检"
  for u in "http://127.0.0.1:15680/|边缘 HMI" "http://127.0.0.1:15681/|边缘高级版" \
           "http://127.0.0.1:15681/api/home|高级版首页API" \
           "http://127.0.0.1:15690/|中心看板" \
           "http://127.0.0.1:15690/api/overview?company=DEMO-A|中心总览API"; do
    url=${u%%|*}; name=${u##*|}
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$url")
    [ "$code" = 200 ] && printf "  %-14s %s  %s\n" "$name" "$(ok $code)" "$C_DIM$url$C_0" \
                      || printf "  %-14s %s  %s\n" "$name" "$(bad $code)" "$url"
  done
  echo
}

# ── test ─────────────────────────────────────────────────────────────────────
cmd_test(){
  local pass=0 fail=0 skip=0
  run(){ # 名称 命令…
    local n=$1; shift
    printf "  %-38s " "$n"
    if out=$("$@" 2>&1); then echo "$(ok PASS)"; pass=$((pass+1))
    else echo "$(bad FAIL)"; fail=$((fail+1)); echo "$out" | tail -12 | sed 's/^/      /'; fi
  }

  hdr "A. C++ 纯函数回归（边缘）"
  # ★不要在这里再写死一次路径★ 顶部已按 IC_OUT 解析好；本地再定义一个同名变量
  # 会把覆盖悄悄吃掉 —— 表现是 status 认的是新路径、test 跑的还是旧路径的二进制。
  for t in dlt_frame_test iec104_quality_test dga_throttle_test alert_codes_test \
           config_roundtrip_test cache_hotcfg_test snapshot_ipc_test; do
    if [ -x "$BUILD/$t" ] || [ -x "$BUILD/edge_web/$t" ]; then
      [ -x "$BUILD/$t" ] && run "$t" "$BUILD/$t" || run "$t" "$BUILD/edge_web/$t"
    else
      printf "  %-38s %s\n" "$t" "$(warn '未编译 (make '"$t"')')"; skip=$((skip+1))
    fi
  done

  # ★停机行为也是回归项★ 它起自己的实例、用空闲端口，不碰在跑的那个服务。
  # 守的是"单元长期停在 failed"这条：红灯长期亮着，真崩溃时就没人看了。
  [ -x "$BUILD/edge_web/edge_web_server" ] && \
    run "edge_web shutdown_check" python3 "$SRC/edge_web/test/shutdown_check.py"

  hdr "B. Python 诊断回归（★召回安全★）"
  cd "$SRC" || exit 1
  # ★部署脚本也要有回归★ 它出错的方式全是无声的：漏一个占位符、组清单里少一个
  # 单元（那个服务根本没装而其它全绿）、凭据进模板、两个服务共用一份 env。
  # 渲染落在临时目录，★不碰 /etc/systemd/system 与 /etc/dga★。
  run "install.sh install_check" python3 "$SRC/scripts/test/install_check.py"
  # test_gas_levels_and_rate 需要 alert_fixture_dump（C++ 侧的掩码导出，
  # 两份实现对账用）。它是工具不是测试，所以在这里顺手编，不进上面的测试列表。
  # test_threshold_consistency 需要 alert_limits_dump（★四份阈值对账★：
  # dga.js 编进 edge_web 二进制、不读配置，漂了就是同一个值两个页面两种颜色）。
  for tool in alert_fixture_dump alert_limits_dump; do
    [ -x "$BUILD/$tool" ] || \
      (cd "$BUILD" && cmake --build . --target "$tool" -j4 >/dev/null 2>&1) || true
  done
  # ★"演示环境装完是个空页面"这条也要有回归★ 掩码按类别编码，所以
  # "三台的数字一直在动"与"有 SOE 事件"是两件事 —— 2026-12-09 实测
  # 现网 30 天归档里 T1 掩码恒 0、T3 恒定越一级，alert_events 整表为空，
  # 而链路全绿、页面只说"没有数据"。这条跑真的模拟源 + 真的评估器来钉。
  if [ -x "$BUILD/dga_61850_server" ] && [ -x "$BUILD/alert_fixture_dump" ]; then
    run "datasource demo_scenario" python3 "$SRC/edge_datasource/tests/test_demo_scenario.py"
  else
    printf "  %-38s %s\n" "datasource demo_scenario" \
           "$(warn '缺 dga_61850_server/alert_fixture_dump')"; skip=$((skip+1))
  fi
  for t in tests/test_purge_retention.py tests/test_real_dga_cases.py \
           tests/test_dga_2321.py tests/test_dga_2321_improved.py \
           tests/test_gas_levels_and_rate.py tests/test_threshold_consistency.py \
           tests/test_standards.py; do
    [ -f "edge_diagnose/$t" ] && run "$(basename $t)" python3 "edge_diagnose/$t" \
                              || { printf "  %-38s %s\n" "$(basename $t)" "$(warn 缺失)"; skip=$((skip+1)); }
  done

  hdr "C. API 契约（★字段名对不对，render_check 抓不到这一半★）"
  run "center_web contract_check" python3 "$SRC/center_web/test/contract_check.py"
  # ★SOE 派生逻辑写了两遍（视图 + 页面内联 SQL），这条在临时库上逐行对账★
  # 只改一处的表现是"页面清爽了、人工排查还在刷屏"，两边都不报错。
  run "center_web soe_debounce" python3 "$SRC/center_web/test/soe_debounce_check.py"
  run "center_web types.gen.ts" python3 "$SRC/center_web/gen_types.py" --check
  run "adv_edge_web contract_check" python3 "$SRC/adv_edge_web/test/contract_check.py"
  # ★铭牌缺项的判定逻辑用构造数据钉★ 现网三台都填齐了，render_check 没有素材
  # 去验"红条该出现时会出现"——那正是这条功能唯一的价值。两个测试各管一半。
  run "adv_edge_web nameplate_gap" python3 "$SRC/adv_edge_web/test/nameplate_gap_check.py"
  run "adv_edge_web types.gen.ts" python3 "$SRC/adv_edge_web/gen_types.py" --check

  hdr "D. 前端渲染回归（Playwright 打真实后端）"
  # ★接口全 200 不等于页面能看★：x-cloak + 一个 JS 异常 = 全白页面而 curl 全绿
  export NODE_PATH=$SRC/edge_web/test/node_modules
  if [ -d "$NODE_PATH" ]; then
    # ★不要用 ( cd … && run … ) 子 shell★：run 里的 pass/fail 计数改的是子 shell 的
    # 变量副本，汇总永远少算（第一版就少报了 2 项）。改成同 shell 内 cd 回来。
    # center_web 用 Playwright（自带 chromium），有自己的 node_modules，不吃 NODE_PATH
    cd "$SRC/center_web/test" && run "center_web render_check" node render_check.js
    # adv_edge_web 同样是 Vite/ESM 产物，必须 Playwright；跑在 1080×1920 竖屏视口
    cd "$SRC/adv_edge_web/test" && run "adv_edge_web render_check" node render_check.js
    # edge_web 用 jsdom（非 ESM，见 TODO 里 jsdom/Playwright 的分工）。
    # ★web_render_check 2026-08-13 重写后重新入列★ 它此前被标"已知失效"跳过了
    # 二十天，而它守的是"不能表态时绝不显示绿色"那条显示层召回规则 ——
    # ★永远不要再把它降级成 printf 跳过★：跑不起来就修，修不动就删，
    # 长期挂一行黄字的结果是没有人再看得见它坏了。
    cd "$SRC/edge_web/test"   && run "edge_web boot_order_check" node boot_order_check.js
    cd "$SRC/edge_web/test"   && run "edge_web web_render_check" node web_render_check.js
    cd "$SRC"
  else
    printf "  %-38s %s\n" "前端回归" "$(warn '缺 jsdom：cd edge_web/test && npm install')"; skip=$((skip+1))
  fi

  hdr "汇总"
  echo "  通过 $(ok $pass)   失败 $([ $fail -gt 0 ] && bad $fail || echo $fail)   跳过 $(warn $skip)"
  [ $fail -eq 0 ]
}

case "${1:-status}" in
  start)   cmd_start ;;
  stop)    cmd_stop ;;
  restart) cmd_stop; sleep 2; cmd_start ;;
  status)  cmd_status ;;
  test)    cmd_test ;;
  adopt)   cmd_adopt ;;
  logs)    journalctl -u "${2:-industrial-collector}" -n 60 --no-pager ;;
  *) sed -n '2,18p' "$0"; exit 1 ;;
esac
