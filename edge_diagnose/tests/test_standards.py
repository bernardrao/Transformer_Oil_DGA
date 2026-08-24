"""test_standards.py — 国标原文 + 取值策略 → 每台阈值，这条链的回归。

═══════════════════════════════════════════════════════════════════════════
它守的是什么
═══════════════════════════════════════════════════════════════════════════
`standards/resolver.py` 把「标准条文 + 铭牌」变成「这台该用哪几个数」。这一步
算错，错的方向多半是**放宽**（选到更松的电压档、把兜底值当成标准值、把既有
更严的阈值覆盖掉），而放宽是无声的。

★本文件不复制任何阈值★ 一律从 `standards/source/*.json` 与
`standards/custom_limit_policy.json` 读。测试里再抄一份国标数字，就是又一份口径 ——
那正是把原文单独成文件的理由。

★"有出处"与"我们兜的底"必须分得开★ 解析结果里 `approximate=True` 表示掺了
非权威成分（外推 / 未知电压 / split 系数）。好几条断言钉的就是这个标志本身，
因为界面要靠它把两类值分开显示。
"""
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from standards import resolver as S                    # noqa: E402

STACK_JSON = os.path.join(_ROOT, "edge_collector", "config", "stack.json")
B = S.load()
LIMITS = json.load(open(STACK_JSON, encoding="utf-8"))["alert_limits"]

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


def R(kv, state=None):
    return S.resolve(B, kv, state, LIMITS)


# ── ① 原文与策略是两份文件 ──────────────────────────────────────────────────
hdr("① 国标原文与本项目策略必须是两份文件")

chk(sorted(B.standards) == ["dga-handbook-v2", "dlt596-1996", "dlt722-2014"],
    f"装载了 {sorted(B.standards)}")
# ★source/ 下有两类来源，必须靠 kind 分得开★
#   standard_text 标准原文，我对着 PDF 逐格抄的，可以被当成权威
#   handbook      参考手册，自称依据某些标准但手册本身不是标准
# 分不开的后果：手册里那些没见过原文的数会被当成国标条文引用。
for name, std in B.standards.items():
    kind = std.get("kind")
    chk(kind in ("standard_text", "handbook"), f"{name} 标了 kind={kind!r}")
    if kind == "standard_text":
        chk(std.get("verified_on") and std.get("verified_by"),
            f"{name}（原文）标注了核对时间与方式：{std.get('verified_on')}")
    else:
        chk(std.get("verified") is False and std.get("verified_note"),
            f"★{name}（手册）自称 verified=false 并说明为什么★：{std.get('verified_note','')[:34]}…")
        chk(std.get("claims_basis") and std.get("raw"),
            f"{name} 记了它自称依据哪些标准，以及原件在哪：{std.get('raw')}")
    txt = json.dumps(std, ensure_ascii=False)
    chk("split_factor" not in txt and "never_relax" not in txt,
        f"★{name} 里没有任何本项目的策略字段★ 它只该有来源方给的数")
pol = json.dumps(B.policy, ensure_ascii=False)
chk("verified_on" not in pol,
    "★custom_limit_policy.json 里没有「已核对原文」这类标记★ 它本来就不是原文")
chk(B.policy["warn_rule"]["authoritative"] is False
    and B.policy["band_extrapolation"]["authoritative"] is False,
    "★两条非权威规则都自称 authoritative=false★（split 系数、档位外推）")


# ── ② 选档：边界落在正确一侧 ────────────────────────────────────────────────
hdr("② 按电压选档")

for kv, want in ((10, 5), (110, 5), (220, 5), (220.1, 1), (330, 1), (500, 1)):
    r = R(kv)["c2h2"]
    chk(r["alarm"] == want, f"乙炔 {kv}kV → alarm={r['alarm']:g}（期望 {want:g}）")
chk(R(220)["c2h2"]["alarm"] != R(220.1)["c2h2"]["alarm"],
    "★220 与 220.1 分属两档★ 原文档界是「220kV 及以下」，含边界")

for kv, want in ((110, 35), (220, 25), (500, 15)):
    r = R(kv)["micro_water"]
    chk(r["alarm"] == want, f"微水 {kv}kV → alarm={r['alarm']:g} mg/L（期望 {want:g}）")

