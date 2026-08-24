"""test_threshold_consistency.py — ★四份报警阈值的对账★

═══════════════════════════════════════════════════════════════════════════
它防的是哪一类错误
═══════════════════════════════════════════════════════════════════════════
同一套 `alert_limits` 在系统里有**四份消费者**：

  ① edge_collector/include/alert_codes.h  的 AlertLimits 默认值（配置缺该项时兜底）
  ② edge_collector/config/stack.json      模板（换机器部署带走的那份）
  ③ run/stack.json                        ★实际生效★（采集器与 adv_edge_web 都读它）
  ④ edge_web/www/assets/dga.js            边缘 HMI —— ★编进二进制，不读配置★

漂移的表现不是报错，是**同一台设备的同一个值，:15680 画一种颜色、:15681 画另
一种**。谁对谁错说不清，而值班员只会记住"这系统颜色乱跳"，然后不再看颜色。

2026-08-06 一天之内手工撞见两次（`total_hc` 生效 500 / dga.js 600；
`gas_content` 生效 5 / dga.js 8），都是顺手翻到的、不是测出来的 —— 说明这不是
偶发。既有的 `cross_check` 只对账 C++ 掩码与 adv_edge_web 两份，
★dga.js 那份根本不在任何对账范围内★。本文件补的就是这一条。

═══════════════════════════════════════════════════════════════════════════
★怎么读这四份★
═══════════════════════════════════════════════════════════════════════════
① 与生效值由 **C++ 自己吐**（`alert_limits_dump`）。
   ★绝不在 Python 里做"③ 覆盖在 ① 上"的合并★ —— 那是把 C++ 的合并语义重写一
   遍，迟早分叉，而分叉正是本文件要抓的东西。
② ③ 直接读 JSON。
④ 从 dga.js 里正则抠出 `ALARM_RULES` 与 `GAS_LEVELS` 两张表。
   ★两张都要抠★ 关键气体的阈值在 GAS_LEVELS 里，只读 ALARM_RULES 会漏掉
   ch4/c2h6/c2h4/co/co2 五个点，而那五个恰恰是诊断最要紧的。

═══════════════════════════════════════════════════════════════════════════
★两类差异，分开报★
═══════════════════════════════════════════════════════════════════════════
【值矛盾】两边都给了值却不相等 —— 一定是错，没有第二种解释。
【缺级】  一边有第三级、另一边"未标定"。屏幕症状一样，但来历不同：
          ALERT_CODES.md 明写"未标定第三级的量 danger 写 null"，而 dga.js 里
          那些三级是"按一级 2 倍 / 4 倍机械外推的占位值"，也是明写的。
          两个都是有意的决定，只是没对上。★不要把它和值矛盾混成一张清单★，
          否则看的人分不出哪些是笔误、哪些是两个决定撞了车。
"""
import json
import os
import re
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SRC_JSON = os.path.join(_ROOT, "edge_collector", "config", "stack.json")
RUN_JSON = os.environ.get("COLLECTOR_CONFIG",
                          "/projects/91_transformer_algorithm/run/stack.json")
DGA_JS = os.path.join(_ROOT, "edge_web", "www", "assets", "alert_limits.gen.js")
GEN = os.path.join(_ROOT, "scripts", "gen_alert_limits.py")
DUMP = os.environ.get("ALERT_LIMITS_DUMP",
                      "/projects/91_transformer_algorithm/build/alert_limits_dump")

#: C++ 有、edge_web HMI **有意**不显示的点。★这个清单必须精确★ —— 若哪天给 C++ 加了
#: 一个新点而忘了 dga.js，差集会变大、本测试当场失败，而不是被静默跳过。
DGA_JS_ABSENT = {
    "tdcg":        "TDCG 是六种可燃气之和，边缘 HMI 的告警栏没有这一项",
    "co_over_co2": "CO/CO2 是比值判据，不是某个测点的越限，没有柱子可上色",
}

