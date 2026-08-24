# standards/ — 标准条文与取值策略

本目录回答两个问题，而且**刻意分开回答**：

| 问题 | 在哪里 |
|---|---|
| 标准说多少？ | `source/*.json` |
| 我们怎么用？ | `custom_limit_policy.json` |
| 怎么算？ | `handbook.py`（**生效的那条**）/ `resolver.py`（按台分档，未接线）|

```
standards/
├── source/                       ★阈值的出处，两类，靠 kind 分★
│   ├── dlt722-2014.json          kind=standard_text  对着 PDF 逐格抄
│   ├── dlt596-1996.json          kind=standard_text  只抄了水分一行
│   ├── dga-handbook-v2.json      kind=handbook       ★二手汇编，非标准原文★
│   └── raw/                      来源方给的原件，随时可对照
│       ├── dga-threshold-handbook.md
│       └── dga-threshold-handbook-v2.md
├── custom_limit_policy.json             ★本项目自己的取值策略，一个来源数都没有★
├── handbook.py                   ★生效的那条★ 手册 v2 → 全网一把四级梯子
├── resolver.py                   国标原文 → 按每台 voltage_kv 选档（★还没有调用方★）
└── README.md
```

## ★改阈值：只改一个地方★

全系统的报警阈值只有一个编辑入口：

```
standards/custom_limit_policy.json  →  own_limits.points
```

改完**重新 cmake 构建**，下面三处自动同步（`scripts/gen_alert_limits.py`，
挂在 `alert_limits_gen` 这个 CMake target 上，编译前自动跑）：

| 生成物 | 谁在用 |
|---|---|
| `edge_collector/include/alert_limits.gen.h` | 采集器的编译期默认值 |
| `edge_collector/config/stack.json` 的 `alert_limits` 块 | 部署模板（`run/stack.json` 由 `setup_run.sh` 从它拷） |
| `edge_web/www/assets/alert_limits.gen.js` | 基础版 HMI（`dga.js` 从它取数） |

★这三份是生成物，不要手改★ —— 下一次构建会覆盖掉，而且
`test_threshold_consistency.py` ⑥ 组会先红（它跑 `gen_alert_limits.py --check`）。

`own_limits` 写的是**我们自己的底线**，不是最终值。最终值 =
`own_limits ∘ 手册 v2`（仅 `handbook_adoption.points` 列的那几个点位），
合并规则见 `never_relax`（逐级永不放宽）与 `ladder_monotonic`（倒挂的那级置空）。

### ★两类来源必须分得开★

| kind | 含义 | 能不能当权威 |
|---|---|---|
| `standard_text` | 标准原文，对着 PDF 逐格抄录，带 `verified_on`/`verified_by` | 能 |
| `handbook` | 参考手册。自称依据某些标准，但**手册本身不是标准**；带 `verified: false` + `verified_note` + `claims_basis` + `raw` | ★不能★ |

分不开的后果：手册里那些没见过原文的数（如 DL/T 1498.2-2025 那批）会被当成国标条文引用出去。
`test_standards.py` ① 组按 kind 分别断言这两套要求。

## ★为什么非拆不可★

混在一起的话，「调策略」和「标准改版」两种改动会互相污染，最后没人说得清
某个数到底是标准写的还是我们定的。而这个系统里，**「这个数有没有出处」恰恰是
最要紧的元信息**——有出处的不能随便改，没出处的必须能被质疑。

所以：

- `source/` 下的文件**只能整份替换**（标准出新版时），不接受"顺手调一下"。
  每份带 `verified_on` / `verified_by`，说明是对着谁核过的。
- `custom_limit_policy.json` 里每一条都可以被质疑、被改。两条明确非权威的规则
  （`warn_rule.split_factor`、`band_extrapolation`）自带 `authoritative: false`。
- `resolver.py` 里**不许出现任何阈值数字**，出现了就是又一个真相源。
  `test_standards.py` ① 组有断言钉着这条分工（原文里不许有策略字段，
  策略里不许有"已核对原文"标记）。

## 解析出来的东西去哪了

