#!/usr/bin/env python3
"""install_check.py — scripts/install.sh 的部署回归

═══════════════════════════════════════════════════════════════════════════
★为什么部署脚本也要有测试★
═══════════════════════════════════════════════════════════════════════════
它出错的方式**全都是无声的**：
  · 模板里漏一个 `@BUILD@` → 服务起不来，一句看不懂的报错；
  · 组清单里漏一个单元     → 那个服务**根本没装**，而其它服务全绿，
    现场"看起来装好了"，缺的那个要等到有人去查数据流才发现；
  · 凭据写进模板           → 口令进了仓库，撤不回来；
  · 两个服务共用一个 env   → systemd 只保留最后一组同名变量，
    两个服务拿到张冠李戴的账号（实测过：consumer 灌库 403、
    center_web "Authentication failed"）。
这些都不会让 `install.sh` 退非零码，所以只能靠断言。

═══════════════════════════════════════════════════════════════════════════
★怎么测：跑真的渲染代码，落到临时目录★
═══════════════════════════════════════════════════════════════════════════
`IC_UNIT_DIR` / `IC_CRED_DIR` 指到临时目录，然后**真的调用 install.sh 的
`install_units`**。★不在本文件里另写一份替换逻辑★ —— 那样 install.sh 改了
而测试照旧通过，正是它要防的那类失效（本项目刚在 render_check 上栽过一次）。
★绝不碰 /etc/systemd/system 与 /etc/dga★，也不 daemon-reload。
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INSTALL_SH = os.path.join(_ROOT, "scripts", "install.sh")
TPL_DIR = os.path.join(_ROOT, "scripts", "systemd")

#: 口令/密钥长什么样。★连占位符都不许有★ —— 模板里出现 `CLICKHOUSE_PASSWORD=`
#: 哪怕值是空的，也会诱导人"就在这儿填一下"，然后被 git 记下来。
SECRET_PAT = re.compile(
    r"(PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|PRIVATE_KEY)\s*=", re.I)

_pass = _fail = 0


def chk(cond, msg):
    global _pass, _fail
    print(("  ✓ " if cond else "  ✗ ") + msg)
    if cond:
        _pass += 1
    else:
        _fail += 1


def hdr(t):
    print("\n" + "─" * 74 + f"\n{t}\n" + "─" * 74)


def sh(snippet, env=None):
    """source install.sh 之后执行一段 bash，返回 (rc, stdout+stderr)。"""
    e = dict(os.environ)
    e.update(env or {})
    p = subprocess.run(["bash", "-c", f'set -e; source "{INSTALL_SH}"; {snippet}'],
                       capture_output=True, text=True, env=e)
    return p.returncode, p.stdout + p.stderr


def main():
    print("=" * 74)
    print("install.sh 部署回归")
    print("=" * 74)

    templates = sorted(f for f in os.listdir(TPL_DIR) if f.endswith(".in"))

    hdr("① 模板里★零凭据★（连占位符都不许有）")
    for f in templates:
        txt = open(os.path.join(TPL_DIR, f), encoding="utf-8").read()
        hits = [ln.strip() for ln in txt.splitlines()
                if SECRET_PAT.search(ln) and not ln.lstrip().startswith("#")]
        chk(not hits, f"{f} 不含任何口令/密钥行"
                      + ("" if not hits else f"：{hits}"))

    hdr("② 每个模板都属于某个组（★不属于任何组 = 永远装不上，且没人会发现★）")
    rc, out = sh('_units_of all')
    chk(rc == 0, f"_units_of all 可执行（rc={rc}）")
    in_groups = set(x.strip() for x in out.split() if x.strip().endswith((".service", ".timer")))
    on_disk = set(f[:-3] for f in templates)
    orphan = sorted(on_disk - in_groups)
    chk(not orphan,
        f"systemd/ 下的每个模板都在某个组里（孤儿：{orphan}）"
        " —— 孤儿模板的表现是那个服务根本没装，而其它服务全绿")
    missing_tpl = sorted(in_groups - on_disk)
    chk(not missing_tpl,
        f"组里点名的每个单元都有模板（缺模板：{missing_tpl}）"
        " —— install_units 对缺模板只 _warn 跳过，★静默少装一个服务★")

    hdr("③ 真跑一遍渲染（临时目录，★不碰 /etc★）")
    tmp = tempfile.mkdtemp(prefix="install_check_")
    unit_dir = os.path.join(tmp, "units")
    cred_dir = os.path.join(tmp, "cred")
    try:
        rc, out = sh('install_units all', env={
            "IC_UNIT_DIR": unit_dir, "IC_CRED_DIR": cred_dir})
        chk(rc == 0, f"install_units all 成功（rc={rc}）"
                     + ("" if rc == 0 else "\n" + out[-800:]))
        rendered = sorted(f for f in os.listdir(unit_dir)) if os.path.isdir(unit_dir) else []
        chk(len(rendered) == len(templates),
            f"渲染出 {len(rendered)} 个单元，与 {len(templates)} 个模板对得上")

        hdr("④ 渲染后★不许留占位符★（漏一个 = 服务起不来 + 看不懂的报错）")
        left = []
        for f in rendered:
            txt = open(os.path.join(unit_dir, f), encoding="utf-8").read()
            for m in set(re.findall(r"@[A-Z_]+@", txt)):
                left.append(f"{f}:{m}")
        chk(not left, f"没有残留占位符（残留：{left}）")

        hdr("⑤ 单元里引用的路径必须真的存在（★装完就能起，不是装完才发现★）")
        # 只查 ExecStart 的第一个词（可执行文件本身）与 WorkingDirectory。
        # 参数里的路径可能是运行期才生成的，不查。
        #
        # ★"还没构建"不算失败★ install_units 与 build_* 是各自独立、可单独跑的步骤，
        # 先渲染单元再编译是合法顺序（换机器时常这么干）。产物树整个不存在时，
        # 这一组**打印说明并跳过**；但只要产物树在，缺哪个二进制就是真失败 ——
        # "编过了，可这一个没编出来"正是装完起不来的那种情况。
        build_root = os.environ.get("IC_BUILD", "/projects/91_transformer_algorithm/build")
        if not os.path.isdir(build_root):
            print(f"  · 提示：产物树 {build_root} 不存在（尚未构建），"
                  "⑤ 本轮不覆盖 —— 构建后重跑即可")
            rendered_for_paths = []
        else:
            rendered_for_paths = rendered
        for f in rendered_for_paths:
            txt = open(os.path.join(unit_dir, f), encoding="utf-8").read()
            for key, is_dir in (("ExecStart", False), ("WorkingDirectory", True)):
                for ln in re.findall(rf"^{key}=(.*)$", txt, re.M):
                    tok = ln.strip().lstrip("-").split()[0] if ln.strip() else ""
                    if not tok.startswith("/"):
                        continue          # /bin/sh -c、docker 之类由 PATH 解析
                    if tok.startswith("/usr/") or tok.startswith("/bin/"):
                        continue          # 系统命令
                    okp = os.path.isdir(tok) if is_dir else os.path.exists(tok)
                    chk(okp, f"{f} 的 {key} 指向 {tok}"
                             + ("" if okp else " —— ★不存在★（构建过吗？路径根写对了吗？）"))

        hdr("⑥ ★一个服务一个 env 文件，绝不合并★")
        # systemd 的 EnvironmentFile 后加载的同名变量会覆盖先加载的。
        # 两个服务共用一份 = 两组凭据打架；一个服务加载两份 = 后一份静默生效。
        env_of = {}
        for f in rendered:
            txt = open(os.path.join(unit_dir, f), encoding="utf-8").read()
            files = [x.strip().lstrip("-") for x in re.findall(r"^EnvironmentFile=(.*)$", txt, re.M)]
            if files:
                env_of[f] = files
        for svc, files in sorted(env_of.items()):
            chk(len(files) == 1,
                f"{svc} 只加载 1 个 EnvironmentFile（实得 {files}）"
                " —— 加载多个时后一个的同名变量会静默覆盖前一个")
        shared = {}
        for svc, files in env_of.items():
            for x in files:
                shared.setdefault(x, []).append(svc)
        for x, svcs in sorted(shared.items()):
            chk(len(svcs) == 1,
                f"{x} 只被 1 个服务使用（实得 {svcs}）"
                " —— ★共用一份凭据文件★实测让 consumer 灌库 403、center_web 认证失败")
        if not env_of:
            print("  · 提示：本轮没有任何单元声明 EnvironmentFile，⑥ 无素材")

        hdr("⑦ 凭据文件权限（★600，且不在仓库里★）")
        if os.path.isdir(cred_dir):
            for f in sorted(os.listdir(cred_dir)):
                mode = oct(os.stat(os.path.join(cred_dir, f)).st_mode & 0o777)
                chk(mode == "0o600", f"{f} 权限 {mode}（应为 0o600）")
        else:
            print("  · 提示：本轮没有生成凭据文件（边缘组不需要），⑦ 无素材")
        chk(not os.path.commonpath([os.path.realpath(cred_dir), _ROOT]).startswith(_ROOT)
            or os.path.realpath(cred_dir).startswith(tempfile.gettempdir()),
            "凭据目录不在源码树里")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 74)
    print(f"通过 {_pass} / 失败 {_fail}")
    print("=" * 74)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