g_pass = g_fail = 0


def chk(cond, msg):
    global g_pass, g_fail
    if cond:
        g_pass += 1
        print(f"  ✓ {msg}")
    else:
        g_fail += 1
        print(f"  ✗ {msg}")


def hdr(t):
    print("\n" + "─" * 74 + f"\n{t}\n" + "─" * 74)


# ── 读 ④ dga.js ─────────────────────────────────────────────────────────────
_ALARM_RE = re.compile(
    r"\{\s*t:\s*'[^']*'\s*,\s*n:\s*'(\w+)'\s*,\s*op:\s*'([<>=]+)'\s*,"
    r"\s*v:\s*\[([^\]]+)\]\s*\}")
_LEVEL_RE = re.compile(
    r"(\w+)\s*:\s*\{\s*op:\s*'([<>=]+)'\s*,\s*v:\s*\[([^\]]+)\]\s*\}")


def _num(tok):
    """dga.js 数组里的一格。★`null` 是"该级未标定"，必须原样带成 None★

    梯子从上往下填、null 留给低档（2026-08-07：danger > alarm > warn），
    所以 `v: [null, 85, 95]` 是常态写法。把 null 读成 0 会让对账
    "两边都是 0" 而恰好通过 —— 而 0 在 GE 方向恒成立，是最坏的那种值。
    """
    tok = tok.strip()
    return None if tok == "null" else float(tok)


def read_dga_js():
    """edge_web 那份阈值 → {point: {"op":…, "v":[…]}}。

    ★2026-08-11 起读的是 alert_limits.gen.js，不再是 dga.js★
    数字已经从 dga.js 搬进生成物（dga.js 里只剩 `...G('h2')` 这种取值），
    所以对账的对象跟着挪。★这不是放松★ —— 另有 ⑥ 组直接跑生成器的
    --check，任何"绕过生成器手改"都会在那里当场红。
    """
    src = open(DGA_JS, encoding="utf-8").read()
    i = src.index("const ALERT_LIMITS_GEN = {")
    blk = src[i:src.index("\n};", i)]
    out = {}
    for name, op, vs in _LEVEL_RE.findall(blk):
        out[name] = {"op": op, "v": [_num(x) for x in vs.split(",")]}
    if not out:
        raise SystemExit("alert_limits.gen.js 里一个点位都没解析出来 —— "
                         "★宁可当场失败，也不要拿空表「对账通过」★")
    return out


# ── 归一化：把两侧都变成 (op, warn, alarm, danger, trip) ─────────────────────
# ★2026-08-07 起是四级★ 加了 trip（第 4 级/停运）。现在两侧全是"未标定"，
# 所以这一格恒等；把它放进对账元组是**为了以后**——第一次有人只在一边填上
# 停运值时，这里当场失败，而不是等到 :15680 与 :15681 画出两种颜色才发现。
def from_cpp(rule):
    """C++/stack.json 侧的一条规则。★null 与缺键都表示"未标定"，不是 0★"""
    def lv(k):
        v = rule.get(k)
        return None if v is None else float(v)
    return (rule.get("op"), rule.get("warn"), rule.get("alarm"),
            lv("danger"), lv("trip"))


def from_js(rule):
    """dga.js 侧。v 的长度就是标定到第几级（2 项 = 只有 warn/alarm）。

    ★不许假设 v 是升序★ oil_level 是 op '<=' 的低限量，v=[10,5,2] 是降序 ——
    这个方向反转在本项目已经出过 bug，比较器绝不能靠"排序后比"。
    """
    v = rule["v"]
    return (rule["op"], v[0], v[1],
            v[2] if len(v) > 2 else None,
            v[3] if len(v) > 3 else None)


def fmt(t):
    op, w, a, d, tr = t
    s = f"{op}{w}/{a}/{'未标定' if d is None else d}"
    return s if tr is None else f"{s}/{tr}"


