# center_web — 中心侧 Web（只读）

数千台变压器的集中看板：**总览 / 报警事件 / 复检工单**。
端口 `15690`，服务 `center-web.service`。

```
ClickHouse(center.*) ──SELECT──▶ common/db.py ──▶ api/<页面>.py ──▶ app.py(Flask)
      ▲                            只读账号 center_web              │
      └── center_sink 消费端写入（本服务不参与写）                    ▼
                                                    frontend/dist（Vue 构建产物）
```

---

## 一、结构：★一页一个后端文件★

```
common/                 全局层（页面共用，不含任何页面 SQL）
  db.py         89 行   run() / QueryError / clamp；★三条硬规矩写在这里★
  scope.py      27 行   scope_company()：没有作用域直接 400
  route.py      34 行   @api：QueryError→503，ValueError→400
api/                    ★一页一个文件，pkgutil 自动发现并注册★
  overview.py  110 行   ↔ frontend/src/pages/index.vue         总览
  alerts.py     82 行   ↔ frontend/src/pages/alerts/index.vue  报警事件
  reviews.py    46 行   ↔ frontend/src/pages/reviews/index.vue 复检工单
  transformer.py 89 行  ↔ 单台详情/趋势（下钻与弹窗，无独立页面）
  meta.py       32 行   ↔ 全局：健康检查、公司列表
app.py         122 行   注册蓝图 + 托管静态。★不含任何 SQL★
contract.py    106 行   ★API 字段契约，唯一真源★
gen_types.py    90 行   由契约生成前端 types.gen.ts
frontend/               Vue 3 + Element Plus + TypeScript（构建产物 dist/ 520K）
```

**加一个页面**＝加 `api/<名字>.py`（导出 `bp`）＋ `frontend/src/pages/<名字>/index.vue`
＋ `router.ts` 的 `NAV` 加一行。**`app.py` 不用改。**

注册表是 `pkgutil` 自动扫的，★不要改成手工维护的列表★——
手工表漏一行的表现是"某个页面 404"而不是启动报错，很容易漏掉。

### 作用域的两个合法例外

`api/transformer.py` 与 `api/meta.py` **不经过 `scope_company()`**：
前者的作用域在 URL 路径里（`/api/transformer/<company>/<station>/<transformer>`），
后者是公司列表本身（就是用来选作用域的）。**只有这两个，别再加第三个。**

---

## 二、三条硬约束（改任何 SQL 前先读，`common/db.py` 里也有一份）

### 1. ★总览一律走"当前状态表"，绝不扫历史表★

`center.current_state` / `center.current_diagnosis` 是 `ReplacingMergeTree`，
`ORDER BY (company_id, station_id, transformer_id)` —— **主键里没有 ts**，
所以每台变压器最终只塌缩成一行。总览读取的行数 = **台数**，与历史长度无关。

实测对比（3 台 / 27 万行历史）：

| 查询 | 读取行数 | 耗时 |
|---|---|---|
| 走 `current_state` | 3 行 / 146 B | 3 ms |
| 同样的查询走 `readings` | 273,005 行 / 9.6 MiB | 164 ms |

后者随历史线性变慢；★而这在 3 台上完全看不出来★——功能测试全绿，到现场才炸。
**判据：任何查询的读取行数应随"台数"增长，而不是随"历史长度"增长。**

### 2. ★每条查询都带 company 作用域★

哪怕现在只有一家公司。日后加鉴权时只要把 `common/scope.py` 改成"从会话取"，
所有 SQL 一行都不用动；反过来等有了鉴权再回头补，就得逐条查询加 `WHERE` —— **必漏**。

两道防线：

* **后端**：没有作用域直接 **400**，不是"默认不过滤"。跨公司查询必须显式
  `CENTER_ALLOW_ALL_COMPANIES=1`。
  （早期版本缺省返回 `None` = 不过滤，前端又从不带 `company`，
  结果这条为鉴权铺的路**在生产路径上一次都没被走到过**。）
* **前端**：`lib/api.ts` 的 `api()` 是唯一取数出口，自动拼作用域；
  `render_check [D]` 断言每个 `/api` 调用都带 `company=`。

### 3. ★不按 `run_ts` / `event_ts` / `edge_id` 排序过滤★

`run_ts`、`event_ts` 是**边缘 Python 写的本地时间字符串**，跨时区/跨边缘不可比。
`edge_id` 是**每个边缘各自的自增序列**——单边缘时它碰巧像 recency，多边缘时
边缘 A 的 #100 与边缘 B 的 #100 毫无时间关系，"最近的未关工单"第一页就是错的，
**而复检工单正是漏报的最后一道兜底**。

可比的时间列只有 `DateTime64(3,'UTC')` 的 `ts` / `ingest_ts`。
工单排序用 `max(review_event.ingest_ts)`。

---

## 三、契约层：类型防不住的那一半