# ★铭牌没填电压 → 取最严档，且必须标成非权威★
r = R(None)["c2h2"]
chk(r["alarm"] == 1 and r["approximate"] and any("不猜" in n for n in r["notes"]),
    f"★没填电压 → 取最严档 alarm={r['alarm']:g} 且 approximate=True★（不猜，宁可多报）")


# ── ③ warn 的三种来法必须分得清 ─────────────────────────────────────────────
hdr("③ 国标多半只给一个数，warn 这一级怎么来的必须写清楚")

# ⓪ 标准自己给了注意级 —— DL/T 722-2014 9.3.3 b)
r = R(500)["c2h2"]
chk(r["warn"] == 0.1 and not r["approximate"],
    f"★500kV 乙炔 warn={r['warn']:g} 有出处★ 9.3.3 b)「对 330kV 及以上…首次检测到 "
    "C2H2(≥0.1μL/L) 时应引起注意」—— approximate=False")
chk(any("⓪" in n and "有出处" in n for n in r["notes"]),
    f"notes 说明了它走的是 ⓪：{[n for n in r['notes'] if 'ⓠ' in n or '⓪' in n][0][:52]}…")

# ① 借别的电压档 —— 然后被「永不放宽」再压一手
r = R(110)["c2h2"]
chk(r["alarm"] == 5 and not r["approximate"],
    f"110kV 乙炔 alarm={r['alarm']:g}（≤220kV 档，★标准数字★）")
# 规则①本身借到的是 ≥330kV 档的 1；但既有配置的 warn=0.3 更严，never_relax 留下 0.3。
# ★所以最终这个数**不再是标准数字**★ —— 两条 notes 缺一条都说明链路断了：
#   缺①  = 没去借更严的档；缺永不放宽 = 我们自己压的值被标准值覆盖掉（静默放宽）
chk(any("①" in n for n in r["notes"]) and any("永不放宽" in n for n in r["notes"]),
    f"110kV 乙炔 warn={r['warn']:g}：①借 ≥330kV 档得 1，再被★永不放宽★压回既有的 0.3"
    " —— ★最终值是本项目自己压的，不是标准数字，界面上不能说成有出处★")
r = R(110)["micro_water"]
chk(r["alarm"] == 35 and r["warn"] == 15 and not r["approximate"],
    f"110kV 微水 alarm={r['alarm']:g} warn={r['warn']:g}（借 330~500kV 档）")

# ② 兜底系数 —— 非权威，必须留痕
FACTOR = B.policy["warn_rule"]["split_factor"]
r = R(500)["micro_water"]
chk(r["warn"] == r["alarm"] * FACTOR and r["approximate"],
    f"500kV 微水已是最严档 → warn={r['warn']:g} = alarm×{FACTOR:g}，approximate=True")
chk(any("非标准条文" in n for n in r["notes"]),
    "★用到兜底系数时 notes 必须留一行「非标准条文」★ 界面照原样显示，"
    "否则 7.5 会被当成 DL/T 596 里的数")
chk(r["warn"] < r["alarm"], "★兜底分出来的 warn 必须比 alarm 更严★")

# 系数缺失/越界 → 报错，不内置
import copy                                            # noqa: E402
bad = S.Bundle(B.standards, copy.deepcopy(B.policy)); bad.policy["warn_rule"].pop("split_factor")
try:
    S.resolve(bad, 500, "in_service", LIMITS); chk(False, "缺 split_factor 应当报错")
except S.StandardsError as e:
    chk("不内置" in str(e), f"★缺系数 → 报错，不悄悄用 0.5★：{str(e)[:36]}…")
bad2 = S.Bundle(B.standards, copy.deepcopy(B.policy)); bad2.policy["warn_rule"]["split_factor"] = 1.5
try:
    S.resolve(bad2, 500, "in_service", LIMITS); chk(False, "系数 1.5 应当报错")
except S.StandardsError as e:
    chk("更严" in str(e), "★系数必须在 (0,1)★ 大于 1 会让「注意」比「告警」还晚报")