# ── 主体 ────────────────────────────────────────────────────────────────────
if not os.path.exists(DUMP):
    chk(False, f"★缺 {os.path.basename(DUMP)}★ C++ 侧的阈值导不出来，四份对账没跑成 "
               "(cmake --build . --target alert_limits_dump)")
    print(f"\n通过 {g_pass} / 失败 {g_fail}")
    sys.exit(1)

raw = subprocess.run([DUMP, RUN_JSON], capture_output=True, text=True, check=True).stdout
cpp = json.loads(raw)
DEFAULTS = {k: v for k, v in cpp["defaults"].items() if isinstance(v, dict)}
EFFECTIVE = {k: v for k, v in cpp["effective"].items() if isinstance(v, dict)}
JS = read_dga_js()

SRC_LIMITS = json.load(open(SRC_JSON, encoding="utf-8"))["alert_limits"]
RUN_LIMITS = json.load(open(RUN_JSON, encoding="utf-8"))["alert_limits"]

# ── ① 两份 stack.json ───────────────────────────────────────────────────────
hdr("① 模板 stack.json ⟷ 生效 stack.json：alert_limits 必须逐键相同")

# 改配置时只改了一份，是这套双路径根最容易犯的错：模板看着对、生效的是旧的，
# 或者反过来 —— 下次部署把模板拷过去，现场标定过的值就没了。
diff = sorted(set(SRC_LIMITS) | set(RUN_LIMITS))
bad = [k for k in diff if SRC_LIMITS.get(k) != RUN_LIMITS.get(k)]
for k in bad:
    print(f"      {k}: 模板 {json.dumps(SRC_LIMITS.get(k), ensure_ascii=False)}"
          f"  生效 {json.dumps(RUN_LIMITS.get(k), ensure_ascii=False)}")
chk(not bad,
    f"两份 stack.json 的 alert_limits 一致（不一致 {len(bad)} 项）"
    + ("" if not bad else " —— ★只改一份的后果是下次部署把另一份盖回去★"))

# rate_limits 同理（它同样是两份文件里各存一份）
chk(json.load(open(SRC_JSON, encoding="utf-8")).get("rate_limits")
    == json.load(open(RUN_JSON, encoding="utf-8")).get("rate_limits"),
    "两份 stack.json 的 rate_limits 一致")

# ★devices[].alert_limits（按台覆盖）同样是两份里各存一份★
# 生成器只写**模板**那一份，run 的那份靠 setup_run.sh 拷过去 —— 中间隔着一步
# 人工动作。今天两边都是空覆盖所以看不出来，等某台真按 220kV 收紧之后，
# 模板改了而 run 没拷，那台在现场就一直按旧档判，且①原来那两条全绿。
# （今天这条正是我们刚在 trip:null / op_state 上栽过的形状，只是换到 devices[]。）
_src_ov = {d.get("id"): (d.get("alert_limits") or {})
           for d in (json.load(open(SRC_JSON, encoding="utf-8")).get("devices") or [])}
_run_ov = {d.get("id"): (d.get("alert_limits") or {})
           for d in (json.load(open(RUN_JSON, encoding="utf-8")).get("devices") or [])}
_ov_bad = [k for k in sorted(set(_src_ov) | set(_run_ov))
           if _src_ov.get(k) != _run_ov.get(k)]
for k in _ov_bad:
    print(f"      {k}: 模板 {json.dumps(_src_ov.get(k), ensure_ascii=False)}"
          f"  生效 {json.dumps(_run_ov.get(k), ensure_ascii=False)}")
chk(not _ov_bad,
    f"两份 stack.json 的 devices[].alert_limits 一致（不一致 {len(_ov_bad)} 台）"
    + ("" if not _ov_bad else " —— ★模板改了没拷到 run，那台就一直按旧档判★"))

