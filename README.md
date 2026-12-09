# 变压器油中溶解气体（DGA）在线监测与诊断

边缘采集（C++）→ 边缘诊断（Python）→ 中心汇聚（DI 库）→ 只读看板（Vue3）
的一整套在线监测系统，外加课题2任务2.2 的中心侧融合模型骨架。

> **本文档后半部分**（「任务2.2 多源信息融合诊断模型」那个大标题以下）
> **只讲模型骨架**（D-S / 贝叶斯网络 / Transformer / GNN 两级融合），
> 那是**还没接线**的中心侧算法。现在真正在跑的是边缘那条链路，
> 起停见下面的「[启停](#启停)」，装机见「[从零开始：编译 + 安装](#从零开始编译--安装)」。

---

## 启停

全部走 `scripts/stack.sh` 这一个入口，**不要手工 `systemctl start` 单个服务** ——
启动顺序是有讲究的，见下面「顺序为什么不能乱」。

```bash
cd <仓库根>                                      # 本机是 /projects/91/transformer/algorithm
export DI_PASSWORD=… IC_DI_PASSWORD=…   # ★口令不在仓库里，见「凭据」一节★

./scripts/stack.sh              # ＝ status（默认）
./scripts/stack.sh start        # 按依赖顺序拉起（幂等，已在跑的跳过）
./scripts/stack.sh stop         # 逆序停止
./scripts/stack.sh restart      # stop → sleep 2 → start
./scripts/stack.sh test         # 全部回归：C++ 纯函数 / Python 诊断 / 前端渲染
./scripts/stack.sh logs edge-web   # 省略服务名 = industrial-collector，各 60 行
./scripts/stack.sh adopt        # 把手工起的野进程收编成 systemd 单元
```

### 9 个服务与顺序

`start` 按下表从上到下，`stop` 从下到上：

| # | 服务 | 是什么 |
|---|---|---|
| ⓪ | `center-sink-broker` | MQTT broker :15631（docker 容器 `ic_mqtt`） |
| ① | `dga-61850-source` | 模拟数据源 :15638（三台 × 16 个量） |
| ② | `industrial-collector` | 采集 ★不监听任何 HTTP 端口★ |
| ②′ | `edge-web` | 边缘 HMI :15680（独立进程） |
| ②″ | `adv-edge-web` | 边缘高级版 :15681（只读 `stack.db`） |
| ③ | `edge-diagnose-runner` | 诊断闸门 readings → diagnosis |
| | `edge-result-uploader` | 边缘结论上送 |
| ⑤ | `center-sink-consumer` | 中心消费入库 → DI 库 |
| ⑥ | `center-web` | 中心看板 :15690 |

### 顺序为什么不能乱

- **⓪ 必须排在 ② 之前。** 采集器在 broker 未就绪时启动，曾经会永远停在「首连失败」
  而**北向静默中断** —— 所有单元都是 `active`、界面一切正常、数据就是不上去
  （2026-07-30 抓到，已修，见 TODO）。真机上 broker 在中心、跨广域网，随时可能
  不可达，所以**顺序只是降低踩坑概率，不是那个 bug 的修复**。
- **② 连不上 ① 就没有数据；③ 要等 ② 写出 readings 才有东西可判。**
- **②′ / ②″ 可以任意时刻起停**，连不上 ② 时界面如实显示「采集器未运行」，不会跟着起不来。
  ★反过来绝对不行★：`industrial-collector` 的 unit 里不得出现任何指向 edge-web 的
  `After/Requires/Wants`，否则 Web 崩溃循环会拖住采集 = 凭空多一条故障链。

### ★`stop` 停不干净的两处★

```bash
./scripts/stack.sh stop                     # 只停上面那 9 个服务
sudo systemctl stop dga-rate-baseline.timer dga-db-maintenance.timer   # ★还要这一条★
```

1. **两个定时器不在 `stop` 的清单里**，`stop` 完照样按时触发。实测 `stop` 之后
   `dga-rate-baseline.timer` 仍在 `active`，1 小时后照常跑基线保留。
   要真的「全停」，得按上面那条把 timer 也停掉。
2. **`stop` 不动 DI 库**，那是本机公共服务，别人也在用 —— 这是**有意的**，不是漏了。

### `status` 看的是什么

★**行数在不在涨，不是 PID 在不在**★ —— 全链路最常见的故障形态是
「进程都在、界面不报错、数据其实没在流」，上面 ⓪ 那个活例子就是。
`status` 会隔 10 秒采样两次，逐跳打出增量：

```
① 模拟源 → 采集 (readings)      302924 行  +5 ↑
② 采集 → 北向环 (cache_ring)   1659985 行  +6 ↑
③ 诊断产出 (diagnosis)          302948 行  +5 ↑
④ 上送 → 中心 (center.readings)          读不到
```

第一段还会把解析后的 `IC_SRC / IC_OUT / IC_RUN / IC_DB` 打出来 ——
★路径覆盖写错了必须当场看见★，否则它会去查一个不存在的库，而
「行数没在涨」和「数据真的停了」在屏幕上长得一模一样。

## 一键搭演示环境

换一台机器搭演示，整套是**三条命令**：

```bash
export DI_ADMIN_PASSWORD=…              # DI 库管理员；不给会交互问
bash scripts/install.sh all_demo        # 自检 → 编译 → 建表 → 建账号 → 起服务
bash scripts/install.sh demo_stop       # 一键全停（含★两个定时器★）
bash scripts/install.sh demo_purge      # 清理：整库 DROP + 删边缘库 + 删容器 + 卸单元
```

`all_demo` 的顺序是：`preflight → deps → 编译 → setup_run → db_schema → db_users
→ broker_image → install_units → migrate_credentials → enable_units → status`。
每一步也都能单独跑，`bash scripts/install.sh list` 列全部。

### 连接参数放配置文件（不用每次 export）

```bash
bash scripts/install.sh init_config     # 生成 /etc/dga/di-admin.env 模板（600，口令留空）
sudo $EDITOR /etc/dga/di-admin.env      # 填 DI_URL / DI_ADMIN_USER / DI_ADMIN_PASSWORD
bash scripts/install.sh show_config     # 核对生效值与来源（口令只显示"已设 N 个字符"）
```

**优先级：环境变量 > 配置文件 > 内置默认**，临时改一次不必动文件。认 6 个键：
`DI_URL` `DI_ADMIN_USER` `DI_ADMIN_PASSWORD` `DI_DB_NAME` `DI_SINK_USER` `DI_WEB_USER`。
换路径用 `DI_CONF=/path/x.env`。

- **只按行解析，不 `source`**：口令里带 `$` 或反引号不会被展开、更不会被执行；
  不认识的键会出声警告而不是静默吞掉。
- **这是管理员凭据，与 `center-sink.env` / `center-web.env` 是两码事**：
  那两份是服务运行时用的最小权限账号，systemd 会读；本文件只给装机脚本读，
  **任何 `.service` 模板都不许 `EnvironmentFile` 它**（`install_check` ⑩ 钉着）。
- 权限不是 600 会告警但不拦；`*.env` 已在 `.gitignore`，不会被推上去。

**★它不装两样东西★**：**DI 库本身**和 **docker 本身**。这两样请提前准备好 ——
装库涉及磁盘规划和版本选择，不该由一个部署脚本替你决定。

### preflight 会先把能挡路的查一遍

放在那 20~25 分钟的编译**之前**，一次性打出清单：`gcc-9`（`bootstrap.sh` 里是
**硬指定**不是建议）、`cmake`、`docker`、前端 `dist` 在不在、依赖源码哨兵、
以及 **DI 库能不能真的登录**。

★最后一条是真发一条 `SELECT 1`，不是只看 `/ping`★ —— `/ping` 是不带凭据的健康检查，
口令错、账号没了它照样回 `Ok`。本机 2026-12-09 就是这个样子：ping 正常，而
`default` 和 `center_sink` 都认证失败。只验 ping 就放行，等于把"口令不对"推到
编译完成之后才爆。

### 建表语句是 Skd 4.x 写法（依据 SKD_USAGE_GUIDE）

`center_sink/di/*.sql` 用 Skd 的名字写，**写上游名字会直接语法错误**：

| 上游写法 | Skd 4.x 写法 |
|---|---|
| `ENGINE = ReplacingMergeTree(ver)` | `ENGINE = DedupSkStore(ver)` |
| 建表 `ORDER BY (…)` | 建表 `SORT BY (…)`（`SELECT … ORDER BY` 照常） |
| `String` / `Nullable(T)` / `DateTime64(3,'UTC')` | `VARCHAR` / `Null(T)` / `datetimep(3,'UTC')` |
| `system.tables` / `system.users` | `sk_info.tables` / `sk_info.users` |

**验证过**：2026-12-09 在隔离实例（Skd 4.20.03）上，旧写法 18 条里 **15 条失败**
（起点都是 `ORDER BY` 语法错误）；改完后 `db_schema` 真走 HTTP 逐条执行 26 条全过、重跑幂等、
`db_users` 建出的两个账号权限对（sink 能写、web 写被拒）、物化视图在最小权限账号下照常搬运、
`soe_debounce_check` 13/0、`center_web` 6 个接口 + `contract_check` 全过。
**只验了 4.20.x**；`db_check` 在别的版本上会提醒。

★**认证头改名，且旧名是被静默忽略的**★：Skd 4.20 认 `X-Skd-User / X-Skd-Key`、URL 参数、HTTP Basic；
老的 `X-ClickHouse-User / X-ClickHouse-Key` **不报错、直接被忽略，请求静默退回 `default` 用户**。
`history_consumer` 原来用的就是后者 —— `default` 无口令时它会以最高权限写入（最小权限设计被绕过），
`default` 有口令时只表现为 `Authentication failed`。现已改用 Basic，并在**启动时核对 `currentUser()`**，
和配置的账号对不上就退出。

### 建表不依赖任何客户端二进制

`db_schema` 全程走 HTTP，**逐条**把四个 `.sql` 发过去。两个原因：

- fork 版的客户端二进制叫什么，脚本不该假设；
- HTTP 接口**一个请求只收一条语句**，整文件 POST 过去只执行到第一个分号。

★整个建表过程共用一个 `session_id`★ —— `schema.sql` 第一条是
`SET allow_experimental_window_functions = 1`，而 HTTP 每个请求就是一个独立会话。
不带 session 的话这条 SET 只对它自己生效，后面两条 `CREATE VIEW` 照样被顶回来。
（走客户端二进制时是一个连接一路到底，所以老文档那条命令没踩到这个。）

`db_users` 建 `center_sink`（读写）和 `center_web`（只读），口令**随机生成、
只写进 600 的 env 文件、不打印**；账号已存在就**不动它的口令** —— 一改，正在跑的
服务立刻认证失败，而日志只会说 `Authentication failed`，不会说"刚被人改了口令"。

### 演示数据源：★场景默认 `tour`，否则中心 SOE 页是空的★

演示数据由 `dga-61850-source` 这个模拟源提供（三台变压器 × 16 个量，61850 服务端，
`:15638`）。它有**两套场景**，由单元里的 `DGA_SCENARIO` 选：

| 场景 | 用途 | 中心 SOE 页 |
|---|---|---|
| **`tour`**（默认） | 演示：逐级跨阈值，SET 与 CLEAR 都有 | 一两分钟出第一条，一轮 90 分钟 |
| `steady` | SOE 去抖那组实测数字的**夹具**，保留不删 | **几乎是空的** |

**为什么非得分两套**：★报警掩码是按**类别**编码的★（`bit1` = 五种气体任一越阈），
所以「三台的数字一直在动」和「掩码在动」是两件事。2026-12-09 拿现网 30 天归档实测
`steady`：T1 掩码恒 0、T3 的 `c2h4>50` / 总烃 `≥150` / 油温 `≥85` **全程恒定成立**、
只有 T2 的乙炔跨 `danger=2` 那一下会动一次 —— 于是 `center.alert_events` 整表为空，
中心 SOE 页一片空白。**而且不报错**：页面只说"没有数据"，看不出是真没事件还是链路断了。

`tour` 的三台各演一出（一轮 9 个台阶 × 600 秒 = 90 分钟）：

- **T1 正常** —— 掩码恒 0。演示屏上必须有一台始终安静的，否则没法区分"报警"和背景噪声。
- **T2 局放** —— 乙炔 `0 → 0.15 → 0.5 → 1.5 → 3.0 → 6.0`，把四级阈值**逐级**跨完
  （检出 / 一级 / 二级 / `bit24` 第三级 / `bit25` 第四级），然后一次**标注为检修复原**
  （脱气换油）的归零。氢气刻意停在注意值以下 —— 掩码取五种气体的最高电平，氢气若先跨线，
  乙炔随后跨 0.3 就不再产生新事件，而两条曲线都在动、看不出少了一个。
- **T3 过热 + 一次负荷高峰** —— 烃类全程恒定越一级（`bit1`/`bit3` 常置，演示"常置的位
  不会反复报"），**会动的只有油温** `72 → 97 → 72`。★CLEAR 事件只能由油温产生★：
  气体物理上只会累积，不会自己变少。

两条改场景的约束，改台阶表前先读：

- **跨阈值要单调斜坡，不要在阈值附近来回。** 贴着阈值抖正是去抖层存在的理由
  （T2 的乙炔在 1.58~2.18 之间摆、6 小时 2158 条 SOE），拿它当演示等于把病当功能。
- **台阶必须 > 25 秒**（采集器 5 秒一拍 × `SOE_HOLD_SAMPLES=5`）。短于这个数，
  "退回正常"跨不过去抖窗，**CLEAR 会被静默吃掉**而 SET 一次不少 ——
  那正是去抖的设计意图（误报方向可接受，漏报方向不可接受），但演示会少一半事件。

★时间是压缩的★：一次本应几个月的发展压进 90 分钟，所以气体变化**速率**没有物理意义，
**速率判据会被点亮、复检单会开出来** —— 那是预期行为，不是 bug。

想快点看完一轮：

```bash
IC_DGA_TOUR_STEP_SEC=60 bash scripts/install.sh install_units edge
sudo systemctl restart dga-61850-source        # 9 分钟一轮
```

★场景写在单元模板里，不是靠 `all_demo` 临时 export★ —— 否则单独跑一次
`install_units` 就把场景静默换回去，页面空了也没人报错。拼错场景名时
`install_units` 当场失败（模拟源对不认识的名字返回 2，而单元是 `Restart=always`，
不拦就是无穷重启而 `is-enabled` 看着正常）。

**这套场景到底跨不跨阈值，不靠人读台阶表** —— `edge_datasource/tests/test_demo_scenario.py`
跑**真的模拟源**（`DGA_DUMP_SEC` 只算不发）+ **真的评估器**
（`alert_fixture_dump` → 采集器自己的 `evaluateAlerts`），Python 只做 SOE 去抖那一层。
三样东西一样都不复制，否则就是自己跟自己对账。

### demo_stop 停的比 stack.sh stop 多

多停**两个定时器**（`dga-rate-baseline` / `dga-db-maintenance`）和 docker 容器，
停完还会把 5 个端口扫一遍、说清楚**占用者是不是我们自己的**。

### demo_purge 删什么、不删什么

删：目标库整库 `DROP`、边缘 SQLite 及 WAL、容器与镜像、systemd 单元。
**不删**：源码、编译产物、`/etc/dga` 里的凭据、DI 库本身。
要把库名**打出来**确认，或显式 `DI_YES=1`。

确认**之前**会先把库里的表、引擎、占用、行数列出来。原因：`DROP DATABASE center`
这句话本身不含信息量 —— 看不见里面是三张演示表还是三年归档，而要确认的只是那个名字，
所以库名打对了照样会通过。

## 从零开始：编译 + 安装

每一步都是 `scripts/install.sh` 里的一个函数，各自幂等，`bash scripts/install.sh list`
列出全部。最短路径：

```bash
bash scripts/install.sh deps_system        # 系统包
bash scripts/install.sh deps_python        # numpy/pandas/flask/paho-mqtt（★不含 torch★）
bash scripts/install.sh build_collector    # 采集器 + 边缘 Web，全静态，约 20~25 分钟
bash scripts/install.sh build_datasource   # 61850 模拟数据源（★独立一步，最容易漏★）
bash scripts/install.sh setup_run          # 运行目录 + stack.json 的四处绝对路径
bash scripts/install.sh install_units      # 渲染 systemd 模板并安装
bash scripts/install.sh enable_units       # enable --now
```

边缘机可以直接 `bash scripts/install.sh all_edge` 一把过（★不含 north 结论上送★，
要送中心得另跑 `install_units north`）；中心机是 `all_center`。
完整步骤、离线编译、排障见 **[BUILD_AND_RUN.md](BUILD_AND_RUN.md)**。

> **★编译产物和源码是两棵树★** 源码在 `/projects/91/transformer/algorithm/`，
> 产物/运行目录在 `/projects/91_transformer_algorithm/`（`IC_OUT` 可覆盖）。
> 两棵树混起来是本项目最常见的踩坑方式 —— 表现是 `status` 认的是新路径、
> `test` 跑的还是旧路径的二进制。

## 页面

| 地址 | 是什么 |
|---|---|
| http://127.0.0.1:15680/ | 边缘 HMI（基础版，由 `edge_web_server` 监听，★采集器 0 个监听端口★） |
| http://127.0.0.1:15681/ | 边缘高级版（竖屏，Vue3 + Flask） |
| http://127.0.0.1:15690/ | 中心看板（★只读★） |

★**这三个页面都没有鉴权**★，当前只在内网监听，不要直接映射到公网。

## 凭据

**仓库里一个口令都没有**，13 个 systemd 单元模板里连占位符都没有。中心侧
DI 库凭据放在 `/etc/dga/center-{sink,web}.env`，各自 `chmod 600`：

```bash
bash scripts/install.sh install_credentials
```

★**一个服务一个文件，绝不合并**★ —— systemd 的 `EnvironmentFile` 里后写的同名变量
会覆盖先写的，合并就等于把只读账号悄悄提权成读写账号。

手工跑脚本或测试时，口令从环境变量来：

```bash
export DI_PASSWORD=…        # center_web / 测试用（只读账号）
export IC_DI_PASSWORD=…     # stack.sh 查中心库用
export DI_ADMIN_PASSWORD=…  # 建表建账号用（管理员，只有装机时要）
```

★**没配的时候是明说「未配置」，不是静默返回空**★：`stack.sh status` 会把中心库那几行
打成黄字「未配置 IC_DI_PASSWORD」，`soe_debounce_check` 会 `exit 2` 并写明
「这是没跑，不是通过」。理由是「行数确实没涨」和「根本没查成」在屏幕上长得一模一样，
而那正是这个项目最怕的一类漏报。

---

## 文档索引

上面的「快速开始」只够把系统跑起来。往下每一块各有专文：

| 文档 | 讲什么 | 什么时候看 |
|---|---|---|
| **[BUILD_AND_RUN.md](BUILD_AND_RUN.md)** | 编译、启动顺序、端口、打实施包、排障 | 快速开始不够用时 |
| **[FILES.md](FILES.md)** | **全系统每个目录/文件是干什么的** + 数据流 + 改动铁律 | 第一次接手、找不到某个功能在哪 |
| **[DIAGNOSIS.md](DIAGNOSIS.md)** | ★诊断逻辑总说明★：五层各判什么、判不出来时说什么、**哪些标定过哪些没有**、改一个数会牵动什么 | 想知道系统到底怎么下结论 |
| **[ALGORITHM.md](ALGORITHM.md)** | **诊断怎么判**：召回优先闸门 / 趋势判别 / 三比值 / D-S，含★哪些已验证哪些是占位★ | 要改诊断逻辑或标定参数 |
| **[ALERT_CODES.md](ALERT_CODES.md)** | 装置级**报警**双掩码位定义（边↔中心契约）、SOE 事件解码 | 做中心消费端、查报警含义 |
| **[edge_web/README.md](edge_web/README.md)** | 边缘 Web **独立进程**：为什么拆、快照/套接字两条通道、依赖方向、排障 | 改界面、查"采集器未运行"、改进程拓扑 |
| **[center_sink/README.md](center_sink/README.md)** | 中心侧消费入库（MQTT → DI 库）联调与生产化 | 搭中心侧 |
| **[center_web/README.md](center_web/README.md)** | 中心侧看板（Vue3+Element Plus）：一页一后端的结构、三条硬约束、OpenBridge 四主题、前端选型论证 | 改中心页面、加中心查询 |
| **[adv_edge_web/README.md](adv_edge_web/README.md)** | 边缘"高级版"（Vue3+Flask，:15681）：与基础版的分工、数据源选型、与 center_web 的三处差异 | 改边缘高级版 |
| **[adv_edge_web/UI_REFERENCE.md](adv_edge_web/UI_REFERENCE.md)** | 高级版参照的现场界面：页面清单、**数据缺口表**、竖屏约束、局放/振动存储设计、加标量点的 8 步清单 | 做边缘高级版页面、加新测点 |
| **[TODO.md](TODO.md)** | 待办 + **已完成项的决策记录与踩过的坑** | 想知道某处为什么是这样 |

> ★**报警**（装置级越限，`stack.json` 的 `alert_limits`）与**诊断**（IEC 60599 三比值，
> `config/dga_params.json`）是两回事，别混——见 ALGORITHM.md 第 10 节。

## 仓库结构

```
本仓库已按边缘/中心拆分
├── edge_datasource/    数据模拟（61850 模拟源）
├── edge_collector/     采集服务（C++）
├── edge_web/           边缘页面
├── edge_diagnose/      边缘诊断（召回优先闸门，只需 numpy）
├── center_sink/        中心接收（MQTT broker + 入库桥）
├── center_diagnose/    中心诊断（本文档这些融合算法，需 torch 栈）
├── center_web/         中心页面（Vue3+Element Plus，只读看板）
├── adv_edge_web/       边缘高级版页面（Vue3+ElementPlus+Flask，:15681）
├── shared/             两侧共用代码 ★不能有第二份★
└── config/             可调参数 dga_params.json
```

## 目录结构

```
config/dga_params.json       # ★所有可调数值★ 改它不用动代码
shared/                      # 两侧共用
├── iec60599_table.py        #   三比值查表逻辑（数值已外置）
├── ds_evidence.py           #   算法1：D-S证据理论
├── history_discriminator.py #   长周期趋势判别
└── params.py                #   参数唯一读取入口
center_diagnose/models/
├── bayesian_network.py      # 算法2：贝叶斯网络
├── transformer_model.py     # 算法3：时序Transformer
├── gnn_model.py             # 算法4：图神经网络
└── fusion.py                # 算法5：两级融合总入口
edge_diagnose/
├── models/recall_first_triage.py   # 召回优先快照闸门（边缘实际跑的）
├── models/recall_first_scheme.py
└── pipeline/{storage,service,snapshot_runner,diagnosis_main}.py
```

---

# 任务2.2 多源信息融合诊断模型（中心侧，★尚未接线★）

以下是课题2任务2.2（D-S证据理论 / 贝叶斯网络 / Transformer / GNN 两级融合）的
可运行代码骨架，**不是最终产品代码，也还没有接进上面那条在跑的链路**。核心设计
目标：把所有需要专家知识或实测数据标定的部分都做成显式参数，结构和接口先跑通，
具体数值后续补。

## 安装（★只有中心侧要装★）

```bash
pip install -r center_diagnose/requirements.txt --break-system-packages
```

> **边缘端不要装这个。** `requirements.txt` 里的 torch / torch-geometric / pgmpy
> 约 2 GB，是**中心侧**融合模型（本文档这些算法）才用的。边缘端只跑快照闸门
> （`edge_diagnose/models/recall_first_triage.py`，纯标准库），实际只需要 `numpy`——导入链上
> 用得到，判别逻辑本身一行都不用。详见 BUILD_AND_RUN.md §2.3。

## 快速验证：五个模块单独跑

`config/dga_params.json` 里的阈值/判据表已经填入
**演示用途的demo数值**（详见文件内注释），可以直接跑通端到端流程。
前两个不依赖 IEC 60599 判据表（只验网络结构写没写错），后三个要先填好判据表：

```bash
python -m center_diagnose.models.transformer_model
python -m center_diagnose.models.gnn_model
python -m shared.ds_evidence
python -m center_diagnose.models.bayesian_network
python -m center_diagnose.models.fusion
```

**完整端到端联调测试**（使用清华大学等机构开源的ETDataset真实数据 + demo构造的
故障案例，7个测试用例，含判断逻辑）：

```bash
python center_diagnose/tests/test_pipeline.py
```

测试结果与发现的问题详见配套文档《任务2.2_端到端联调测试记录.docx》，
里面如实记录了当前demo数值下测试出的问题（如证据框架不一致导致的高冲突、
部分BPA先验数值需要用真实数据重新标定等），正式上线前请先处理这些问题。

## 需要你补全/校准的部分（按优先级排序）

1. **`config/dga_params.json`**（数值已从代码外置，改配置即可，不用动代码）
   - `iec60599.fault_rules`：当前是demo阈值，参考公开DGA文献常见区间填写，
     请对照 IEC 60599 / DL/T 722 标准原文核实每一档的具体边界数值
   - 判据表：`fault_rules` 有 **6 条**判据（PD/D1/D2/T1/T2/T3）＝ **IEC 60599 Table 1 的全部**。
     ★不要再按"27 格只填了 6 格、还差 21 格"去理解★（旧文档的错误说法，已订正）：
     IEC 60599 Table 1 **本来就只有 6 个故障案例**（PD/D1/D2/T1/T2/T3），六条已全部实现，
     不存在"还有 21 格没填"。"27 格"来自**另一种表示法**——旧 IEC 599 / GB-T 7252 那种把每个
     比值量化成编码 0/1/2 的写法，3×3×3=27 个编码组合；标准在那张编码表里也**只给其中一部分
     指定了故障类型，其余是有意留空的**（＝"比值法不作判断"），不是等人去填的空格。
     `iec60599_table.py` 的文件头其实早就写明了这一点：判据含 NS 通配符，"因此没有沿用简单的
     3x3x3 网格查表"。
     比值不命中任何判据 → 返回 `None`（＝"比值法没给出倾向性结论"，**不是"确认正常"**）。
     实测 2321 条真实数据 **29.1% 落在 None**，这是比值法自身的覆盖上限，不是配置缺项。
   - `iec60599.fault_code_to_bpa`：故障编码到D-S证据理论初始信任度分配，当前是占位数值，
     测试记录里已发现这部分数值与其他证据源框架不一致导致冲突偏高，
     建议结合公司历史故障案例数据统计重新校准，而不是直接使用

2. **`config/dga_params.json` 的 `ds_evidence` 段**（代码在 `shared/ds_evidence.py`）
   - `CURRENT_JUMP_THRESHOLD` / `TEMP_TREND_THRESHOLD`：接地电流突变、油温趋势的
     判定阈值，建议直接对接任务2.1里已经做好的突变检测（CUSUM/Z-score）输出，
     而不是重新定义一套独立阈值

3. **`center_diagnose/models/bayesian_network.py`**
   - `NETWORK_EDGES`：网络因果结构，当前是一个"能跑通"的最小示例，需要对照
     标准里的因果链条重新确认
   - `CPD_TABLES`：各节点条件概率表，当前是占位数值，需要用历史数据统计或
     专家经验重新标定；样本量足够后也可以用 `pgmpy.estimators` 做参数学习

4. **`center_diagnose/models/gnn_model.py`**
   - `NODE_NAMES` / `EDGE_LIST`：图结构，必须依据任务2.1"多参量关联分析"的
     实际结论来确定边关系，不能保留示例里的图结构

5. **`center_diagnose/models/transformer_model.py`** / **`gnn_model.py`**
   - `TransformerConfig` / `GNNConfig` 里的超参数（窗口长度、特征通道数、
     类别数等），需要和实际接入的数据规模、故障标签体系对齐


## 关于模型权重

`center_diagnose/models/fusion.py` 里 `FusionPipeline.__init__` 目前只是构建了网络结构、随机初始化权重，
**没有加载任何训练好的参数**。Transformer 和 GNN 需要你用实际（或先用示范工程
之外的公开数据集预训练）标注数据训练后，把权重加载进去，对应代码里标了
`TODO: 加载训练好的权重` 的位置。

## 与可研报告技术附件的对应关系

本代码包里的五个模块，逐一对应此前技术附件里的"算法1～算法5"伪代码。
如果评审需要展示算法逻辑，用附件里的伪代码/流程图；如果需要实际验证或
开始训练，用这个代码包。