# ── ④ 档位外推 ──────────────────────────────────────────────────────────────
hdr("④ 标准没覆盖到的电压等级：外推，并且标出来")

r = R(35)["micro_water"]
chk(r["alarm"] == 35 and r["approximate"] and any("外推" in n for n in r["notes"]),
    f"35kV 低于 DL/T 596 最低档(66kV) → 外推用最低档 {r['alarm']:g}，"
    "★approximate=True★（这不是原文）")
r = R(750)["micro_water"]
chk(r["alarm"] == 15 and r["approximate"],
    f"750kV 高于最高档(500kV) → 外推用最高档 {r['alarm']:g}")
# ★方向可辩：低压用最宽档、超高压用最严档，符合"水分限值随电压收紧"的单调趋势★
chk(R(35)["micro_water"]["alarm"] > R(750)["micro_water"]["alarm"],
    "外推后仍保持「电压越高越严」的单调性")


# ── ⑤ 永不放宽 / 不改方向 / 不碰 danger ─────────────────────────────────────
hdr("⑤ 三条不许越界的规矩")

fake = dict(LIMITS)
fake["micro_water"] = {"warn": 3.0, "alarm": 35.0, "op": ">="}
r = S.resolve(B, 500, "in_service", fake)["micro_water"]
chk(r["warn"] == 3.0 and any("永不放宽" in n for n in r["notes"]),
    f"既有 warn=3 比解析出的 7.5 更严 → 保留 3（实得 {r['warn']:g}）"
    "　★否则「对齐标准」会变成一次静默放宽★")

chk(R(110)["micro_water"]["op"] == LIMITS["micro_water"]["op"],
    f"★op 原样不动★ 解析结果的方向 {R(110)['micro_water']['op']!r} = 既有配置的方向"
    "（标准写的是 >，我们用 >= 严一丝；为一个测度为零的边界点去翻方向不划算，"
    "而方向翻错这个项目吃过亏）")
chk("danger" not in R(110)["c2h2"],
    "★解析结果不含 danger★ 标准没给第三级，那是本项目的工程判断，不该被覆盖")

# 既有配置里没有该点位的 op → 报错，不猜
try:
    S.resolve(B, 110, "in_service", {"c2h2": {"warn": 1}})
    chk(False, "缺 op 应当报错")
except S.StandardsError as e:
    chk("不猜方向" in str(e), "★既有配置里没有 op → 报错★ 猜方向就是一条无声漏报通道")


# ── ⑥ 只接管真有分档的点位 ──────────────────────────────────────────────────
hdr("⑥ 哪些点位由国标解析接管")

pts = S.resolved_points(B)
chk(pts == ["c2h2", "micro_water"], f"接管的点位 = {pts}")
chk("h2" not in R(110) and "total_hc" not in R(110),
    "★氢气/总烃不参与★ 表3 里两个电压等级同值，没有「档」可选；"
    "而我们的氢气 warn=100（IEEE 90 分位）比国标 150 更严")
# CO/CO2 在表3 里原文明确不给数值 —— 误列进来必须当场报错，不能静默算出个数
bad3 = S.Bundle(B.standards, copy.deepcopy(B.policy))
bad3.policy["resolved_points"]["points"] = ["co"]
bad3.policy["sources"]["co"] = {"in_service": {
    "alarm": "dlt722-2014:tables.table3_in_service.points.co"}}
try:
    S.resolve(bad3, 110, "in_service", LIMITS); chk(False, "CO 无数值，应当报错")
except S.StandardsError as e:
    chk("没有数值" in str(e),
        "★表3 的 CO/CO2 原文写「见 10.2.3.1」不给数值，误列进来当场报错★ "
        f"（我们 alert_limits 里 CO 的 350/570/1400 来自 IEEE，不是国标）：{str(e)[:30]}…")


# ── ⑦ 投运前 / 运行中 ───────────────────────────────────────────────────────
hdr("⑦ 两种设备状态：投运前严得多，默认值必须看得见")

for p in ("c2h2", "micro_water"):
    c = R(110, "commissioning")[p]["alarm"]
    i = R(110, "in_service")[p]["alarm"]
    chk(c < i, f"{p} 投运前 {c:g} 严于运行中 {i:g}")