迁移期踩到一个 bug：`/api/stations` 返回 `warn_only`，前端写成 `warn`，
页面**静默显示 `—`**。当时前端是 TypeScript ——**TypeScript 没抓到**，
因为手写 `interface` 只是"我以为后端长这样"的声明，JSON 是运行时的。

所以字段名有**一个**真源，两侧都从它派生：

```
contract.py ──(test/contract_check.py)──▶ 校验真实 API 确实返回这些字段
            └─(gen_types.py)───────────▶ 生成 frontend/src/lib/types.gen.ts
```

★前端不许手写字段名★。改后端字段 → 改 `contract.py` → 重新生成 → 前端编译不过。

`contract_check` 第一次跑就抓到 `/api/history` **漏查了 `oil_level`**
（油位有独立报警位 bit 9，却出不了趋势），已补。

---

## 四、前端

Vue 3（`<script setup>` + TS）+ Element Plus，Vite 构建静态产物，Flask 托管。
**运行时不需要 Node**，Node 只在构建时用。

```
frontend/src/
  lib/types.gen.ts   ★自动生成，不要手改★
  lib/api.ts         ★所有取数唯一出口★：强制带作用域 + 错误显形
  lib/display.ts     ★召回红线★：无结论→"暂无结论"、alarm 优先、缺失→"—"
  lib/theme.ts       四主题切换
  theme.css          OpenBridge 6.1 令牌 + Element Plus 变量映射
  router.ts          ★文件路由★：import.meta.glob 扫 pages/**/index.vue
  App.vue            侧栏外壳（数十个页面时顶部标签排不下）
  pages/<名字>/index.vue
```

### 四主题（OpenBridge 6.1）

色值取自官方包 `@oicl/openbridge-webcomponents@1.0.1` 的
`src/palettes/variables.css`，**不是手调的**：

| | day | bright | dusk | night |
|---|---|---|---|---|
| 页面底 | `#F7F7F7` | `#FCFCFC` | `#1F1F1F` | `#000000` |
| 主文字 | `#1F1F1F` | `#1A1A1A` | `#E9E9E9` | `#EAA75E` |
| 告警/注意/正常 | `#E30019`/`#FFDB42`/`#008300` | `#EB0014`/`#FFDB42`/`#068306` | `#E1000E`/`#FFCC16`/`#198100` | `#E90F20`/`#897300`/`#008800` |

★`night` 是夜航模式，不是"暗色皮肤"★：纯黑底 + 琥珀前景是为保护暗适应视力，
该模式下**不得出现亮蓝/亮白**——这是安全要求，不是审美偏好。

### ★Element Plus 令牌必须挂在 `:root[data-theme]` 上★

写在 `:root`（特异度 0,1,0）会被 Element Plus 自己的 `html.dark`（0,1,1）盖掉。
症状极隐蔽：页面看着没错，但 `el-tag` 用的是 EP 自带的 `#e6a23c` 而不是我们的告警色。
`:root[data-theme=...]` 是 (0,2,0)，能稳定压过。

### 已知缺口：`el-table` 的行类型

Element Plus 的表格**没有对行类型做泛型化**，插槽里 `row` 恒为 `DefaultRow`。
页面里用 `asTx(row)` 这类显式收窄函数把类型接回来——显式一次转换，好过整片 `any`。

### 加载表现（实测）

| 场景 | 请求数 | 传输量 |
|---|---|---|
| 首次访问 | 12 | 37 KB（gzip 后） |
| 客户端导航到另一页 | 1 | 0.4 KB（只有那页的分片） |
| 再次访问 | 1（只有 HTML） | 其余全部命中 immutable 缓存 |

**gzip 与缓存头都在 `app.py` 里，与前端框架无关，换任何框架都要做。**
坑：`send_from_directory` 返回的响应是 `direct_passthrough=True`，
不先关掉直通，`after_request` 里的压缩会**静默失效**——表现是一切正常、
只是每次多传 60 KB，没有任何报错。

---

## 五、为什么不是 Grafana / httplib / SSE

* **不用 Grafana**（用户明确否掉）：后期页面 style 统一麻烦，
  数千台的三级下钻 + 工单列表正是它最别扭的地方。
* **不用 httplib**：那是边缘的选择，前提是"单静态二进制、无运行时依赖"。
  中心没有这个约束，却有边缘没有的需求（多用户、鉴权、按公司隔离、并发分析查询）。
  且其 thread-per-SSE-connection 模型已让我们付过一次 502 的代价。
* **不用 SSE**：★与边缘侧正好相反，别照搬★。边缘是少量设备全量推送；
  中心是数千台 → **轮询聚合**（10 s）。只有下钻到单台才谈实时。

### 前端选型的过程（免得重复讨论）

