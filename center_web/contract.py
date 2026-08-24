"""
contract.py — ★中心侧 API 的字段契约，唯一真源★

## 为什么要有这个文件

迁移 SvelteKit 原型时踩到一个 bug：`/api/stations` 返回的是 `warn_only`，
前端写成了 `warn`，页面**静默显示 `—`**。而当时前端是 TypeScript ——
**TypeScript 没抓到**。因为手写的 `interface` 只是"我以为后端长这样"的声明，
JSON 是运行时的，声明错了编译照过。

也就是说：类型层能防"前端内部改名漏改"，**防不了前后端契约漂移**。
而契约漂移在本系统里是漏报通道 —— 一个字段名错了，界面上就是个 `—`，
和"这台没数据"长得一模一样，没有任何报错。

所以字段名必须有**一个**真源，两侧都从它派生：

    contract.py  ──(contract_check.py)──▶  校验真实 API 确实返回这些字段
                 └─(gen_types.py)───────▶  生成前端 types.ts，前端不许自己写字段名

★换前端框架不影响这一层★——这也是 advisor 指出的：想用换框架买的安全，
一多半可以不换框架就买到。

## 类型记号

    "str"   字符串            "num"   数字
    "num?"  数字或 null       "str?"  字符串或 null
    [ {...} ]  同构数组
"""

# 共用片段 ────────────────────────────────────────────────────────────────────
_ID = {"company_id": "str", "station_id": "str", "transformer_id": "str"}

# ★报警双掩码★ alarm 位是 warn 位的**子集**（码表见根 ALERT_CODES.md）。
# 任何判定都必须 alarm 优先，不能相加、不能并列。
_MASKS = {"event_warn": "num", "event_alarm": "num"}

# 测点。★缺失是 null，绝不是 0★ —— 0 是有意义的测量值，
# 把"没测到"写成 0 会让越限判断凭空多出一个正常读数。
_GASES = {
    "h2": "num?", "ch4": "num?", "c2h6": "num?", "c2h4": "num?", "c2h2": "num?",
    "oil_temp": "num?", "oil_level": "num?", "micro_water": "num?",
    "gas_content": "num?", "core_current": "num?", "clamp_current": "num?",
}

# v4 预留位：现场没接传感器时**全部为 null**。
# ★为什么明明没数据也要进契约★ —— 契约管的是"字段在不在"，不是"值有没有"。
# 让它们从第一天就出现在响应里，前端就能一次写好渲染（null → 显示 —），
# 等现场真接上传感器时不用改任何一端。反过来"等有数据再加字段"，
# 就会在通电当天出现"采到了但页面不显示"，而这恰恰是没人会去查的那种故障。
_RESERVED = {
    "oil_temp_top": "num?", "oil_temp_bottom": "num?",
    "winding_temp": "num?", "ambient_temp": "num?", "ambient_humidity": "num?",
    "load_current_a": "num?", "load_current_b": "num?", "load_current_c": "num?",
    "load_active_power": "num?", "load_rate": "num?",
}

CONTRACT = {
    "health": {
        "path": "/api/health", "scoped": False,
        "shape": {"transformers": "num", "latest_ts": "str?"},
    },
    "companies": {
        "path": "/api/companies", "scoped": False,
        "shape": [{"company_id": "str", "total": "num", "alarm": "num"}],
    },
    "overview": {
        "path": "/api/overview", "scoped": True,
        # ★warn_only 不是 warn★：alarm 是 warn 的子集，后端给的是"仅注意"
        # （warn 非零且 alarm 为零）。写成 warn 就是上面说的那个 bug。
        "shape": {"total": "num", "alarm": "num", "warn_only": "num",
                  "normal": "num", "open_reviews": "num", "latest_ts": "str?"},
    },
    "stations": {
        "path": "/api/stations", "scoped": True,
        "shape": [{"company_id": "str", "station_id": "str", "total": "num",
                   "alarm": "num", "warn_only": "num", "latest_ts": "str?"}],
    },
    "transformers": {
        "path": "/api/transformers", "scoped": True, "params": {"limit": 2},
        "shape": {"total": "num", "limit": "num", "offset": "num",
                  "rows": [{**_ID, **_MASKS, **_GASES, **_RESERVED, "ts": "str"}]},
    },
    "transformer_detail": {
        "path": "/api/transformer/{company}/{station}/{transformer}", "scoped": False,
        # ★decision 可以为 null★ —— 没有结论时界面必须显示"暂无结论"，
        # 绝不显示"正常"。没判过 ≠ 判过且正常，把前者显示成后者就是漏报。
        "shape": {**_ID, "decision": "str?", "open_reviews": "any",
                  "note": "any", "review_note": "any",
                  "current": "any", "diagnosis": "any"},
    },
    "history": {
        # ⚠️ 这个端点返回**裸数组**，与其它分页端点的 {rows,total,...} 不一致。
        # 记在这里而不是悄悄改 —— 改它要同时改前端，属于迁移期一并处理的事项。
        #
        # 曾漏查 oil_level（油位有独立报警位 bit 9，却出不了趋势）——
        # 就是 contract_check 第一次跑抓出来的。加列是向后兼容的，已补。
        "path": "/api/history/{company}/{station}/{transformer}", "scoped": False,
        "params": {"hours": 1, "limit": 2},
        "shape": [{**_MASKS, **_GASES, **_RESERVED, "ts": "str"}],
    },
    "alerts": {
        # ★下钻到单台 + 30 天窗★ 2026-08-13 给 SOE 加了复位保持（去抖）之后，
        # 24 小时里**很可能一条事件都没有**（那正是它要达到的效果），而契约校验
        # 需要至少一行才能核对字段名。下钻单台把窗口上限从 72h 放到 720h
        # （见 api/alerts.py 的 hi），拿到样本行的机会大得多。
        # ★不要为了让这条过就把"数组为空"降级成通过★ —— 那是把契约校验关掉。
        # 真到了全机群 30 天零跳变还查不到样本，那是数据问题，该当场红。
        "path": "/api/alerts", "scoped": True,
        "params": {"hours": 720, "limit": 2, "transformer": "T2"},
        # hours 是**后端实际生效的窗口**，可能被收窄（不下钻单台时上限 72h）。
        # 前端必须回显这个值而不是用户选的值，否则就是"看起来正常"的谎。
        "shape": {"hours": "num", "limit": "num", "offset": "num",
                  "rows": [{**_ID, **_MASKS, "prev_warn": "num",
                            "prev_alarm": "num", "ts": "str"}]},
    },
    "reviews": {
        "path": "/api/reviews", "scoped": True,
        # ★排序键是 last_ingest_ts（UTC）不是 last_edge_id★ ——
        # edge_id 是每个边缘各自的自增序列，多边缘不可比。
        "shape": {"total": "num", "limit": "num", "offset": "num",
                  "rows": [{**_ID, "item_id": "str", "status": "str",
                            "last_event_ts": "str", "diagnosis_id": "num?",
                            "last_edge_id": "num", "last_ingest_ts": "str"}]},
    },
}