# ── ② dga.js 的点位覆盖面 ───────────────────────────────────────────────────
hdr("② edge_web HMI 显示了哪些点：差集必须与声明的完全一致")

# ★2026-08-11 起分两层看★
#   生成物 alert_limits.gen.js 里**每个点位都有**（它就是 C++ 那份的翻版）；
#   真正会不会漏，取决于 dga.js **引用**了哪几个 —— 没被 G('x') 引到的点位，
#   屏幕上根本没有这一项，与"有阈值但判不出来"是同一个后果。
#   所以这一组从"生成物缺哪些"改成"界面引用了哪些"，★守的东西没变，反而更近一层★。
_dga_src = open(os.path.join(_ROOT, "edge_web", "www", "assets", "dga.js"),
                encoding="utf-8").read()
SHOWN = set(re.findall(r"G\('(\w+)'\)", _dga_src))

absent = set(EFFECTIVE) - SHOWN
extra = SHOWN - set(EFFECTIVE)
for k in sorted(absent):
    print(f"      C++ 有 / HMI 不显示：{k}"
          + (f"  ← {DGA_JS_ABSENT[k]}" if k in DGA_JS_ABSENT else "  ★没有声明理由★"))
chk(absent == set(DGA_JS_ABSENT),
    f"HMI 未显示的点 {sorted(absent)} 与声明的 {sorted(DGA_JS_ABSENT)} 一致 —— "
    "★给 C++ 加了新点却忘了 dga.js，会在这里当场失败，而不是被静默跳过★")
chk(not extra, f"dga.js 没引用 C++ 不认识的点（多出来的：{sorted(extra)}）—— "
               "★引用不存在的点位 G() 会抛异常、整页白屏★")

# ── ③ ★值矛盾★：两边都给了值却不相等 ────────────────────────────────────────
hdr("③ ★值矛盾★ 生效阈值 ⟷ dga.js：两边都有值却不等 —— 一定是错")

conflicts, missing_level = [], []
for k in sorted(set(EFFECTIVE) & set(JS)):
    c, j = from_cpp(EFFECTIVE[k]), from_js(JS[k])
    if c[:3] != j[:3]:                       # op / warn / alarm
        conflicts.append((k, c, j, "op 或 warn/alarm"))
    elif c[3] is not None and j[3] is not None and c[3] != j[3]:
        conflicts.append((k, c, j, "第三级(danger)"))
    elif c[4] is not None and j[4] is not None and c[4] != j[4]:
        conflicts.append((k, c, j, "第四级(trip)"))
    elif (c[3] is None) != (j[3] is None):
        missing_level.append((k, c, j, "第三级(danger)"))
    elif (c[4] is None) != (j[4] is None):
        missing_level.append((k, c, j, "第四级(trip)"))

for k, c, j, why in conflicts:
    print(f"      {k:14s} 生效 {fmt(c):24s} dga.js {fmt(j):24s} ← {why}")
chk(not conflicts,
    f"生效阈值与 dga.js 无值矛盾（{len(conflicts)} 项矛盾）"
    + ("" if not conflicts else
       " —— ★同一个值，:15680 与 :15681 会画成不同颜色★"))

# ── ④ ★缺级★：一边有第三/第四级、一边未标定 ────────────────────────────────
hdr("④ ★缺级★ 一边有第三/第四级、另一边「未标定」")

# 与③分开报的理由见文件头：这两类的来历不同。
# ALERT_CODES.md 明写"未标定第三级的量 danger 写 null"；dga.js 那些三级则是
# "按一级 2/4 倍机械外推的占位值"，也明写着。两个决定各自有理，只是没对上。
# ★方向是显示口径之争，不是召回之争★：第三级与第二级都在 alarm 掩码里，
# alarm ⊆ warn 不受影响，bit24 只承载关键气体 —— 所以两个方向都不影响漏报，
# 争的是"占位的第三级到处都有"还是"哪儿都没有"。
for k, c, j, which in missing_level:
    idx = 3 if "danger" in which else 4
    side = "只有 dga.js 有" if c[idx] is None else "只有生效配置有"
    print(f"      {k:14s} 生效 {fmt(c):24s} dga.js {fmt(j):24s} ← {which} {side}")