★配置期展开★：`scripts/resolve_limits.py` 按每台的铭牌（`voltage_kv` +
`op_state`）算出该台的 `warn`/`alarm`，写进 `stack.json` 的
`devices[].alert_limits`。运行期各模块只读普通数字。

不在运行期现算的理由：分档规则若在运行期解析，C++ 采集器、adv_edge_web、
edge_web、rate_baseline 四处各要实现一遍——那是把「四份**数值**漂移」升级成
「四份**规则**漂移」，后者连对账都写不出来。

代价明码标价：**改铭牌之后要重跑一次展开脚本**。

## 解析器只动两个数

只产出 `warn` / `alarm`。

- **不动 `op`**——各表方向本就不同（表3「超过…」是 `>`，表2「应符合 <10」是 `>=`，
  DL/T 596「≤35」是 `>`），而方向写反的后果这个项目吃过：`oil_level` 的 `LE`
  一翻，油位低到底也不报警。为一个测度为零的边界点去动方向，不划算。
- **不动 `danger`**——标准没给第三级，那是本项目的工程判断。

## warn 这一级是怎么来的

★国标大多只规定一个数（对应本系统的 `alarm`）★，「注意」这一级得自己定。
按优先级，解析结果的 `notes` 里每次都会写明走的是哪一条：

| | 来法 | 有无出处 |
|---|---|---|
| ⓪ | 标准自己给了注意级触发值 | ★有★ 目前只有乙炔 ≥330kV 的 `0.1`（DL/T 722-2014 9.3.3 b)） |
| ① | 借该点位别的电压档里更严的那个 | ★有★ 仍是标准数字（110kV 乙炔 warn=1 借自 ≥330kV 档） |
| ② | `alarm × split_factor` | **无** 纯工程取值，`approximate=True` |

再叠一条**永不放宽**：`final = stricter(既有 warn, 解析 warn)`。既有阈值里有比
国标更严的（氢气 warn=100 来自 IEEE 90 分位，国标 150），一律以国标覆盖的话，
这次"对齐标准"就会变成一次静默放宽。标准的注意值是「到了就该注意」的下限，
比它更早报不构成不符合。

## `approximate` 这个标志

解析结果带 `approximate: bool`，为真表示**掺了非权威成分**——用了 ② 的兜底系数、
电压落在标准档界之外被外推、或者铭牌压根没填电压。界面必须能把"照着标准算出来的"
和"我们兜的底"分开显示。

当前三台演示设备里，T1（110kV / 运行中）的四个数**全部来自标准原文**，
`approximate=False`。

## 手册（dga-handbook-v2）带来的结构性变化

它比国标原文全面，但和现有结构有四处对不上，**都还没实现**：

| # | 落差 | 状态 |
|---|---|---|
| 1 | **四级**（注意值1/注意值2/告警值/停运值）vs 现有三级 | ✅ **已落地（2026-08-07）**：`AlertRule` 加 `trip_v` + bit25，见下 |
| 2 | **设备状态是三个**：投运前/交接 → 试验观察期(投运后 0-28d，★放宽★) → 正常运行期 | 待做：`op_state` 从 2 值扩到 3 值 |
| 3 | **产气速率按周**（μL/L·周、%/周），另有 2h 短时增量 | 待做：周窗（已定：月窗相对速率删掉，只留周窗） |
| 4 | **油温按冷却方式**（ONAN / ONAF·ODAF），RS%，装置硬件故障闸门 | 待做：新铭牌字段 `cooling_mode`；RS% 已定暂不做 |

**另外 2026-08-07 用户拍板「所有阈值，优先按手册 v2 来」** —— 浓度阈值本身
（不含上表 2/3/4 那三项结构改动）已按手册重定，展开机器是 `handbook.py`，
详见 `ALERT_CODES.md` 的「★所有阈值改按《手册 v2》★」一节。

★第 2 条最容易搞错★：「投运前/交接试验」在**投运之前**、值最严（DL/T 722 表2：乙炔<0.1、
总烃<20）；「试验观察期」在**投运之后**头四周、浓度绝对值反而**放宽**（H₂/总烃/CO ×1.5、
微水 ×1.3，新绝缘本体脱气）。把两者当成同一个状态，会让新投设备被最严的交接值判，天天报。

