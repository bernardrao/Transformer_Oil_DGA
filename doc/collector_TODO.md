# TODO / 待办

> v1.4.0 四项功能 2026-06-02 全部交付；v1.5.0 优化项 2026-06-03 完成，详见下方。

## v1.5.0 优化（2026-06-03）✅

| 项目 | 说明 |
|------|------|
| **SSE 实时推送** | `GET /api/stream` chunked EventStream；`updatePoints()` 通过 `push_cv_` 唤醒 SSE 线程；前端 `EventSource` 替换 `setInterval` |
| **SQLite 批量写入** | 内存缓冲区积攒 16 条或 2s 超时后 `BEGIN…COMMIT` 一次提交，I/O 减少 10x；析构时 `flush()` 确保数据不丢 |
| **前端浅色主题** | CSS 变量作用域覆盖：`.content-wrapper` 用浅色变量，sidebar / header 保持深色 |
| **glibc 2.31 兼容** | `src/compat.c` 提供 `strlcpy`、`__isoc23_strtol/ul/ll/ull`，Ubuntu 20 可直接编译 |
| **Web 服务稳健** | `keep_alive_timeout=1s`、`/api/all` 合并端点、favicon 204、`fetchJ` 5s AbortController、`_refreshing` 防重入 |

---

> 原始规划记录于 2026-06-02。

## 1. httplib 加入 HTTPS 支持 ✅ 已完成（2026-06-02）

> OpenSSL 1.1.1w 静态编译进 `third_party/install/openssl`（bootstrap 步骤 11），
> 保持零运行时依赖/全静态。CMake 开 `CPPHTTPLIB_OPENSSL_SUPPORT=1`，链接顺序 ssl→crypto→dl。
> 配置 `web.tls_enabled/tls_cert/tls_key`；自签证书 `bash scripts/gen_cert.sh`。
> 运行时 HTTP/HTTPS 可切换，证书无效自动回退明文 HTTP（is_valid 检查）。
> 坑：paho 自带 SHA1 与 OpenSSL 冲突 → bootstrap 用 objcopy 重命名 paho 的 SHA1 符号。
> 已验证：TLS 关→HTTP / TLS 开→HTTPS / 坏证书→回退。下为原始记录：


为内置 Web 服务（cpp-httplib）增加 HTTPS/TLS。

**背景约束**：当前全项目刻意 NO-SSL —— httplib 锁 v0.12.6（v0.13+ 需 OpenSSL 3，
Ubuntu 18 仅 1.1.1），CMakeLists 里**不定义** `CPPHTTPLIB_OPENSSL_SUPPORT`（定义为 0 也会触发
`#ifdef` 引入 openssl/zlib，见注释）。加 HTTPS 需：
- 定义 `CPPHTTPLIB_OPENSSL_SUPPORT`（非 0），链接 OpenSSL 1.1.1（系统自带或静态编入 third_party）
- 提供证书/私钥配置项（self-signed 或用户提供）
- 评估是否影响"零运行时依赖、全静态链接"的目标

## 2. Debug 模式（方便调试前端）✅ 已完成（2026-06-02）

> 开启方式：命令行 `--debug` 或 `config.web.debug=true`。
> 开启后 WebServer 用 httplib `set_mount_point` 从磁盘 `web/` 目录实时伺服，改完刷新即可，
> 无需重新编译；release 仍用编译内嵌字节数组。默认根目录由 CMake 注入 `IC_WEB_SOURCE_DIR`
> （源码 web/ 绝对路径），可用 `web.debug_root` 覆盖。已 docker 验证两模式行为。下为原始记录：


加一个调试开关，便于改前端时免重新编译。

**背景**：当前 `web/{index.html,assets/*}` 在编译时由 `scripts/gen_web.py` 打包进
`web_assets_gen.h`（字节数组），改前端要重新 `make`。
**思路**：debug 模式下 WebServer 直接从磁盘 `web/` 目录读取并伺服（`svr_->set_mount_point`
或运行时读文件），改完刷新即可；release 仍用编译内嵌。开关可走配置项或命令行 `--debug`。

## 3. 配置页面 + AdminLTE 风格 UI ✅ 已完成（2026-06-02）

> 前端完整重构为 AdminLTE 风格（深色主题）三栏 SPA：实时监控 / 配置管理 / 系统日志。
> 配置管理页支持 MQTT / Web / 缓存 / 日志四项基础设置 CRUD，以及设备完整 CRUD（含全部六种协议
> 的参数表单和采集点管理；DLT645/698 电表用 accordion 两级结构）。
> 后端新增 `GET /api/config/full`（返回完整 AppConfig JSON）和 `POST /api/config/full`
> （接收完整 JSON，校验后保存至 config.json 并更新 SharedState）。
> 存储仍为 JSON（"考虑 SQLite"的描述是可选项，现有 data_cache.db 已使用 SQLite；
> 配置 CRUD 完整落地，SQLite 迁移可后续独立进行）。
> 已编译验证：无警告无错误。下为原始需求记录：

Web UI 增加配置编辑页面（增删设备/点表等），配置存储考虑从 JSON 迁移到 SQLite。

**背景**：当前配置为 `config.json`（`devices[]` 结构，`config.cpp` 解析/保存，
Web 仅支持热更新 topic/qos/poll_interval 几项）。
**思路**：
- 前端配置页：完整 CRUD（设备、协议参数、点表）
- 后端：SQLite 存配置，替代/兼容 JSON；需引入 sqlite3（third_party 静态库）
- 注意与现有 `loadConfig/saveConfig`、热更新机制的衔接

## 4. 本地缓存 1 天数据 + 断点续传 ✅ 已完成（2026-06-02）

> 实现见 `src/data_cache.cpp`（SQLite 时序缓存）+ `src/mqtt_publisher.cpp`（缓存写入/订阅/回放线程）。
> 配置 `cache` 段；指令主题 `{prefix}/cmd/replay`，历史主题 `{prefix}/history`。
> 三种续传模式（普通续传从持久化断点 / `since` 游标 / `start,end` 时间段）均经 docker 验证，
> 含断 broker 离线缓存 + 重连重订阅 + 中断保存断点。下方为原始需求记录：


本地缓存最近 1 天的采集数据；该缓存数据走**另一个 MQTT 主题**，收到指令后陆续补传
（实现断点续传 / store-and-forward）。

**背景**：当前 `MqttPublisher` 实时发布到 `{prefix}/{device}/{point}` 与 `/batch`，
断线期间数据丢失（仅靠 paho 自动重连，无补传）。
**思路**：
- 本地持久化最近 1 天数据（SQLite 时序表 / 环形文件），按时间索引
- 正常实时主题不变；新增"历史补传"主题（如 `{prefix}/history`）
- 订阅一个指令主题，收到请求（含时间范围/断点位置）后，从缓存按序、限速补发
- 关注：磁盘占用上限、补传不阻塞实时采集（独立线程）、QoS/确认机制