chk(not missing_level,
    f"第三/第四级的有无在两边一致（{len(missing_level)} 项不一致）")

# ── ⑤ 编译期默认 ⟷ dga.js ───────────────────────────────────────────────────
hdr("⑤ alert_codes.h 的编译期默认 ⟷ dga.js")

# alert_codes.h 的文件头自称"阈值默认=前端那套"。若默认与 dga.js 漂了，
# 一台**没有** alert_limits 段的配置（新装的盒子、或被"保存配置"抹掉之后）
# 跑起来，采集器与 HMI 会立刻不一致 —— 而那正是最没人盯着的时刻。
def_bad = []
for k in sorted(set(DEFAULTS) & set(JS)):
    c, j = from_cpp(DEFAULTS[k]), from_js(JS[k])
    if c != j:
        def_bad.append((k, c, j))
for k, c, j in def_bad:
    print(f"      {k:14s} 默认 {fmt(c):24s} dga.js {fmt(j):24s}")
chk(not def_bad,
    f"编译期默认与 dga.js 一致（{len(def_bad)} 项不一致）—— "
    "★配置里没有 alert_limits 时，采集器与 HMI 必须仍然同口径★")

# ── ⑥ ★生成物是不是最新的★ ────────────────────────────────────────────────
hdr("⑥ ★三份生成物必须是 custom_limit_policy.json 的当前产物★")

# 2026-08-11 起阈值只有一个编辑入口：standards/custom_limit_policy.json 的
# own_limits。alert_limits.gen.h / alert_limits.gen.js / config/stack.json 的
# alert_limits 块都是 scripts/gen_alert_limits.py 的产物，cmake 构建时自动跑。
# ★①~⑤ 组守的是"四份彼此一致"，这一组守的是"没人绕过生成器"★ ——
# 手改生成物能让①~⑤全绿（改一致了就行），却会让下一次构建把改动悄悄覆盖掉。
import subprocess                                       # noqa: E402
r = subprocess.run([sys.executable, GEN, "--check"], capture_output=True, text=True)
chk(r.returncode == 0,
    "三份生成物与 custom_limit_policy.json 一致"
    + ("" if r.returncode == 0 else "：\n      " + (r.stdout + r.stderr).strip().replace("\n", "\n      ")))

# ── ⑦ ★按台分档：三份实现必须对同一台给出同一把梯子★ ────────────────────────
hdr("⑦ 按台生效阈值：采集器 ⟷ 高级版界面 ⟷ 生成器")

# ①~⑥ 对的都是**全局**那一份。按台分档接上之后，全局一致 ≠ 每台一致：
# 一台按 220kV 收紧过的机器，只要三方里有一方没读 devices[].alert_limits，
# 它就会按全网值判 —— ★方向是放宽★，而全局对账全绿，没有任何症状。
# 三份互相独立的实现：
#   ⓐ 采集器  loadConfig 末尾算出 e.alerts，随快照吐出来（真正用来置报警位的那份）
#   ⓑ 高级版  adv_edge_web/common/scope.py::alert_limits(device)（柱子上色用的那份）
#   ⓒ 生成器  scripts/gen_alert_limits.py::per_device（按铭牌电压展开，写进配置的那份）
# ★基础版 dga.js 不单列★：它现在直接用 ⓐ 那份快照数据（见 dga.js::liveRule），
# 同源就没有对账的意义；它的退化路径由 render_check 的"阈值来源"提示守。
SNAP = os.environ.get("IC_SNAPSHOT", "/run/industrial_collector/snapshot.json")