chk(R(110, "commissioning")["c2h2"]["alarm"] == 0.1,
    "投运前乙炔 = 0.1（DL/T 722 表2 写「<0.1」，★不是 0★——0 是我核对原文前记错的）")
chk(R(500, "commissioning")["total_hc"] if False else
    R(500, "commissioning")["c2h2"]["alarm"] == 0.1,
    "表2 的乙炔两个电压等级同为 <0.1，无分档")

chk(S.default_state(B) == "in_service",
    "★没填状态默认「运行中」★ 默认成投运前会让每台没填的机器长期挂告警")
d = R(110, None)["c2h2"]
chk(d["state_defaulted"] and any("未填 op_state" in n for n in d["notes"]),
    "★「没填状态」与「填了运行中」不能长得一样★ 带 state_defaulted 并在 notes 里明说")
try:
    S.resolve(B, 110, "运行", LIMITS); chk(False, "未知状态应当报错")
except S.StandardsError:
    chk(True, "★未知状态直接报错★ 不静默退回默认表")


# ── ⑧ 引用走不通必须炸，不能返回空 ──────────────────────────────────────────
hdr("⑧ 来源引用走不通 → 启动失败，绝不静默给个空阈值")

for ref, why in (("不存在的标准:tables.x", "文件名不存在"),
                 ("dlt722-2014:tables.没有这张表.points.c2h2", "路径走不到"),
                 ("缺冒号的引用", "格式不对")):
    try:
        B.deref(ref); chk(False, f"{why} 应当报错")
    except S.StandardsError:
        chk(True, f"★{why} → 报错★（返回空会让这个点位静默地没有阈值 = 不判）")


# ── ⑨ 落到现有配置上：T1 只有一个数会变 ─────────────────────────────────────
hdr("⑨ 对 T1（110kV，运行中）的实际影响")

res = R(110.0, "in_service")
c = res["c2h2"]
# ★2026-08-11：warn 由 1 收到 0.3，这条断言的含义变了★
# 国标(resolver)给的是 (1, 5)：1 = DL/T 722 对 330kV+ 的注意值，
# 5 = 对 ≤220kV 的注意值。手册把国标那个 5 当成**停运值**（顶格），
# 下面自己细分出 0.5/1.0/2 —— 所以对应关系是 alarm↔**trip**。
# 而 warn 这一格现在是我们自己压的 0.3，比国标和手册都严。
chk(c["warn"] == LIMITS["c2h2"]["warn"] == 0.3,
    f"乙炔 warn={c['warn']:g}：★比国标(1)与手册(0.5)都严，是本项目按实测压的★ "
    "—— resolver 经 never_relax 后与生效配置一致，两边不会各说各话")
chk(c["alarm"] == LIMITS["c2h2"]["trip"] == 5.0,
    f"国标 ≤220kV 的注意值 {c['alarm']:g} ⟷ 生效梯子的 **trip**（停运值）—— "
    "★手册把国标那一个数当顶格、下面细分三级，方向是收紧★")
m = res["micro_water"]
# ★2026-08-07：梯子改成"从上往下填"之后，这条断言的比较对象整体挪了一格★
# 现有配置的微水由 {warn:25, alarm:35, danger:null} 改成 {null, 25, 35}：
# DL/T 596 的注意值 35 现在坐在 `danger` 上，我们原来那个更严的 25 坐在 `alarm`。
chk(m["alarm"] == 35.0 and LIMITS["micro_water"]["danger"] == 35.0,
    f"微水的国标注意值 {m['alarm']:g} mg/L ⟷ 现有梯子的 danger —— "
    "★同一个数，只是换了一格★")
chk(m["warn"] == 15.0 and LIMITS["micro_water"]["alarm"] == 25.0,
    f"解析器给的更严一级是 {m['warn']:g} mg/L，比现有 alarm 的 25 还严 —— "
    "★方向仍是收紧；但它该落到 alarm 还是 warn，属于 resolver 接线时的决定★")
chk(not c["approximate"] and not m["approximate"],
    "★T1 的两个点位都不含非权威成分★ 四个数全部来自标准原文")

