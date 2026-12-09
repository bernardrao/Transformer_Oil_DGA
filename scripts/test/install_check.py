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

#: 口令/密钥长什么样。★连占位符都不许有★ —— 模板里出现 `DI_PASSWORD=`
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

    # ═══════════════════════════════════════════════════════════════════
    hdr("⑧ 演示环境那组函数（★全程不连库★，只验不依赖库的那一半）")
    # ★这一组是纯静态检查★：db_schema / db_users 真要连库，而回归不该依赖
    # 现场有没有一个能登录的库 —— 2026-12-09 本机的库口令就失效了，
    # 要是把"连得上"写成断言，这条测试会在一台好机器上无缘无故地红。
    for fn in ("preflight", "db_check", "db_schema", "db_users",
               "migrate_credentials", "broker_image",
               "all_demo", "demo_stop", "demo_purge"):
        rc, out = sh(f'declare -F {fn} >/dev/null && echo yes')
        chk(rc == 0 and "yes" in out, f"{fn} 存在且可被 source 后调用")

    rc, out = sh("echo $DI_URL::$DI_ADMIN_USER::$DI_DB_NAME::$DI_YES")
    chk("http" in out and "center" in out, "DI_* 默认值能解析出来")

    # ★建表脚本必须能被逐条拆开★ 库的 HTTP 接口不收多语句，拆错了就是
    # "建了一半"：表在、视图没有，而页面只在查到视图时才报错。
    import re as _re
    for f in ("schema.sql", "schema_current.sql", "schema_waveform.sql"):
        p = os.path.join(_ROOT, "center_sink", "di", f)
        if not os.path.exists(p):
            print(f"  · 提示：没有 {f}，跳过（不是通过）")
            continue
        s = open(p, encoding="utf-8").read()
        body = "\n".join(l for l in s.split("\n") if not l.lstrip().startswith("--"))
        stmts = [x.strip() for x in body.split(";") if x.strip()]
        chk(len(stmts) > 0, f"{f} 能拆出 {len(stmts)} 条语句")
        # 每条都该以某个 DDL/SET 关键字开头；不是的话就说明被切断在语句中间
        bad = [x[:40] for x in stmts
               if not _re.match(r"(?i)^(SET|CREATE|ALTER|DROP|INSERT|OPTIMIZE|RENAME)\b", x)]
        chk(not bad, f"{f} 没有被切断在语句中间" + (f"（可疑：{bad[:2]}）" if bad else ""))

    # ★库名改写必须改干净★ 演练库要能完全替掉写死的 center. 前缀，
    # 漏一处就是"演练脚本往生产库里建表"。
    p = os.path.join(_ROOT, "center_sink", "di", "schema.sql")
    if os.path.exists(p):
        s = open(p, encoding="utf-8").read()
        body = "\n".join(l for l in s.split("\n") if not l.lstrip().startswith("--"))
        t = _re.sub(r"\bcenter\.", "scratch_db.", body)
        t = _re.sub(r"(DATABASE IF NOT EXISTS )center\b", r"\1scratch_db", t)
        chk(not _re.search(r"\bcenter\b", t), "schema.sql 的库名能被整体改写到演练库")

    # ★demo_stop 必须停定时器★ 这是 stack.sh stop 漏掉的那两个：
    # 只停服务的话，它们到点照样起来读写库，而界面上看一切都"停了"。
    src = open(INSTALL_SH, encoding="utf-8").read()
    body = src[src.index("demo_stop()"):]
    chk("dga-rate-baseline.timer" in body and "dga-db-maintenance.timer" in body,
        "demo_stop 里点名停了两个定时器")
    # ★demo_purge 必须有确认★ 它要整库 DROP，不能一跑就删
    pur = src[src.index("demo_purge()"):]
    chk("DI_YES" in pur and "read -r" in pur, "demo_purge 有二次确认（或显式 DI_YES=1）")
    chk("DROP DATABASE IF EXISTS" in pur, "demo_purge 的 DROP 带 IF EXISTS")
    # ★删库前先把要删的东西列出来★ 否则"确认"只核对了一个库名 ——
    # 库名打对了而那个库里躺着三年归档，确认环节一样会通过。
    chk("sk_info.tables" in pur and "total_rows" in pur,
        "demo_purge 在确认之前会列出库里有哪些表、多少行")

    # ═══════════════════════════════════════════════════════════════════
    hdr("⑨ 模拟源的演示场景（★默认必须是会产生报警事件的那套★）")
    # 掩码按类别编码，所以"数字在动"不等于"有 SOE 事件"。steady 那套实测
    # 三台的掩码几乎恒定 → 中心 SOE 页是空的，而且不报错。
    rc, out = sh("echo $IC_DGA_SCENARIO::$IC_DGA_TOUR_STEP_SEC")
    chk("tour" in out, f"IC_DGA_SCENARIO 默认 tour（实际 {out.strip()}）"
                       " —— 默认成 steady 的话演示环境装完是个空页面")
    step = 0
    try:
        step = float(out.split("::")[1].strip())
    except (IndexError, ValueError):
        pass
    # 采集器 poll_interval=5s、SOE_HOLD_SAMPLES=5 → 复位要连续 25 秒不置位
    chk(step > 25, f"台阶 {step:g}s > 25s（poll 5s × HOLD 5）"
                   " —— 短于这个数，CLEAR 事件会被去抖静默吃掉")
    tpl = os.path.join(TPL_DIR, "dga-61850-source.service.in")
    if os.path.exists(tpl):
        t = open(tpl, encoding="utf-8").read()
        # ★场景要写进单元★ 只在 all_demo 里 export 的话，单独跑一次
        # install_units 就把场景静默换回默认，页面空了也不报错。
        chk("DGA_SCENARIO=@SCENARIO@" in t,
            "单元模板里把场景渲进 Environment=（不是只靠 all_demo 临时 export）")
    else:
        print("  · 提示：没有 dga-61850-source.service.in，⑨ 跳过（不是通过）")
    # 拼错的场景名必须当场炸：模拟源对不认识的名字返回 2，而单元是
    # Restart=always —— 不拦的话就是无穷重启，而 is-enabled 看着正常。
    rc, out = sh('install_units edge', env={
        "IC_DGA_SCENARIO": "tourx",
        "IC_UNIT_DIR": tempfile.mkdtemp(prefix="install_check_scn_")})
    chk(rc != 0 and "tourx" in out,
        f"IC_DGA_SCENARIO 拼错时 install_units 当场失败（rc={rc}）")

    # ═══════════════════════════════════════════════════════════════════
    hdr("⑩ DI 库连接配置文件（★口令原样、环境变量优先、不认识的键不吞★）")
    cf = os.path.join(tempfile.mkdtemp(prefix="install_check_conf_"), "di.env")
    with open(cf, "w", encoding="utf-8") as f:
        f.write("# c\nDI_URL=http://h:1\nDI_ADMIN_USER = adm\n"
                "DI_ADMIN_PASSWORD=\"p$a`id`w'd\"\nBOGUS=1\n")
    os.chmod(cf, 0o600)
    # ★用标记框住取值★ sh() 把 stderr 的警告也并进了 out，直接取最后一行会混进警告
    rc, out = sh('printf "<<%s|%s|%s>>" "$DI_URL" "$DI_ADMIN_USER" "$DI_ADMIN_PASSWORD"',
                 env={"DI_CONF": cf, "DI_URL": "", "DI_ADMIN_USER": "",
                      "DI_ADMIN_PASSWORD": ""})
    m = re.search(r"<<(.*?)>>", out, re.S)
    last = m.group(1) if m else ""
    chk(last == "http://h:1|adm|p$a`id`w'd",
        f"文件值被读到，口令含 $ 与反引号原样保留（得到 {last!r}）")
    chk("BOGUS" in out, "不认识的键会出声警告，而不是静默吞掉")
    rc, out = sh('printf "<<%s>>" "$DI_URL"', env={"DI_CONF": cf, "DI_URL": "http://env:2"})
    chk("<<http://env:2>>" in out, "环境变量优先于配置文件")
    rc, out = sh('printf "<<%s>>" "$DI_URL"', env={"DI_CONF": cf + ".none", "DI_URL": ""})
    chk("<<http://localhost:8123>>" in out,
        "没有配置文件时回落到内置默认，不报错")
    # 配置文件是管理员凭据：任何 .service 模板都不许 EnvironmentFile 它
    bad = [f for f in templates
           if "di-admin" in open(os.path.join(TPL_DIR, f), encoding="utf-8").read()]
    chk(not bad, f"没有 systemd 模板读取管理员配置（违规：{bad}）")

    # ═══════════════════════════════════════════════════════════════════
    hdr("⑪ ★建表语句必须是 Skd 4.x 写法★（依据 SKD_USAGE_GUIDE；本组纯静态，不连库）")
    # 2026-12-09 在 Skd 4.20.03 上把旧写法的 .sql 跑了一遍：18 条里 15 条失败，
    # 起点都是 `ORDER BY` 语法错误。这一组防的是"有人照着上游文档/老脚本把旧写法抄回来"。
    # ★只扫非注释行★：注释里解释"以前叫什么"是合理的。
    di_dir = os.path.join(_ROOT, "center_sink", "di")
    BAD = [
        (r"^ORDER BY \(",                     "建表排序键必须写 SORT BY（ORDER BY 在 CREATE TABLE 里是语法错误）"),
        (r"\bReplacingMergeTree\b|\b\w*MergeTree\b", "引擎必须用 SkStore 一族（DedupSkStore 等）"),
        (r"\bNullable\(",                    "可空写 Null(T)"),
        (r"\bDateTime64\(",                  "亚秒时间写 datetimep(p, 'UTC')"),
        (r"(?<![A-Za-z_(])String\b",          "字符串类型写 VARCHAR（LowCardinality(VARCHAR)）"),
        (r"\bsystem\.[a-z_]+",               "系统库叫 sk_info，没有 system"),
    ]
    for f in sorted(x for x in os.listdir(di_dir) if x.endswith(".sql")):
        code = [(i + 1, l) for i, l in enumerate(
                    open(os.path.join(di_dir, f), encoding="utf-8").read().split("\n"))
                if not l.lstrip().startswith("--")]
        # 行尾注释也剥掉（`col Type, -- 说明 String` 不算）
        code = [(i, re.sub(r"--.*$", "", l)) for i, l in code]
        hits = []
        for pat, why in BAD:
            for i, l in code:
                if re.search(pat, l):
                    hits.append(f"{f}:{i} {why}")
        chk(not hits, f"{f} 没有上游写法" + ("" if not hits else "：" + "；".join(hits[:3])))
    # 部署脚本里查库元数据也得走 sk_info
    code = "\n".join(l for l in open(INSTALL_SH, encoding="utf-8").read().split("\n")
                     if not l.lstrip().startswith("#"))
    chk("system.tables" not in code and "system.users" not in code,
        "install.sh 的元数据查询走 sk_info，不碰 system（4.x 上没有这个库）")
    # ★灌库的认证头★ 实测 X-ClickHouse-User/Key 被 Skd 4.20 直接忽略 —— 不报错，
    # 静默退回 default 用户。用 Basic，并在启动时核对 currentUser()。
    hc = open(os.path.join(_ROOT, "center_sink", "ingest", "history_consumer.py"),
              encoding="utf-8").read()
    hc_code = "\n".join(l for l in hc.split("\n") if not l.lstrip().startswith("#"))
    hc_code = re.sub(r'"""(.*?)"""', "", hc_code, flags=re.S)
    chk('"X-ClickHouse' not in hc_code,
        "history_consumer 不再用 X-ClickHouse-* 认证头（被 Skd 4.20 忽略 = 静默变 default）")
    chk("Authorization" in hc_code and "ch_check_identity" in hc_code,
        "history_consumer 用 Basic 认证，且启动时核对 currentUser()")

    # ═══════════════════════════════════════════════════════════════════
    hdr("⑫ DI 库地址必须贯穿：配置文件 → 建表 → 服务单元 → status（★不许写死★）")
    # 配置文件里改了 DI_URL，建表能成功，而两个中心服务若仍写死 localhost:8123，
    # 表现就是它们反复重启（activating）、总览 503 —— 且 db_schema 全绿。
    for f in ("center-web.service.in", "center-sink-consumer.service.in"):
        t = open(os.path.join(TPL_DIR, f), encoding="utf-8").read()
        code = "\n".join(l for l in t.splitlines() if not l.lstrip().startswith("#"))
        chk("8123" not in code and "DI_URL=@DI_URL@" in code and "DI_DB=@DI_DB@" in code,
            f"{f} 的库地址/库名来自占位符，不写死")
    tmp2 = tempfile.mkdtemp(prefix="install_check_url_")
    rc, out = sh("install_units center", env={
        "DI_CONF": "/nonexistent", "DI_URL": "http://10.9.8.7:9123", "DI_DB_NAME": "center2",
        "IC_UNIT_DIR": os.path.join(tmp2, "u"), "IC_CRED_DIR": os.path.join(tmp2, "c")})
    try:
        u = open(os.path.join(tmp2, "u", "center-web.service"), encoding="utf-8").read()
    except OSError:
        u = ""
    chk(rc == 0 and "DI_URL=http://10.9.8.7:9123" in u and "DI_DB=center2" in u,
        "自定义 DI_URL/DI_DB_NAME 真的渲进了 center-web 单元")
    rc, out = sh("install_units center", env={
        "DI_CONF": "/nonexistent", "DI_URL": "http://u:pw@h:1",
        "IC_UNIT_DIR": os.path.join(tmp2, "u3"), "IC_CRED_DIR": os.path.join(tmp2, "c")})
    chk(rc != 0, "DI_URL 里带 user:pass@ 时拒绝渲染（单元文件是 644，不许有口令）")
    st = open(os.path.join(_ROOT, "scripts", "stack.sh"), encoding="utf-8").read()
    bt = open(os.path.join(TPL_DIR, "center-sink-broker.service.in"), encoding="utf-8").read()
    chk(not re.search(r"^Requires=.*docker", bt, re.M),
        "broker 单元不 Requires 具体的 docker 单元名（snap 与 apt 的名字不同，"
        "依赖不存在的单元会直接起不来且很安静）")
    chk('"8123:DI' not in st,
        "stack.sh 的端口表不写死 8123（库可能在别的端口，如 15628）")
    chk("systemctl cat \"$IC_DI_UNIT\"" in st,
        "stack.sh 对没有 systemd 单元的库按 /ping 判断，不报假 down")
    # ★paho 的判据是"有没有 2.x 接口"，不是"在不在"★ 发行版自带 1.x，没有
    # CallbackAPIVersion；若 deps_python 又把它装回来，两个北向服务会以 3 秒一次
    # 崩溃重启（2026-12-09 实测 672 次），而 find_spec 式的"在不在"判断照样放行。
    ins = open(INSTALL_SH, encoding="utf-8").read()
    dp = ins[ins.index("deps_python()"):ins.index("build_collector()")]
    dp_code = "\n".join(l for l in dp.splitlines() if not l.lstrip().startswith("#"))
    chk("python3-paho-mqtt" not in dp_code,
        "deps_python 不用 apt 装 python3-paho-mqtt（发行版是 1.x，没有 CallbackAPIVersion）")
    chk("CallbackAPIVersion" in dp_code and "paho-mqtt>=2" in dp_code,
        "deps_python 按「有没有 2.x 接口」判断并装 paho-mqtt>=2")
    for f in ("center_sink/ingest/history_consumer.py", "edge_diagnose/pipeline/result_uploader.py"):
        t = open(os.path.join(_ROOT, f), encoding="utf-8").read()
        chk('hasattr(mqtt, "CallbackAPIVersion")' in t,
            f"{os.path.basename(f)} 在 paho 版本过低时给可读退出信息，不是 AttributeError 回溯")
    chk("center-web.env" in st and "di-admin.env" in st,
        "stack.sh 的库地址/账号取自配置文件与只读账号 center-web.env，不再要求手工 export")

    print("\n" + "=" * 74)
    print(f"通过 {_pass} / 失败 {_fail}")
    print("=" * 74)
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