if not os.path.exists(SNAP):
    chk(False, f"★缺快照 {SNAP}★ —— 采集器没在跑，按台阈值三方对账没跑成。"
               "（本套件的 C/D 两节本来就要求全栈在跑）")
else:
    sys.path.insert(0, _ROOT)
    from adv_edge_web.common import scope as _scope          # noqa: E402
    import importlib.util as _ilu                            # noqa: E402
    _spec = _ilu.spec_from_file_location(
        "_gen", os.path.join(_ROOT, "scripts", "gen_alert_limits.py"))
    _gen = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_gen)

    # ★两边必须读同一份配置★ ⑦ 的设备清单取自 RUN_JSON（认 COLLECTOR_CONFIG），
    # 而 scope.alert_limits 读 scope.CONFIG_PATH（认 ADV_EDGE_CONFIG）。只覆盖其中
    # 一个的话，这条断言会拿 A 配置的快照去比 B 配置的阈值 —— 与 IC_RUN/IC_BUILD
    # 那条"两个脚本必须用同一组名字"是同一个陷阱。直接钉死，不靠约定。
    _scope.CONFIG_PATH = RUN_JSON

    _snap = json.load(open(SNAP, encoding="utf-8"))
    _snap_lim = _snap.get("alert_limits") or {}
    chk(bool(_snap_lim),
        f"快照里带了按台阈值（{len(_snap_lim)} 台）—— ★没有的话基础版 HMI 会"
        "退回编译期的全网梯子，对高电压等级的机器方向是放宽★")

    _runcfg = json.load(open(RUN_JSON, encoding="utf-8"))
    _prefix = (_runcfg.get("mqtt") or {}).get("topic_prefix", "")
    _pol = json.load(open(os.path.join(_ROOT, "standards",
                                       "custom_limit_policy.json"), encoding="utf-8"))
    _eff = _gen.effective(_pol)
    _want_ov = _gen.per_device(_pol, _runcfg.get("devices") or [], _eff)

    def _lad(rule):
        """规则 → 可比较的四元组。★None 与 NaN 都算「未标定」★"""
        def n(x):
            return None if x is None or (isinstance(x, float) and x != x) else float(x)
        return (rule.get("op"), n(rule.get("warn")), n(rule.get("alarm")),
                n(rule.get("danger")), n(rule.get("trip")))

    for _d in _runcfg.get("devices") or []:
        _id = _d.get("id", "")
        _a = _snap_lim.get(_id) or {}
        _b = _scope.alert_limits(f"{_prefix}/{_id}" if _prefix else _id)
        _mismatch = []
        for _p in sorted(set(_a) & set(_b)):
            if not isinstance(_a[_p], dict) or not isinstance(_b[_p], dict):
                continue
            if _lad(_a[_p]) != _lad(_b[_p]):
                _mismatch.append(f"{_p}: 采集器 {fmt(_lad(_a[_p]))} / 界面 {fmt(_lad(_b[_p]))}")
        chk(not _mismatch,
            f"[{_id}] 采集器与高级版界面的按台阈值逐点相同（不一致 {len(_mismatch)} 项）"
            + ("" if not _mismatch else "：\n      " + "\n      ".join(_mismatch))
            + ("" if _mismatch else " —— 不一致的表现是"
                                   "「采集器判了告警、柱子是绿的」"))
        # ⓒ 生成器：配置里那份覆盖必须就是按本台铭牌电压展开的结果
        chk((_d.get("alert_limits") or {}) == (_want_ov.get(_id) or {}),
            f"[{_id}] 配置里的按台覆盖 = 按本台铭牌电压展开的结果 —— "
            "★改了 voltage_kv 却没重跑生成器，这台就会一直按旧档判★")

print("\n" + "=" * 74)
print(f"通过 {g_pass} / 失败 {g_fail}")
print("=" * 74)
sys.exit(0 if g_fail == 0 else 1)