# ── ⑩ ★resolver 仍只有两个数，且仍然没有调用方★ ──────────────────────────────
hdr("⑩ resolver（国标·按台分档）与 handbook（手册·全网一档）是两条路")

# 2026-08-07 用户定「所有阈值优先按手册 v2」之后，**生效的那条路是 handbook.py**：
# 手册自己就给四级，四个格子一一对应，不存在"两个数往四格里塞"的问题。
# resolver.py 走的是另一条路 —— 国标原文 + 按每台铭牌的 voltage_kv 选档，
# 产物要落到 devices[].alert_overrides。它至今**没有任何调用方**，因为今天
# 没有任何显示层读得到 per-device 阈值（见 limit_policy.handbook_adoption）。
# 这一组钉住"两条路没有被悄悄合并"，以及 resolver 接线前仍待决的那件事。
chk("warn" in res["c2h2"] and "alarm" in res["c2h2"] and "danger" not in res["c2h2"],
    "resolver 仍只输出 (warn, alarm) 两个键 —— ★按台分档接线前必须先定它们落到梯子的哪两格★")
chk(LIMITS["c2h2"].get("trip") == 5.0,
    "★而生效的乙炔梯子已经是手册的四级 1/2/3/5★ 由 handbook.py 展开，不经 resolver")


# ── ⑪ ★手册 v2 → 生效阈值：现场那份 stack.json 必须能被重新推导出来★ ──────────
hdr("⑪ ★手册 v2 展开链路（handbook.py）—— 生效值必须可复现★")

from standards import handbook as HB                   # noqa: E402

# ★这一组是「所有阈值优先按手册 v2」这条决定的唯一机器校验★
# stack.json 里那几个数是人写进去的；没有这一组，手册改版 / 有人手改一个数 /
# 合并规则被改动，三者都不会有任何提示。逐级重新推导一遍再比对，
# 对不上就当场失败 —— 与 test_threshold_consistency 的四份对账互补：
# 那边比「四个消费者彼此一致」，这边比「一致的那个值确实来自手册」。
_hb_json = json.load(open(os.path.join(_ROOT, "standards", "source",
                                       "dga-handbook-v2.json"), encoding="utf-8"))

# ⑪a 级序：手册的 alarm 是第 3 级，我们的 alarm 是第 2 级 —— 差一格
try:
    HB.assert_ordinals(_hb_json)
    chk(True, "★级序按序号对齐★ 手册 notice1/notice2/alarm/trip = L1/L2/L3/L4，"
              "与我们的 warn/alarm/danger/trip 逐位对应")
except HB.HandbookError as e:
    chk(False, f"级序断言失败：{e}")

# 照名字对齐会怎样：手册的 alarm(L3) 落进我们的 alarm(L2)，L2 整个丢掉。
# ★它编译得过、往返得过、四份对账也全绿★ —— 每个点位每一级错一档，没有提示。
chk(HB.OUR_KEYS.index("alarm") != HB.HB_KEYS.index("alarm"),
    "★两边都有一个叫 alarm 的键，但差一级★ 照名字搬 = 每个点位每一级静默错一档")

# ⑪b 逐级重新推导，与生效值比对
_derived = dict(HB.resolve(LIMITS))
_derived.update(HB.resolve_scalars(LIMITS))
_mismatch = []
for _p, _d in _derived.items():
    for _k in HB.OUR_KEYS:
        _want, _got = _d[_k], LIMITS[_p].get(_k)
        if (_want is None) != (_got is None) or (
                _want is not None and abs(float(_want) - float(_got)) > 1e-9):
            _mismatch.append(f"{_p}.{_k} 推导={_want} 生效={_got}")
chk(not _mismatch,
    f"★{len(_derived)} 个点位 × 4 级全部可从手册重新推导出来★（{len(_mismatch)} 项对不上）"
    + ("：" + "；".join(_mismatch) if _mismatch else ""))

# ⑪c 单调性：合并之后每一把梯子都必须单调，否则 alertLadderMonotonic 会在装载时告警
for _p, _d in _derived.items():
    _seq = [_d[_k] for _k in HB.OUR_KEYS if _d[_k] is not None]
    _ok = all(HB.stricter(x, y, _d["op"]) == x and x != y
              for x, y in zip(_seq, _seq[1:]))
    chk(_ok, f"{_p} 合并后的梯子严格单调：{_seq}（op {_d['op']}）")

