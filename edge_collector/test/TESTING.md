# 测试指南

六协议端到端测试环境（v1.5.0）：**采集器跑宿主机**，MQTT broker 与 Modbus / IEC104 / OPC-UA / DLT645 / DLT698
模拟器跑 **Docker**，IEC61850 测试服务端用 libiec61850 自带 example 在**宿主机本地**起。

> 设计目的：模拟器隔离在容器内，不污染主环境；采集器用已编译的二进制连接发布端口。

---

## 快速开始

```bash
# 一键：编译 + 起模拟器 + 跑采集器
bash test/run_test.sh all

# 或分步：
bash test/run_test.sh build    # 编译采集器 + IEC61850 服务端
bash test/run_test.sh up       # 起 docker 模拟器 + IEC61850 服务端
bash test/run_test.sh run      # 前台跑采集器（Ctrl-C 停）
bash test/run_test.sh sub      # 另开终端，订阅 MQTT 看实时数据
bash test/run_test.sh down     # 收尾，停全部
```

**前置条件**：已运行过 `scripts/bootstrap.sh`，安装了 `docker`，有 `gcc-9` / `g++-9`。

浏览器打开 **http://127.0.0.1:15680** 看 Web 管理界面（6 个设备实时数据）。

---

## 手动命令（脚本背后做的事）

```bash
# 1. 编译采集器
mkdir -p build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_C_COMPILER=gcc-9 -DCMAKE_CXX_COMPILER=g++-9 \
    -DTHIRD_PARTY_DIR=../third_party
make -j$(nproc)
cd ..

# 2. 编译 IEC61850 测试服务端
bash test/iec61850_server/build.sh

# 3. 起 MQTT broker + 协议模拟器（Docker）
cd test/docker && docker compose up -d --build   # 老版本用 docker-compose
cd ../..

# 4. 起 IEC61850 服务端（非特权端口 15637；102 需 root）
./test/iec61850_server/iec61850_server 15637 &

# 5. 跑采集器
./build/industrial_collector test/docker/config.docker.json

# 6. 另开终端验证 MQTT
docker exec ic_mqtt mosquitto_sub -t 'test/docker/#' -v

# 7. 收尾
cd test/docker && docker compose down
pkill -f "iec61850_server 15637"
```

---

## 端口配置 —— 在哪里改 ⚠️

端口分散在 **3~4 个文件**，改端口必须同步，否则采集器连不上（典型报错 `Connection refused`）。

### 当前端口分配（宿主机 127.0.0.1）

| 服务 | 宿主端口 | 容器内端口 | 用途 |
|------|---------|-----------|------|
| MQTT broker | 15631 | 1883 | 采集器发布 |
| Modbus | 15632 | 1502 | |
| IEC104 | 15633 | 2404 | |
| OPC UA | 15634 | 15634 | 内外同端口（见下注） |
| DLT645 网关 | 15635 | 20108 | |
| DLT698 网关 | 15636 | 20109 | |
| IEC61850 服务端 | 15637 | —（宿主直跑） | |
| Web 管理界面 | 15680 | —（采集器内置） | 浏览器访问 |

### 要改端口时，改这些位置

**1. `test/docker/docker-compose.yml`** —— 宿主↔容器端口映射
```yaml
ports:
  - "127.0.0.1:15631:1883"     # 宿主端口:容器端口，改冒号左边
  - "127.0.0.1:15632:1502"
  ...
```

**2. `test/docker/config.docker.json`** —— 采集器连接的目标（必须 = compose 宿主端口）
```jsonc
"mqtt":     { "port": 15631 }
"modbus":   { "port": 15632 }            // host 均为 127.0.0.1
"iec104":   { "port": 15633 }
"opcua":    { "endpoint_url": "opc.tcp://127.0.0.1:15634/..." }
"iec61850": { "port": 15637 }
"dlt645":   { "tcp_port": 15635 }        // ★ 易漏！不是 port 而是 tcp_port
"dlt698":   { "tcp_port": 15636 }        // ★ 易漏！
"web":      { "port": 15680 }
```
> 踩坑提醒：DLT 的字段名是 **`tcp_port`** 不是 `port`，remap 端口时最易漏改。

**3. `test/docker/simulators/opcua_sim.py`** —— OPC UA 特殊处理
```python
server.set_endpoint("opc.tcp://0.0.0.0:15634/freeopcua/server/")
```
OPC UA 的 `GetEndpoints` 会把"宣告端口"返回给客户端用于重连，所以**容器内外端口必须一致**
（compose 里映射成 `15634:15634`）。改 OPC UA 端口要同时改 `opcua_sim.py`、
`docker-compose.yml`、`config.docker.json` 三处。

