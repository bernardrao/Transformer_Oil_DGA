"""contract.py — 前后端字段契约的**唯一真源**（边缘高级版）。

    test/contract_check.py   拿它校验真实 API 的响应
    gen_types.py             拿它生成前端 frontend/src/lib/types.gen.ts

★为什么类型系统不够★（中心侧踩过的坑，原样适用）
`/api/stations` 后端返回 `warn_only`，前端 interface 手写成 `warn`，
页面静默显示"—"。**TypeScript 全绿** —— 手写 interface 只是声明，
JSON 是运行时的东西，编译器根本没见过后端。这一层与前端框架无关。

类型记号：str / num / bool / any，问号后缀表示可为 null。
★bool 不要写成 num★：available:false 与 available:0 在 JSON 里是两个类型。
"""

# 共用片段 ────────────────────────────────────────────────────────────────────
_TREND = {"hours": "num", "bucket_sec": "num", "rows": "any"}

# ★"不可用"是有结构的，不是空数组★
# 三种状态必须能区分：① 未接入 ② 已接入但断链 ③ 后端挂了。
# ③ 走 503（common/route.py），①② 靠 available + reason 区分。
# 把 available 钉进契约，将来翻成 true 就是一次显式的契约变更，
# contract_check 会拦住"悄悄从未接入变成有数据了"这种漂移。
_UNAVAIL = {"available": "bool", "subsystem": "str", "reason": "str", "rows": "any"}

CONTRACT = {
    "health": {
        "path": "/api/health", "scoped": False,
        "shape": {"devices": "num", "latest_ts": "str?", "seq": "num?"},
    },
    "devices": {
        "path": "/api/devices", "scoped": False,
        # 台账来自 stack.json 的 nameplate 块（不是采集数据）。全部是 str? ——
        # ★容量也是字符串★：数值型的 0 与"没填"分不开，而"没填"必须看得见。
        # configured=false 表示这台一项都没填，界面要明说"铭牌未配置"，
        # 不能排出五个"—"（那与"填了但缺某几项"分不出来）。
        "shape": [{"device_id": "str", "company_id": "str?", "station_id": "str?",
                   "transformer_id": "str?", "protocol": "str?",
                   "nameplate": {"configured": "bool", "model": "str?",
                                 "capacity_kva": "str?", "manufacturer": "str?",
                                 "made_on": "str?", "commissioned_on": "str?",
                                 "voltage_kv": "str?",
                                 "oil_mass_kg": "str?",
                                 "oil_density_kg_per_l": "str?"}}],
    },
    "home": {
        "path": "/api/home", "scoped": True,
        # diagnosis 可以为 null —— 界面必须显示"暂无结论"，★绝不显示"正常"★。
        # 没判过 ≠ 判过且正常，把前者显示成后者就是漏报。
        # bars：逐点 {value, level, quality, has_limit, warn, alarm, op}。
        # ★level = -1 是"不表态"，不是"正常"★（缺失 / 质量坏 / 压根没阈值）
        # 结构用 any：键是点名，随点表变，钉死反而会拦住加点位。
        # mask_check.agrees=false ⇒ 界面必须显式喊出来（柱子颜色可能不可信）。
        "shape": {"device": "str", "transformer_id": "str", "ts": "str?", "current": "any",
                  "event_warn": "num", "event_alarm": "num",
                  "open_reviews": "num", "diagnosis": "any",
                  "bars": "any",
                  # 铭牌缺项。★blocking 与 info 必须分开★ —— 前者会改变判级结果
                  # （缺电压 → 按最严档判；缺油量 → 绝对产气速率整条不判），
                  # 后者只影响台账显示。混成一条红的话值班员会对它脱敏。
                  # ★列**全部**铭牌字段（带 present），不是只列缺项★
                  # 只列缺项的话，台账填全的机器上数组是空的，契约就没有素材
                  # 核对字段名 —— 而"都填全了"正是我们希望的生产状态。
                  "nameplate_gap": {"ok": "bool", "configured": "bool",
                                    "fields": [{"field": "str", "present": "bool",
                                                "severity": "str", "why": "str"}]},
                  # CO/CO2 比值（纤维素降解）。★分子是 CO★——写成 CO2/CO 判据全反
                  "co_over_co2": {"value": "num?", "co": "num?", "co2": "num?",
                                  "level": "num", "quality": "bool",
                                  "has_limit": "bool", "warn": "num?",
                                  "alarm": "num?", "danger": "num?", "trip": "num?",
                                  "op": "str?"},
                  # TDCG = 六种可燃气之和（含 CO/H2）。★不是 total_hc★
                  "tdcg": {"value": "num?", "level": "num", "quality": "bool",
                           "has_limit": "bool", "parts": "any", "warn": "num?",
                           "alarm": "num?", "danger": "num?", "trip": "num?",
                           "op": "str?"},
                  "mask_check": {"agrees": "bool", "reason": "str?"}},
    },
    # bars：逐点电平（同 /api/home）。★结构用 any★ 键随点表变，钉死会拦住加点位；
    # 但这个键本身必须在 —— 缺了它方格的越限边框整块不上色，而页面看起来
    # 一切正常（每一格都是默认灰边），是典型的"看起来正常"。
    "gas": {
        "path": "/api/gas", "scoped": True,
        "shape": {"device": "str", "current": "any", "bars": "any", "trend": _TREND},
    },
    "core": {
        "path": "/api/core", "scoped": True,
        "shape": {"device": "str", "current": "any", "bars": "any", "trend": _TREND},
    },
    "oil": {
        "path": "/api/oil", "scoped": True,
        "shape": {"device": "str", "current": "any", "bars": "any", "trend": _TREND},
    },
    "diag": {
        "path": "/api/diag", "scoped": True,
        # ★ratios.code 为 null 不是"正常"★ get_fault_code 返回 None 的含义是
        # "三个比值落不进表里任何一条规则"（低浓度时很常见），界面必须显示
        # "比值法未给出倾向"。渲染成"正常"就是把"没判过"说成"判过且合格"。
        # ★latest_diagnosis 同样可以为 null★ —— 显示"暂无结论"。
        # rates 的四个窗口结构由 shared/rate_rules.RateResult 定（本模块不复制
        # 它的形状，钉死会拦住那边加字段），所以是 any；但 available/reason
        # 必须钉住 —— 它们是"不可判"与"没超标"的唯一区分。
        "shape": {"device": "str", "reading_ts": "str?",
                  "ratios": {"available": "bool", "reason": "str",
                             "r1": "num?", "r2": "num?", "r3": "num?",
                             "code": "str?", "name": "str?"},
                  "rates": {"available": "bool", "reason": "str",
                            "daily": "any", "monthly": "any",
                            "relative_monthly": "any", "absolute_gas": "any"},
                  "latest_diagnosis": "any",
                  "open_reviews": "any"},
    },
    "pd": {
        "path": "/api/pd", "scoped": False,
        "shape": {**_UNAVAIL, "layout": "any"},
    },
    "vib": {
        "path": "/api/vib", "scoped": False,
        "shape": {**_UNAVAIL, "layout": "any"},
    },
    "load": {
        "path": "/api/load", "scoped": False,
        "shape": {**_UNAVAIL, "reserved_columns": "any"},
    },
    "system": {
        "path": "/api/system", "scoped": False,
        "shape": {"devices": "any", "ring_head_seq": "num?",
                  "upload_cursor": "any", "meta": "any"},
    },
}