Alpine → 组件复用与类型检查都撑不住"数十个页面"；
SvelteKit 原型做过并实测（37 KB 首屏、代码最少），但被 advisor 否掉：
**内网管理台的包体大小最不值钱，而组件库深度与交接面最值钱**；
Svelte 4→5 刚推倒重写过反应式模型，对以年计、1~2 人维护的项目是风险。
最终选 Vue 3 + Element Plus：SFC 单文件、`v-if/v-for` 与 Alpine 同源心智模型、
国内 B 端生态最厚、接手面最宽。详细论证见 `TODO.md`。

---

## 六、故障要看得见

`common/route.py` 的 `@api` 在 ClickHouse 出问题时返回 **503**，
**绝不返回空数据装作正常**——空数据和"查不到"在界面上长得一样，含义天差地别。

无诊断结论时显示**"暂无结论"**，★绝不显示"正常"★（没判过 ≠ 判过且正常）。
单台详情的合并规则照搬边缘：**未关闭的复检工单优先于最新诊断结论**。

报警事件的时间窗被后端收窄时（不下钻单台上限 72 h），
界面必须回显**实际生效**的窗口并弹提示——用户选"近 7 天"却只查了 3 天而界面
仍写着 7 天，这个谎恰好谎在 SOE 这条漏报兜底链路上。

以上每一条都有 `test/render_check.js` 的断言守着（[A]–[G]）。

---

## 七、运行与测试

```bash
systemctl status center-web
journalctl -u center-web -f

# 改前端后必须重新构建（★这一步不能忘，Flask 伺服的是 dist/★）
cd center_web/frontend && npm run build

# 改了 contract.py 之后重新生成前端类型
python3 center_web/gen_types.py

# 测试（也可直接 ./scripts/stack.sh test 一起跑）
python3 center_web/test/contract_check.py     # 字段契约 + 作用域 400
cd center_web/test && npm test                # 渲染回归（Playwright）
```

`render_check` 用 **Playwright 自带的 chromium**（`~/.cache/ms-playwright/`）。
★不能用 jsdom★：现代构建产出 ESM 模块脚本，jsdom 不执行 `type="module"`。
★也不要用系统 Chrome★：本机 headless 截图会协议报错。

数据库账号是**只读**的 `center_web`：仅 `GRANT SELECT ON center.*`，
无 INSERT / 无 DDL（实测 `INSERT` 与 `DROP` 均被 `Code: 497` 拒绝）。
密码在 `/etc/systemd/system/center-web.service`（`chmod 600`）。

### ⚠️ 生产化缺口

跑的是 **Flask 自带开发服务器**（本机无 gunicorn/waitress），且**无登录**。
换 WSGI 服务器应与 **TLS + 鉴权**一起做，见 `TODO.md`。

---

## 八、唯一随历史增长的查询：报警事件 SOE

`api/alerts.py` 已从"扫全表"改成"按时间窗扫"，但仍与**台数**成正比 ——
这是本模块唯一不满足"读取行数 = 台数"的查询。按 demo 速率（17,284 行/台/天）外推：

| 场景 | 读取行数 | 预计耗时 |
|---|---|---|
| 3 台 / 24h | 11 万 | 68 ms |
| **3000 台 / 24h** | **约 5,200 万** | **约 30 s** ❌ |

**触发线：台数 × 单台日行数 × 窗口小时 / 24 超过约 1000 万行**，
就必须改成**入库时物化** `center.alert_soe`。届时的坑（消费端重启的 prev 播种、
RESUME 重放乱序）见 `TODO.md`「报警事件 SOE 物化」。
★注意这条触发线说的是**读取行数**，与下面的去抖无关★ ——
去抖压的是**产出的事件条数**，扫的行数一行没少。

### 复位保持（去抖）—— `SOE_HOLD_SAMPLES = 5`

报警链路里没有滞回/死区这一层，任何**稳态贴着某一级阈值**的量都会每拍翻一次
（实测 T2 乙炔在 1.58~2.18 摆而 `danger=2` 正落中间，6 小时 2159 条事件）。
所以 diff 的不是原始掩码，而是**最近 N 拍的按位或**：

- **置位当拍立即透出** —— ★延迟任何一次进入报警都是漏报方向，一拍都不等★；
- **复位要连续 N 拍都不再置位**才认账。

按"拍"不按"秒"是有意的：真机色谱可能一小时一拍，"5 分钟"在那种节奏下等于不过滤。

★同一份逻辑在 `center_sink/clickhouse/schema.sql` 的 `alert_events` 视图里还有一份★
（视图挡谓词下推，页面不能直接用它）。两处必须一起改，
由 `test/soe_debounce_check.py` 在一次性数据库上逐行对账。

去抖之后**"近 24 小时没有事件"是常态**，页面因此有显式空态
（`data-testid="alert-empty"`）并把去抖规则写在上面 ——
不写的话，一次被压掉的抖动会被值班员当成系统漏了事件。