**4. IEC61850 服务端端口** —— 启动参数 + config
```bash
./test/iec61850_server/iec61850_server <端口>   # 脚本中默认 15637
```
对应 `config.docker.json` 的 `iec61850.port` 及 `run_test.sh` 顶部的 `IED_PORT`。

**5. Web 端口** —— 仅在 `config.docker.json` 的 `web.port`（采集器内置，无需 docker 映射）。

---

## 各功能验证

### 1. 六协议实时采集

采集器运行后，观察 Web 监控页数据点颜色（绿=GOOD）或 MQTT 订阅输出。

| 设备 | 点 | 预期值 |
|------|-----|--------|
| modbus_sim | temperature / pressure / pump_speed | 25.5℃ / 1.23MPa / 1450rpm |
| iec104_sim | grid_voltage / grid_current | ~220V / ~15A |
| iec61850_srv | analog_in_1 / analog_in_2 | 正弦波 [-1, 1] |
| opcua_sim | temperature / motor_speed | ~25℃ / 1450rpm |
| dlt645_gw/meter_01 | total_energy / voltage_a | 123.45kWh / 220.1V |
| dlt698_gw/smeter_01 | voltage_a / active_power | 220.1V / 1.2345kW |

### 2. DLT 字节级单元测试

```bash
cd build && make dlt_frame_test && ./dlt_frame_test
```
期望帧按 DL/T 645/698 规约**手工推导**，CRC-16/ARC 用标准向量 `"123456789"→0xBB3D` 锚定。
模拟器与采集器同源（仅自洽），规约符合性由此单元测试独立保证。

### 3. 自动重连

```bash
# 采集器运行中，停掉模拟器容器
docker stop ic_sims
# 日志出现 "[xxx] N 秒后重连…"
# 再启动
docker start ic_sims
# 日志恢复 "[xxx] 采集循环启动"，MQTT 数据恢复 GOOD
```

### 4. Web 配置 CRUD

1. 浏览器打开 `http://127.0.0.1:15680`
2. 侧边栏点「配置管理」
3. 修改 MQTT > Topic 前缀，点「保存基础设置」→ 弹出"配置已保存；MQTT/缓存参数立即生效"
4. 点「添加设备」，选协议 Modbus，填 ID / 主机 / 端口，添加采集点，保存
5. 设备列表出现新行；查看 `config.docker.json` 已更新

也可用 curl 验证：
```bash
# 获取完整配置
curl -s http://127.0.0.1:15680/api/config/full | python3 -m json.tool | head -30

# 保存修改（批量替换 topic_prefix 示例）
curl -s http://127.0.0.1:15680/api/config/full > /tmp/cfg.json
# 编辑 /tmp/cfg.json ...
curl -s -X POST http://127.0.0.1:15680/api/config/full \
     -H 'Content-Type: application/json' -d @/tmp/cfg.json
```

### 5. HTTPS

```bash
# 生成自签证书（使用 third_party 静态 openssl，无需系统 openssl）
bash scripts/gen_cert.sh

# 在 config.docker.json（或 config.json）web 段加：
#   "tls_enabled": true,
#   "tls_cert": "cert.pem",
#   "tls_key": "key.pem"

# 启动采集器，观察日志：
# [INFO] Web HTTPS 已启用 (cert=cert.pem, key=key.pem)
# [INFO] Web 管理界面: https://0.0.0.0:15680

# 验证
curl -k https://127.0.0.1:15680/api/status   # -k 跳过自签证书校验
# 应返回 JSON 状态

# 浏览器访问 https://127.0.0.1:15680（浏览器会提示证书不受信任，继续即可）
```

**证书无效时的行为**（自动回退）：

```bash
# 故意填错路径
# "tls_cert": "notfound.pem"
# 日志：[ERROR] HTTPS 证书/私钥无效 ... 回退明文 HTTP
# curl http://127.0.0.1:15680/api/status  → 仍正常返回
```

### 6. 本地缓存 + 断点续传

