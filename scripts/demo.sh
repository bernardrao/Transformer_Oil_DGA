#!/bin/bash
# demo.sh — 演示一键起停（不含 DI 库）。起、停之后都会自动打印状态。
#
#   ./scripts/demo.sh up       起：docker → 定时器 → 8 个服务（顺序由 stack.sh 管）→ 状态
#   ./scripts/demo.sh down     停：8 个服务 + 2 个定时器 + broker 容器 → 必要时停 docker → 资源核对
#   ./scripts/demo.sh status   只看状态（= stack.sh status）
#
# 需要 root（systemctl）。不改开机自启（enabled 状态不动）。
# ★绝不碰 DI 库★ —— 不是 systemd 单元，是人手动起的；要停自己停。
# ★不用 pkill -f★（会匹配到自己的命令行把自己杀掉）。
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STACK="$HERE/stack.sh"
TIMERS=(dga-rate-baseline.timer dga-db-maintenance.timer)
PORTS='15631|15638|15680|15681|15690'
[ "$(id -u)" = 0 ] || SUDO=sudo
SUDO="${SUDO:-}"

hdr(){ printf '\n\033[1m══ %s ══\033[0m\n' "$*"; }

cmd_up(){
  hdr "起 ⓪ docker（broker 容器要用）"
  if ! $SUDO systemctl is-active --quiet docker 2>/dev/null; then
    $SUDO systemctl start docker 2>&1 | sed 's/^/  /'
  fi
  # 部分机器 docker 是 snap 版，单元名不同；起不来由后面 broker 的失败如实暴露
  printf '  docker  %s\n' "$(systemctl is-active docker 2>/dev/null)"

  hdr "起 ① 定时器"
  $SUDO systemctl start "${TIMERS[@]}" 2>&1 | sed 's/^/  /'

  # stack.sh start 末尾自带 status（含数据流每一跳）
  $SUDO bash "$STACK" start
  echo
  echo "  提示：数据流每一跳要等一两分钟才有行数增长，status 的 10 秒窗口对慢的跳会误报。"
}

cmd_down(){
  $SUDO bash "$STACK" stop

  hdr "停 定时器"
  $SUDO systemctl stop "${TIMERS[@]}" 2>&1 | sed 's/^/  /'
  for t in "${TIMERS[@]}"; do printf '  %-26s %s\n' "$t" "$(systemctl is-active "$t" 2>/dev/null)"; done

  hdr "停 docker（仅当没有别的容器在跑）"
  if command -v docker >/dev/null 2>&1 && $SUDO systemctl is-active --quiet docker 2>/dev/null; then
    others=$($SUDO docker ps -q 2>/dev/null | wc -l)
    if [ "$others" -gt 0 ]; then
      echo "  ★有 $others 个别的容器在跑，不停 docker★："
      $SUDO docker ps --format '    {{.Names}}  {{.Image}}'
    else
      $SUDO systemctl stop docker.socket docker 2>&1 | sed 's/^/  /'
      printf '  docker  %s\n' "$(systemctl is-active docker 2>/dev/null)"
    fi
  else
    echo "  docker 未在运行（或未安装），跳过"
  fi

  hdr "资源核对"
  left=$(systemctl list-units --state=running --no-legend 2>/dev/null \
         | grep -E 'center-sink|edge-web|adv-edge|edge-diagnose|edge-result|dga-|industrial-collector' || true)
  if [ -z "$left" ]; then echo "  演示相关单元：全部已停止"
  else echo "  ★仍在运行的演示单元：★"; echo "$left" | sed 's/^/    /'; fi

  lis=$(ss -ltnp 2>/dev/null | grep -E ":($PORTS)\b" || true)
  if [ -z "$lis" ]; then echo "  演示端口 $PORTS：全部已释放"
  else echo "  ★仍被占用的端口（可能是别的程序，先看再决定）：★"; echo "$lis" | sed 's/^/    /'; fi

  echo; echo "  内存："; free -h | sed 's/^/    /'
  echo; echo "  占内存前 6 的进程（DI 库若在跑会在这里，脚本不动它）："
  ps -eo pid,pcpu,pmem,rss,comm --sort=-rss | head -7 | sed 's/^/    /'
  echo
  echo "  DI 库未处理：$(ss -ltn 2>/dev/null | grep -q ':15628\b' && echo '仍在监听 15628（需自行停）' || echo '15628 未监听')"

  hdr "状态总览（stack.sh status；停后应全是 inactive / 未监听）"
  bash "$STACK" status
}

case "${1:-status}" in
  up)     cmd_up ;;
  down)   cmd_down ;;
  status) bash "$STACK" status ;;
  *) sed -n 2,9p "$0"; exit 2 ;;
esac
