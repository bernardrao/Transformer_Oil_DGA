#!/usr/bin/env python3
"""shutdown_check.py — edge_web_server 的停机行为回归

═══════════════════════════════════════════════════════════════════════════
★这个测试守的是「failed 状态不许成为常态」★
═══════════════════════════════════════════════════════════════════════════
2026-08-14 之前：`systemctl stop edge-web` 每次都要等满 `TimeoutStopSec=10`，
然后 SIGKILL，单元停在 `failed (Result: timeout)`。

真因不是 SSE，是**信号处理函数里调了 `thread_.join()`**：
信号默认投递到主线程，而主线程此刻正阻塞在 `web.join()`（同一个 join）里，
于是处理函数在 pthread_join 中途又 join 同一个线程 —— 死锁。
日志里明明有"收到信号 15"，进程却再也不退。★收到信号 ≠ 停得下来★。

**为什么必须有测试**：这个 bug 的表现是"单元长期停在 failed"，而人对一个
长期报错的东西会脱敏——"它一直是 failed 啊"。等真的崩溃时，failed 这个信号
已经不携带信息了。这与 SOE 抖动、与 stack.sh 里那行"已知失效"是同一类问题：
★一个长期亮着的红灯等于没有红灯★。

═══════════════════════════════════════════════════════════════════════════
★怎么测：起自己的实例，绝不碰在跑的那个★
═══════════════════════════════════════════════════════════════════════════
用一个空闲端口起一份 edge_web_server，测完自己收掉。
★不 systemctl stop 线上那个★：测试把生产服务停掉几秒是不可接受的副作用。
★也绝不用 pkill -f★：那条命令会匹配到发起它的 shell 自己（本项目栽过两次）。

两个场景都要跑：
  · 无 SSE 连接 —— 死锁与 SSE 无关，这条钉住 join 那个真因；
  · 有 SSE 连接 —— chunked provider 只要一直返回 true，工作线程就不退；
    这条钉住"停机意向要能打断 3 秒等待"（切片成 200ms）。
再加一条：★监听失败必须非零退出★，否则 Restart=on-failure 不自愈，
服务"正常地"死着而端口占用往往只是临时的。
"""
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUILD = os.environ.get("IC_BUILD", "/projects/91_transformer_algorithm/build")
RUN = os.environ.get("IC_RUN", "/projects/91_transformer_algorithm/run")
BIN = os.path.join(BUILD, "edge_web", "edge_web_server")

#: 停机预算。真实测得 无SSE 0.06s / 有SSE 0.16s（等待切片 200ms）。
#: 取 2s 是留给慢机器的余量，而不是"差不多就行"——它必须**远小于**
#: 单元里的 TimeoutStopSec=10，否则这条断言绿着而现场照样超时。
BUDGET_S = 2.0

_pass = _fail = 0


def chk(cond, msg):
    global _pass, _fail
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if cond:
        _pass += 1
    else:
        _fail += 1


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def spawn(port):
    p = subprocess.Popen([BIN, "--config", "stack.json", "--port", str(port)],
                         cwd=RUN, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):                       # 等它真的开始服务，别用 sleep 猜
        if p.poll() is not None:
            return p, False
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1).read()
            return p, True
        except Exception:
            time.sleep(0.1)
    return p, False


def term_and_wait(p, budget=30.0):
    """SIGTERM → 等它自己退。返回 (耗时, 退出码 or None)。"""
    t0 = time.time()
    p.send_signal(signal.SIGTERM)
    while time.time() - t0 < budget:
        if p.poll() is not None:
            return time.time() - t0, p.returncode
        time.sleep(0.02)
    p.kill()
    p.wait()
    return time.time() - t0, None              # None = 自己没退，被强杀


def case(name, with_sse):
    port = free_port()
    p, up = spawn(port)
    if not up:
        chk(False, f"{name}：实例没能在 :{port} 起来（构建过 edge_web_server 吗）")
        if p.poll() is None:
            p.kill()
        return
    sse = None
    if with_sse:
        # ★真的挂一条 SSE★ 不挂的话 chunked provider 那条路径根本不执行
        sse = subprocess.Popen(["curl", "-sN", f"http://127.0.0.1:{port}/api/stream"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.5)
        chk(sse.poll() is None, f"{name}：SSE 连接建立成功（没建上这条用例就没意义）")

    dt, rc = term_and_wait(p)
    if sse and sse.poll() is None:
        sse.kill()
        sse.wait()
    chk(rc is not None,
        f"{name}：SIGTERM 之后进程自己退出了（实测 {dt:.2f}s）"
        + ("" if rc is not None else " —— ★没退，被强杀★ 这正是 systemd 走到 SIGKILL 的那条路"))
    if rc is not None:
        chk(dt < BUDGET_S,
            f"{name}：{dt:.2f}s 退出，在 {BUDGET_S}s 预算内"
            f"（单元 TimeoutStopSec=10，超了就是 failed）")
        chk(rc == 0, f"{name}：正常停机的退出码是 0（实得 {rc}）"
                     " —— 非零会被 Restart=on-failure 当崩溃拉起来，stop 就停不掉了")


def main():
    print("=" * 70)
    print("edge_web_server 停机行为回归")
    print("=" * 70)
    if not os.path.exists(BIN):
        print(f"✗ 找不到 {BIN} —— 先构建 edge_web_server")
        return 2

    print("\n① SIGTERM：无 SSE 连接（钉住 signal handler 里的 join 死锁）")
    case("无SSE", False)

    print("\n② SIGTERM：有 SSE 连接（钉住 chunked provider 的等待切片）")
    case("有SSE", True)

    print("\n③ 监听失败必须非零退出（★否则 Restart=on-failure 不自愈★）")
    port = free_port()
    first, up = spawn(port)
    if not up:
        chk(False, "③：第一个实例没起来，无法制造端口冲突")
        if first.poll() is None:
            first.kill()
    else:
        second = subprocess.Popen([BIN, "--config", "stack.json", "--port", str(port)],
                                  cwd=RUN, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            rc2 = second.wait(timeout=15)
            chk(rc2 != 0,
                f"③：端口被占的那个实例以非零码退出（实得 {rc2}）"
                " —— 返回 0 的话 systemd 认为「干净退出」，服务就那么死着")
        except subprocess.TimeoutExpired:
            second.kill(); second.wait()
            chk(False, "③：端口被占时进程既不退出也不报错，★空转着假装在服务★")
        term_and_wait(first)

    print("\n" + "=" * 70)
    print(f"通过 {_pass} / 失败 {_fail}")
    print("=" * 70)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