# ⑪d ★永不放宽是逐级的★ —— 手册在好几处比我们松，那几格必须保留既有值
chk(LIMITS["co"]["warn"] == 350.0 and LIMITS["co"]["alarm"] == 570.0,
    "★CO 的前两级保留既有的 350/570★ 手册 110kV 档是 500/800，比我们松 —— "
    "只钳 warn 一级的话 alarm 会被静默放宽到 800")
chk(LIMITS["h2"]["warn"] == 100.0,
    "★氢气 warn 保留既有的 100（IEEE 90 分位）★ 手册是 150，取严的那个")

# ⑪e ★手册沉默 ≠ 手册许可★
chk(_hb_json["concentration"]["points"]["co2"]["by_band"] is None
    and LIMITS["co2"].get("warn") == 2500.0,
    "★CO2：手册明写「无硬性浓度阈值」，但我们保留 IEEE 的 2500/4000/10000★ "
    "照字面删掉是往漏报方向减覆盖，而漏报清零的优先级高于来源优先级")
chk("oil_temp" not in _derived and "cooling_mode" not in json.dumps(
        json.load(open(STACK_JSON, encoding="utf-8")).get("devices", [])),
    "★油温挂起★ 手册按冷却方式分档，而铭牌里没有 cooling_mode —— 没有可分档的依据，"
    "加个空字段只会把每台都路由到最严档")

# ── ⑫ ★按台分档：分档表的出处写在 policy 里，每台按自己的铭牌解析★ ────────────
hdr("⑫ 按台分档（policy 的 by_band + 每台 voltage_kv）")

_pol = json.load(open(HB.POLICY_PATH, encoding="utf-8"))
_base = {k: dict(v) for k, v in _pol["own_limits"]["points"].items()}
_strip = lambda r: {k: v for k, v in r.items() if k != "notes"}   # noqa: E731

# ⑫.1 结构：被手册接管的每个点位都必须在 policy 里声明 by_band
for _p in _pol["handbook_adoption"]["points"]:
    chk("by_band" in _pol["own_limits"]["points"].get(_p, {}),
        f"own_limits.points.{_p} 声明了 by_band —— "
        "★分档表的出处是策略，不许写死在 .py 里★")

# ⑫.2 ★行为不变★：三台现网机都是 110kV，按台解析必须与既有的全网口径**逐级相同**
#     这条是本次改造的回归线：换的是结构，不是任何一个数。
_fleet = HB.resolve(_base)
_dev110 = HB.resolve_for_kv(_base, 110.0)
chk(all(_strip(_fleet[p]) == _strip(_dev110[p]) for p in _fleet),
    "110kV 按台解析 与 全网一档 逐级完全相同 —— ★结构改了、数一个没动★")

# ⑫.3 ★分档只能更严，永远不会比 own_limits 更松★
#     这是 never_relax 的直接后果，但必须实测：它是"按台分档会不会放宽阈值"
#     这个问题的答案，而那个问题一旦答错就是全网漏报。
def _stricter_or_eq(a, b, op):
    if a is None or b is None:
        return True
    return (a <= b) if op in (">", ">=") else (a >= b)

_relaxed = []
for _kv in (35, 110, 220, 330, 500, 750, 1000):
    _r = HB.resolve_for_kv(_base, float(_kv))
    for _p, _lad in _r.items():
        _op = _base[_p]["op"]
        for _lv in ("warn", "alarm", "danger", "trip"):
            _own = _base[_p].get(_lv)
            _eff = _lad.get(_lv)
            # 生效值必须不比我们自己的底线更松（置空不算放宽：更高一级会抓住）
            if _own is not None and _eff is not None and not _stricter_or_eq(_eff, _own, _op):
                _relaxed.append(f"{_kv}kV {_p}.{_lv}: 底线 {_own} → 生效 {_eff}")
chk(not _relaxed,
    f"35~1000kV 全扫一遍，没有任何一级被放宽（放宽的：{_relaxed}）—— "
    "★own_limits 是底线，by_band 只能在底线之上收紧★")