试验观察期有三条硬性**不放宽**：乙炔（且检出 >0.2 直接升二级）、RS%、**停运值不豁免**。

## ★梯子是四级，且「从上往下填」★（2026-08-07）

解析器接线前必须知道这两件事，否则填错格 = 静默的错级：

1. **四级**：`warn`/`alarm`/`danger`/`trip` → 电平 1/2/3/4。四级**都可以是 null**。
2. **数不够时的填法：`danger` > `alarm` > `warn`。** 只有两个标定数的量写成
   `{warn:null, alarm:X, danger:Y}`。理由：填在低两档会让这个量**永远到不了
   第 3 级**，`bit24` 对它形同不存在，严重度天花板被静默封死；填在高两档只是
   把同一次越限报重一档 —— 越限本身两种写法都报得出来，漏不掉。

## 两条路：`handbook.py` 生效，`resolver.py` 待接线

| | `handbook.py` | `resolver.py` |
|---|---|---|
| 来源 | 手册 v2（`kind=handbook`，★二手★）| DL/T 722 / 596 原文（★权威★）|
| 分档 | **全网一个电压口径**（`fleet_voltage_kv`）| **按每台铭牌** `voltage_kv` |
| 产物 | 全局 `alert_limits` 四级 | `devices[].alert_overrides` |
| 状态 | ★生效中★ | ★至今没有任何调用方★ |

**为什么按台分档还不能接**：今天没有任何显示层读得到 per-device 阈值 ——
`adv_edge_web/common/scope.py::alert_limits()` 只返回全局那一份，
`edge_web/www/assets/dga.js` 干脆把梯子写死在 JS 里。一旦分叉，现象是
「采集器判了告警、屏幕上是绿的」= 漏报，而且现有测试一条也看不见。
那两处改成读每台有效阈值，是接 `resolver.py` 的前置条件。

`resolver.py` 产出的仍叫 `(warn, alarm)`，接线时还得先定它们落到梯子的哪两格。
手册这条路没有这个问题：手册自己就给四级，四个格子一一对应。
`edge_diagnose/tests/test_standards.py` ⑩ 组钉住"两条路没有被悄悄合并"，
⑪ 组把手册那条路的每一级都重新推导一遍再与生效值比对。

### `handbook.py` 的两条合并规则

1. **逐级永不放宽**（`never_relax.per_level`）：每一级取「既有」与「手册」里更严的。
   只钳 `warn` 一级的话，CO 的 L2 会被手册的 800 静默放宽掉我们既有的 570。
2. **非单调的那一级置空**（`ladder_monotonic.on_conflict = "null"`）：
   逐级合并会造出倒挂的梯子（微水 30/25/…、氢气 …/1800/700）。
   ★置空不是删掉一级监视★ —— 越限照样被更高的那一级抓住，一行覆盖都不丢。

### ★级序按序号对齐，不按名字★

手册 `notice1/notice2/alarm/trip` = L1/L2/L3/L4；
我们 `warn/alarm/danger/trip` = L1/L2/L3/L4。**两边都有一个 `alarm`，但差一级。**
照名字搬会让每个点位每一级静默错一档，且编译/往返/四份对账全绿。
`handbook.assert_ordinals()` 钉住它：手册改版重排级序时**启动即失败**，不许自动跟随。

## 已知未覆盖

- `source/dlt596-1996.json` 只抄了「水分」一行。同表还有酸值、闪点、击穿电压、
  界面张力、tgδ、体积电阻率等，本系统目前都不采，故不抄——抄了却没人用，
  反而会让人以为已经在判。
- DL/T 722 表3 里 **CO / CO2 没有绝对注意值**（原文写「见 10.2.3.1」，改用
  CO2/CO 比值）。我们 `alert_limits` 里 CO 的 350/570/1400 来自 **IEEE，不是国标**。
  误把 CO 列进 `resolved_points` 会当场报错，不会静默算出个数。
- IEC 60599 三比值表在 `shared/iec60599_table.py`、诊断召回带在
  `config/dga_params.json`。★那两份没有搬进来★——它们挂在已锁定的诊断路径上，
  搬动要连带跑召回回归，是一次独立的改动。