```bash
# 确保 config.docker.json 中 cache.enabled = true
# 采集器运行后查看 SQLite 缓存
sqlite3 cache.db "SELECT count(*), min(ts), max(ts) FROM cache;"

# 模拟掉线：停 MQTT broker
docker stop ic_mqtt
# 此时采集器日志出现重连，但 cache 继续写入
sqlite3 cache.db "SELECT count(*) FROM cache;"   # 行数持续增长

# 恢复 broker
docker start ic_mqtt
# 采集器自动重连，重订阅 command_topic

# 触发普通续传（从断点继续）
docker exec ic_mqtt mosquitto_pub \
    -t 'test/docker/cmd/replay' -m '{}'

# 观察历史数据回放到 test/docker/history 主题
docker exec ic_mqtt mosquitto_sub \
    -t 'test/docker/history' -v

# 触发时间段回放（不改断点）
docker exec ic_mqtt mosquitto_pub \
    -t 'test/docker/cmd/replay' \
    -m '{"start":"2024-01-01T00:00:00Z","end":"2024-01-02T00:00:00Z"}'
```

### 7. SSE 实时推送

```bash
# 验证 SSE 流（curl 保持连接，观察数据到达）
curl -N http://127.0.0.1:15680/api/stream
# 期望每次设备数据更新（~1s）即收到一行：
# data: {"status":{...},"points":{...},"logs":[...]}
#
# 浏览器监控页打开后不再有 2s 轮询，DevTools Network 只有一条
# /api/stream 持久连接，状态为 "EventStream"

# 心跳：3 秒无数据更新时发出注释行（防代理超时断连）
# : hb
```

### 8. SQLite 批量写入

```bash
# 采集器运行中，观察 WAL 文件大小变化节奏
ls -la cache.db-wal        # 16 条缓冲满或 2s 定时提交一次

# 统计实际入库行数
sqlite3 cache.db "SELECT COUNT(*) FROM cache;"
```

### 9. Debug 前端

```bash
# 方式一：命令行参数
./build/industrial_collector test/docker/config.docker.json --debug
# 日志：[WARN] 【DEBUG】前端从磁盘实时伺服: .../web/（改完刷新即可，无需重编）

# 方式二：config 中设置
# "web": { "debug": true }

# 效果：直接修改 web/index.html 或 web/assets/app.js，
# 刷新浏览器即可看到变化，无需重新编译
```

---

## 各模拟器的测试性质

| 协议 | 模拟器 | 性质 |
|------|--------|------|
| Modbus | pymodbus | **真互操作**（≠ libmodbus，独立实现） |
| OPC UA | asyncua | **真互操作**（≠ open62541） |
| IEC104 | c104 / lib60870 | **真互操作**（≠ 本项目手写实现） |
| IEC61850 | libiec61850 server_example | **真互操作**（同库，独立 server/client 进程） |
| DLT645 | 自写 socket | ⚠️ **仅自洽**（与采集器同源） |
| DLT698 | 自写 socket | ⚠️ **仅自洽** |

DLT 模拟器与采集器出自同一理解，跑通只证明自洽。**规约符合性**由字节级单元测试（见第2节）保证。

Docker 仅覆盖 DLT 的 **TCP 网关路径**；串口（termios）需真实 RS485 设备或 `socat` 虚拟串口对测。

---

## 协议默认端口模板

`test/docker/config.docker.json.example` 使用协议标准默认端口（502 / 2404 / 102 / 4840 / 1883）
和串口默认参数，可作为接**真实设备**时的起点配置。

---

## 常见问题

| 现象 | 原因 | 解决 |
|------|------|------|
| `Connection refused` | config 端口与 compose 宿主端口不一致 | 检查 DLT 用的是 `tcp_port` 不是 `port` |
| `docker compose` 报错 unknown flag | 老版本 docker | 用 `docker-compose`（脚本已自动兼容） |
| OPC UA 连上又断 | `opcua_sim.py` 宣告端口与映射端口不一致 | 三处同步：sim.py / compose / config |
| IEC61850 值恒为 0 | `object_ref` 路径写错 | LD 名是 `simpleIOGenericIO` 不是 `GenericIO` |
| IEC61850 服务端起不来 | 102 端口需 root | 改用非特权端口如 `15637` |
| HTTPS `curl` 失败 | 证书路径不存在 | 先运行 `bash scripts/gen_cert.sh` |
| 配置保存后设备不变 | 设备连接参数需重启 | 重启采集器；MQTT/缓存参数立即生效 |
| `sizeof(bool)==1` 编译报错 | libiec61850 MSVC shim stdbool.h 未删除 | bootstrap.sh 已自动删除，重跑 bootstrap |