# ⑫.4 分档确实**起作用**了（否则上一条空跑也能过）
_m220 = HB.resolve_for_kv(_base, 220.0)["micro_water"]
chk(_m220["warn"] == 22.0 and _dev110["micro_water"]["warn"] is None,
    f"微水 220kV 档拿到 warn=22（110kV 档没有这一级）—— 分档真的在选行"
    f"（实得 220kV warn={_m220['warn']}）")

# ⑫.5 ★铭牌没填 voltage_kv → 取最严档，不猜★
#     ★"没传参数"与"传了 None"必须分开★：第一版把两者都写成 None，
#     于是没填铭牌的设备静默按全网 110kV 判了 —— 正是"缺字段就放宽"。
_unknown = HB.resolve_for_kv(_base, None)
chk(_unknown["micro_water"]["warn"] == 12.0,
    f"没填电压 → 微水落到最严档 warn=12（实得 {_unknown['micro_water']['warn']}）")
chk(_strip(_unknown["micro_water"]) != _strip(_dev110["micro_water"]),
    "★没填电压 ≠ 按全网口径★ 两者的结果必须不同，否则「不猜」是句空话")
chk("没填" in _unknown["micro_water"]["notes"][0],
    "解析结果里明说了「铭牌没填 → 取最严档」，界面照原样显示")

# ★下面两条改的是**策略文件**，不是传进去的梯子★
# by_band 是策略，住在 custom_limit_policy.json 里；改现场阈值就是改那个文件。
# （第一版把 by_band 塞进 `existing` 里试，当然不生效 —— 那是"我们的梯子"，
#  不是"分档表的出处"。两者同住在 own_limits.points 下，但读的人是不同的代码。）
import tempfile                                          # noqa: E402


def _with_policy(mutate):
    """复制一份 policy、改一处、写临时文件，返回路径。"""
    pol = json.loads(json.dumps(_pol))
    mutate(pol)
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(pol, f, ensure_ascii=False)
    return path

# ⑫.6 生产手调：by_band 允许写成**内联数组**（用我们的四级名），不必去动原文
_p6 = _with_policy(lambda p: p["own_limits"]["points"]["c2h2"].__setitem__(
    "by_band", [{"max_kv": None, "warn": 0.1, "alarm": 0.2, "danger": 0.4, "trip": 1}]))
try:
    _tuned = HB.resolve_for_kv(_base, 110.0, policy_path=_p6)["c2h2"]
    chk(_tuned["warn"] == 0.1 and _tuned["trip"] == 1.0,
        f"内联 by_band 生效（现场收紧某一档不必动 source/ 的原文）—— 实得 {_strip(_tuned)}")
finally:
    os.unlink(_p6)

# ⑫.7 引用写错必须**当场报错**，不是静默给个空表
_p7 = _with_policy(lambda p: p["own_limits"]["points"]["c2h2"].__setitem__(
    "by_band", "nosuch:a.b"))
try:
    HB.resolve_for_kv(_base, 110.0, policy_path=_p7)
    chk(False, "引用了不存在的原文文件竟然没报错 —— ★静默 = 那个点位没有阈值 = 不判★")
except HB.HandbookError as _e:
    chk("nosuch" in str(_e), f"引用写错 → 当场 HandbookError（{str(_e)[:44]}…）")
finally:
    os.unlink(_p7)

# ⑫.8 被手册接管、却没给 by_band → 也必须当场报错（不是悄悄跳过那个点位）
_p8 = _with_policy(lambda p: p["own_limits"]["points"]["c2h2"].pop("by_band"))
try:
    HB.resolve_for_kv(_base, 110.0, policy_path=_p8)
    chk(False, "点位被接管却没有 by_band，竟然没报错")
except HB.HandbookError as _e:
    chk("by_band" in str(_e), f"缺 by_band → 当场报错（{str(_e)[:44]}…）")
finally:
    os.unlink(_p8)

print("\n" + "=" * 74)
print(f"通过 {g_pass} / 失败 {g_fail}")
print("=" * 74)
sys.exit(0 if g_fail == 0 else 1)
