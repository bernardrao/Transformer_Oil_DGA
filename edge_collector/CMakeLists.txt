cmake_minimum_required(VERSION 3.14)
project(IndustrialCollector VERSION 1.2.0 LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT DEFINED THIRD_PARTY_DIR)
    set(THIRD_PARTY_DIR "${CMAKE_SOURCE_DIR}/third_party")
endif()
# 转为绝对路径：IMPORTED target 的 INTERFACE_INCLUDE_DIRECTORIES 不接受相对路径
get_filename_component(THIRD_PARTY_DIR "${THIRD_PARTY_DIR}" ABSOLUTE
                       BASE_DIR "${CMAKE_BINARY_DIR}")

# ★依赖的「源码」和「编译产物」是两个根，可以分开★（2026-08-03）
#   THIRD_PARTY_DIR          头文件与源码 —— 现在放在**源码树**里（随代码一起搬）
#   THIRD_PARTY_INSTALL_DIR  编译出来的静态库 —— 放在**产物树**里，源码树不落编译产物
# 不传时退回旧行为（${THIRD_PARTY_DIR}/install），老的构建目录不受影响。
if(NOT DEFINED THIRD_PARTY_INSTALL_DIR)
    set(THIRD_PARTY_INSTALL_DIR "${THIRD_PARTY_DIR}/install")
endif()
get_filename_component(THIRD_PARTY_INSTALL_DIR "${THIRD_PARTY_INSTALL_DIR}" ABSOLUTE
                       BASE_DIR "${CMAKE_BINARY_DIR}")
message(STATUS "THIRD_PARTY_DIR         = ${THIRD_PARTY_DIR}")
message(STATUS "THIRD_PARTY_INSTALL_DIR = ${THIRD_PARTY_INSTALL_DIR}")

# ★这条检查是新加的，理由值得写下来★
# 源码树里现在**真的有**一个 third_party/（放着依赖源码），于是上面那个
# `set(THIRD_PARTY_DIR "${CMAKE_SOURCE_DIR}/third_party")` 的兜底默认从
# "必然失败的死分支"变成了"能走通一半的活分支"：忘了传 INSTALL_DIR 时，
# 头文件那三项检查会全过，一直到链接阶段才炸，报错还指不到真正的原因。
# 所以在这里就把话说清楚。
if(NOT EXISTS "${THIRD_PARTY_INSTALL_DIR}/libmodbus/lib/libmodbus.a")
    message(FATAL_ERROR
        "在 ${THIRD_PARTY_INSTALL_DIR} 下找不到已编译的第三方静态库。\n"
        "  · 没编过：先跑 edge_collector/scripts/bootstrap.sh\n"
        "  · 编过但放在别处：cmake 时加 -DTHIRD_PARTY_INSTALL_DIR=<产物树>/third_party/install\n"
        "  （依赖源码在 THIRD_PARTY_DIR=${THIRD_PARTY_DIR}，与产物是两个根）")
endif()

# ── nlohmann/json ─────────────────────────────────────────────────────────────
if(NOT EXISTS "${THIRD_PARTY_DIR}/nlohmann/json.hpp")
    message(FATAL_ERROR "缺少 nlohmann/json，请先运行 scripts/bootstrap.sh")
endif()
add_library(nlohmann_json INTERFACE)
# ★两个都要★ 代码里全部写的是 `#include <nlohmann/json.hpp>`（11 处），
# 而下载下来的头文件在 ${THIRD_PARTY_DIR}/nlohmann/json.hpp ——
# 要让那个写法命中它，搜索路径必须是 ${THIRD_PARTY_DIR}（上一级），
# 不是 ${THIRD_PARTY_DIR}/nlohmann。
#
# ★这里曾经只有下面那一行，而本机一直编得过★：因为这台机器装了发行版的
# nlohmann-json3-dev，`<nlohmann/json.hpp>` 一路落到 /usr/include 去了。
# 于是 vendored 的那份**从来没被真正用过**（版本还不一样：3.11.3 vs 3.11.2），
# 而"全静态、不依赖系统库"这句话对这一个头文件是不成立的 ——
# 换一台没装那个包的干净机器，立刻 `fatal error: nlohmann/json.hpp: No such file`。
# ★-I 目录先于系统目录搜索★，所以补上这一行之后，用的确实是 vendored 那份。
target_include_directories(nlohmann_json INTERFACE
    "${THIRD_PARTY_DIR}"
    "${THIRD_PARTY_DIR}/nlohmann")

# ── cpp-httplib v0.12.6（无 SSL）─────────────────────────────────────────────
if(NOT EXISTS "${THIRD_PARTY_DIR}/httplib.h")
    message(FATAL_ERROR "缺少 httplib.h，请先运行 scripts/bootstrap.sh")
endif()
add_library(httplib INTERFACE)
target_include_directories(httplib INTERFACE "${THIRD_PARTY_DIR}")
# httplib v0.12.6 使用 #ifdef 判断，不定义这些宏 = 禁用对应功能
# 不能定义为 0，否则 #ifdef 仍为 true 会尝试引入 zlib/openssl/brotli

# ── spdlog ────────────────────────────────────────────────────────────────────
if(NOT EXISTS "${THIRD_PARTY_DIR}/spdlog/include/spdlog/spdlog.h")
    message(FATAL_ERROR "缺少 spdlog，请先运行 scripts/bootstrap.sh")
endif()
add_library(spdlog_iface INTERFACE)
target_include_directories(spdlog_iface INTERFACE
    "${THIRD_PARTY_DIR}/spdlog/include")

# ── libmodbus ─────────────────────────────────────────────────────────────────
set(MODBUS_INST "${THIRD_PARTY_INSTALL_DIR}/libmodbus")
if(NOT EXISTS "${MODBUS_INST}/lib/libmodbus.a")
    message(FATAL_ERROR "缺少 libmodbus，请先运行 scripts/bootstrap.sh")
endif()
add_library(modbus_static STATIC IMPORTED)
set_target_properties(modbus_static PROPERTIES
    IMPORTED_LOCATION             "${MODBUS_INST}/lib/libmodbus.a"
    INTERFACE_INCLUDE_DIRECTORIES "${MODBUS_INST}/include")

# ── paho.mqtt.c ───────────────────────────────────────────────────────────────
set(PAHOC_INST "${THIRD_PARTY_INSTALL_DIR}/paho-c")
if(NOT EXISTS "${PAHOC_INST}/lib/libpaho-mqtt3a.a")
    message(FATAL_ERROR "缺少 paho.mqtt.c，请先运行 scripts/bootstrap.sh")
endif()
add_library(paho_c_static STATIC IMPORTED)
set_target_properties(paho_c_static PROPERTIES
    IMPORTED_LOCATION             "${PAHOC_INST}/lib/libpaho-mqtt3a.a"
    INTERFACE_INCLUDE_DIRECTORIES "${PAHOC_INST}/include")

# ── paho.mqtt.cpp ─────────────────────────────────────────────────────────────
set(PAHOPP_INST "${THIRD_PARTY_INSTALL_DIR}/paho-cpp")
if(NOT EXISTS "${PAHOPP_INST}/lib/libpaho-mqttpp3.a")
    message(FATAL_ERROR "缺少 paho.mqtt.cpp，请先运行 scripts/bootstrap.sh")
endif()
add_library(paho_cpp_static STATIC IMPORTED)
set_target_properties(paho_cpp_static PROPERTIES
    IMPORTED_LOCATION             "${PAHOPP_INST}/lib/libpaho-mqttpp3.a"
    INTERFACE_INCLUDE_DIRECTORIES "${PAHOPP_INST}/include")

# ── libiec61850 ───────────────────────────────────────────────────────────────
set(IEC61850_INST "${THIRD_PARTY_INSTALL_DIR}/libiec61850")
if(NOT EXISTS "${IEC61850_INST}/lib/libiec61850.a")
    message(FATAL_ERROR "缺少 libiec61850，请先运行 scripts/bootstrap.sh")
endif()
add_library(iec61850_static STATIC IMPORTED)
set_target_properties(iec61850_static PROPERTIES
    IMPORTED_LOCATION             "${IEC61850_INST}/lib/libiec61850.a"
    INTERFACE_INCLUDE_DIRECTORIES "${IEC61850_INST}/include")

# libiec61850 HAL（Linux 平台实现：Memory/Semaphore/Socket/Hal_getTimeInMs）
add_library(hal_static STATIC IMPORTED)
set_target_properties(hal_static PROPERTIES
    IMPORTED_LOCATION "${IEC61850_INST}/lib/libhal.a")

# ── open62541（OPC UA）───────────────────────────────────────────────────────
set(UA_INST "${THIRD_PARTY_INSTALL_DIR}/open62541")
if(NOT EXISTS "${UA_INST}/lib/libopen62541.a")
    message(FATAL_ERROR "缺少 open62541，请先运行 scripts/bootstrap.sh")
endif()
add_library(open62541_static STATIC IMPORTED)
set_target_properties(open62541_static PROPERTIES
    IMPORTED_LOCATION             "${UA_INST}/lib/libopen62541.a"
    INTERFACE_INCLUDE_DIRECTORIES "${UA_INST}/include")

# ── SQLite（本地缓存 / 断点续传）──────────────────────────────────────────────
set(SQLITE_INST "${THIRD_PARTY_INSTALL_DIR}/sqlite3")
if(NOT EXISTS "${SQLITE_INST}/lib/libsqlite3.a")
    message(FATAL_ERROR "缺少 sqlite3，请先运行 scripts/bootstrap.sh")
endif()
add_library(sqlite3_static STATIC IMPORTED)
set_target_properties(sqlite3_static PROPERTIES
    IMPORTED_LOCATION             "${SQLITE_INST}/lib/libsqlite3.a"
    INTERFACE_INCLUDE_DIRECTORIES "${SQLITE_INST}/include")

# ── OpenSSL 1.1.1（Web HTTPS）────────────────────────────────────────────────
set(SSL_INST "${THIRD_PARTY_INSTALL_DIR}/openssl")
if(NOT EXISTS "${SSL_INST}/lib/libssl.a")
    message(FATAL_ERROR "缺少 openssl，请先运行 scripts/bootstrap.sh")
endif()
add_library(ssl_static STATIC IMPORTED)
set_target_properties(ssl_static PROPERTIES
    IMPORTED_LOCATION             "${SSL_INST}/lib/libssl.a"
    INTERFACE_INCLUDE_DIRECTORIES "${SSL_INST}/include")
add_library(crypto_static STATIC IMPORTED)
set_target_properties(crypto_static PROPERTIES
    IMPORTED_LOCATION             "${SSL_INST}/lib/libcrypto.a"
    INTERFACE_INCLUDE_DIRECTORIES "${SSL_INST}/include")

# ── Web 资源：编译时将 web/index.html 打包进 web_assets_gen.h ─────────────────
# 前端已拆到 edge_web/（与 edge_collector 平级）
set(EDGE_WEB_DIR  "${CMAKE_SOURCE_DIR}/../edge_web")
set(WEB_DIR       "${EDGE_WEB_DIR}/www")
set(WEB_ASSETS_H  "${CMAKE_BINARY_DIR}/web_assets_gen.h")
find_program(PYTHON3_EXEC python3)
if(NOT PYTHON3_EXEC)
    message(FATAL_ERROR "未找到 python3，无法生成 web_assets_gen.h")
endif()
# 依赖 = web/ 下所有文件。★必须与 gen_web.py 的自动扫描配套★
# 原先这里硬列了三个文件（index.html/style.css/app.js），而 ASSETS 表里实际有
# 七个 —— 结果改 dga.js / config.js / dga.css 根本不触发重新生成，生产二进制
# 会悄悄带着旧前端。手工维护两份清单迟早对不上，所以两边都改成自动。
#
# CONFIGURE_DEPENDS：新增/删除 web/ 下的文件时让 cmake 自动重跑 glob。
# 没有它，glob 只在 configure 阶段算一次，新加的片段要手动 cmake 重配才生效。
file(GLOB_RECURSE WEB_FILES CONFIGURE_DEPENDS "${WEB_DIR}/*")
add_custom_command(
    OUTPUT  "${WEB_ASSETS_H}"
    COMMAND "${PYTHON3_EXEC}"
            "${EDGE_WEB_DIR}/scripts/gen_web.py"
            "${WEB_DIR}"
            "${WEB_ASSETS_H}"
    DEPENDS ${WEB_FILES}
            "${EDGE_WEB_DIR}/scripts/gen_web.py"
    COMMENT "打包 web/ 静态资源 → web_assets_gen.h"
    VERBATIM
)
add_custom_target(web_assets DEPENDS "${WEB_ASSETS_H}")

# ── ★阈值生成：一处改，三处同步★（2026-08-11）────────────────────────────────
# 唯一编辑入口是 standards/custom_limit_policy.json 的 own_limits。构建时跑一遍
# 生成器，产出：
#   include/alert_limits.gen.h                （本工程的编译期默认，被 alert_codes.h include）
#   config/stack.json 的 alert_limits 块       （模板；run/stack.json 由 setup_run.sh 拷）
#   ../edge_web/www/assets/alert_limits.gen.js（基础版 HMI 的梯子）
#
# ★为什么写回源码树而不是 build 目录★ 后两样不是编译产物：stack.json 要随部署
# 包一起走，dga.js 那份要被 edge_web 当静态资源发出去。与上面 gen_web.py 同一路数。
#
# ★没装 Python3 就直接报错，不"跳过生成"★ 跳过的后果是拿上一次的阈值编出一个
# 二进制来，而且什么都不说 —— 那正是这套生成器要消灭的那类无声漂移。
set(ALERT_LIMITS_GEN_H   "${CMAKE_CURRENT_SOURCE_DIR}/include/alert_limits.gen.h")
set(ALERT_LIMITS_GEN_JS  "${CMAKE_CURRENT_SOURCE_DIR}/../edge_web/www/assets/alert_limits.gen.js")
set(ALERT_LIMITS_POLICY  "${CMAKE_CURRENT_SOURCE_DIR}/../standards/custom_limit_policy.json")
set(ALERT_LIMITS_SCRIPT  "${CMAKE_CURRENT_SOURCE_DIR}/../scripts/gen_alert_limits.py")

find_package(Python3 COMPONENTS Interpreter REQUIRED)

add_custom_command(
    OUTPUT "${ALERT_LIMITS_GEN_H}" "${ALERT_LIMITS_GEN_JS}"
    COMMAND ${Python3_EXECUTABLE} "${ALERT_LIMITS_SCRIPT}"
    DEPENDS "${ALERT_LIMITS_POLICY}"
            "${ALERT_LIMITS_SCRIPT}"
            "${CMAKE_CURRENT_SOURCE_DIR}/../standards/handbook.py"
            "${CMAKE_CURRENT_SOURCE_DIR}/../standards/source/dga-handbook-v2.json"
    COMMENT "生成报警阈值 → alert_limits.gen.h / alert_limits.gen.js / stack.json"
    VERBATIM
)
add_custom_target(alert_limits_gen DEPENDS "${ALERT_LIMITS_GEN_H}" "${ALERT_LIMITS_GEN_JS}")

# ── 主可执行文件 ──────────────────────────────────────────────────────────────
add_executable(industrial_collector
    src/main.cpp
    src/config.cpp
    src/mqtt_publisher.cpp
    src/modbus_collector.cpp
    src/iec104_collector.cpp
    src/iec61850_collector.cpp
    src/opcua_collector.cpp
    src/io_transport.cpp
    src/dlt645_collector.cpp
    src/dlt698_collector.cpp
    src/data_cache.cpp
    src/dga_writer.cpp
    # ★P3·D：web_server.cpp 已不在采集器进程内★（改由 edge_web_server 独立进程编译）。
    # 取而代之的是与 Web 通信的两条通道 —— 出向快照、入向控制套接字。
    src/state_snapshot.cpp
    src/control_server.cpp
    src/compat.c
)
# ★阈值是生成的★ 先跑 gen_alert_limits.py，再编 —— 否则拿上一次的数字编出二进制
add_dependencies(industrial_collector alert_limits_gen)

target_include_directories(industrial_collector PRIVATE
    ${CMAKE_SOURCE_DIR}/include
)

target_link_libraries(industrial_collector PRIVATE
    paho_cpp_static
    paho_c_static
    modbus_static
    iec61850_static
    hal_static          # libiec61850 HAL：Memory/Semaphore/Socket
    open62541_static
    sqlite3_static
    nlohmann_json
    spdlog_iface
    # ★不再链 httplib / openssl★：采集器进程里已经没有 HTTP 服务器了（P3·D）
    pthread
    dl
    m
)

target_compile_options(industrial_collector PRIVATE
    -Wall -Wextra -O2
    -Wno-unused-parameter    # open62541 头文件有大量未用参数
)

## httplib 相关的编译定义已随 web_server.cpp 一起迁到 edge_web/CMakeLists.txt

# ── Web 独立进程（P3·D）────────────────────────────────────────────────────────
# 放在这里 add_subdirectory 而不是另起一个 cmake 工程：三方库（httplib/openssl/
# sqlite3/spdlog/json）的 imported target 都定义在本文件，子目录直接可用，
# 不必维护第二份 bootstrap。★进程是分开的，构建仍是一次 make★
add_subdirectory("${EDGE_WEB_DIR}" "${CMAKE_BINARY_DIR}/edge_web")

install(TARGETS industrial_collector DESTINATION bin)
install(FILES config/config.json DESTINATION etc/industrial_collector)

# ── DLT 帧字节级单元测试（不随默认构建；make dlt_frame_test 单独编译）──────────
# 规约符合性测试，无需 MQTT/web 依赖，验证 +0x33 / BCD字节序 / 校验和 / CRC。
add_executable(dlt_frame_test EXCLUDE_FROM_ALL
    test/dlt_frame_test.cpp
    src/dlt645_collector.cpp
    src/dlt698_collector.cpp
    src/io_transport.cpp
)
target_include_directories(dlt_frame_test PRIVATE ${CMAKE_SOURCE_DIR}/include)
target_link_libraries(dlt_frame_test PRIVATE spdlog_iface pthread)
target_compile_options(dlt_frame_test PRIVATE -Wall -Wextra)

# ── IEC104 质量决策单元测试（漏报闸门：断链/陈旧绝不当健康）──────────────────────
# 纯函数测试，无网络/无 sleep；验证 iec104DecideQuality。make iec104_quality_test 单独编。
add_executable(iec104_quality_test EXCLUDE_FROM_ALL
    test/iec104_quality_test.cpp
)
target_include_directories(iec104_quality_test PRIVATE ${CMAKE_SOURCE_DIR}/include)
target_compile_options(iec104_quality_test PRIVATE -Wall -Wextra)

# ── readings 事件感知节流 单元测试（守住「节流不漏报」）──────────────────────────
add_executable(dga_throttle_test EXCLUDE_FROM_ALL
    test/dga_throttle_test.cpp
)
target_include_directories(dga_throttle_test PRIVATE ${CMAKE_SOURCE_DIR}/include)
target_compile_options(dga_throttle_test PRIVATE -Wall -Wextra)

# ── 装置级报警评估器 单元测试（守住「越限判定不漏、缺失不误报」）─────────────────
add_executable(alert_codes_test EXCLUDE_FROM_ALL
    test/alert_codes_test.cpp
)
# ★阈值是生成的★ 先跑 gen_alert_limits.py，再编 —— 否则拿上一次的数字编出二进制
add_dependencies(alert_codes_test alert_limits_gen)
target_include_directories(alert_codes_test PRIVATE ${CMAKE_SOURCE_DIR}/include)
target_link_libraries(alert_codes_test PRIVATE nlohmann_json)
target_compile_options(alert_codes_test PRIVATE -Wall -Wextra)

# ── 夹具掩码导出（给 Python 侧当权威，守住"两份实现不许漂移"）────────────────
# alerts.py 是同一套判据的第二份实现（掩码按类别编码，界面上色只能自己再判一次）。
# 这个小工具让两份实现吃同一批夹具、同一份 stack.json，Python 侧再对账。
add_executable(alert_fixture_dump EXCLUDE_FROM_ALL
    test/alert_fixture_dump.cpp
    src/config.cpp
)
# ★阈值是生成的★ 先跑 gen_alert_limits.py，再编 —— 否则拿上一次的数字编出二进制
add_dependencies(alert_fixture_dump alert_limits_gen)
target_include_directories(alert_fixture_dump PRIVATE ${CMAKE_SOURCE_DIR}/include)
target_link_libraries(alert_fixture_dump PRIVATE nlohmann_json spdlog_iface)
target_compile_options(alert_fixture_dump PRIVATE -Wall -Wextra)

# ── 报警阈值导出（守住"四份阈值不许漂移"）──────────────────────────────────
# 同一套阈值有四份消费者（alert_codes.h 默认 / 两份 stack.json / dga.js），
# 其中 dga.js 编进 edge_web 二进制、不读配置。漂了的表现是同一个值两个页面
# 两种颜色。本工具把 C++ 侧的默认值与生效值吐成 JSON，交 Python 侧对账。
add_executable(alert_limits_dump EXCLUDE_FROM_ALL
    test/alert_limits_dump.cpp
    src/config.cpp
)
# ★阈值是生成的★ 先跑 gen_alert_limits.py，再编 —— 否则拿上一次的数字编出二进制
add_dependencies(alert_limits_dump alert_limits_gen)
target_include_directories(alert_limits_dump PRIVATE ${CMAKE_SOURCE_DIR}/include)
target_link_libraries(alert_limits_dump PRIVATE nlohmann_json spdlog_iface)
target_compile_options(alert_limits_dump PRIVATE -Wall -Wextra)

message(STATUS "执行 make -j\$(nproc) 开始编译")

# ── stack.json 往返回归（守住「保存配置不会静默丢字段」）──────────────────────
# 曾经 dga_db / alert_limits 只解析不序列化 → Web 上点一次保存就把它们抹掉，
# 下次重启 DgaWriter 静默停写 readings = 无声的漏报通道。见测试文件头部注释。
add_executable(config_roundtrip_test EXCLUDE_FROM_ALL
    test/config_roundtrip_test.cpp
    src/config.cpp
)
# ★阈值是生成的★ 先跑 gen_alert_limits.py，再编 —— 否则拿上一次的数字编出二进制
add_dependencies(config_roundtrip_test alert_limits_gen)
target_include_directories(config_roundtrip_test PRIVATE ${CMAKE_SOURCE_DIR}/include)
target_link_libraries(config_roundtrip_test PRIVATE nlohmann_json spdlog_iface)
target_compile_options(config_roundtrip_test PRIVATE -Wall -Wextra)
# ⑥ 通用闸要拿源码树里那份真配置来往返，路径在编译期钉死（测试从 build/ 里跑）
target_compile_definitions(config_roundtrip_test PRIVATE
    IC_STACK_JSON="${CMAKE_CURRENT_SOURCE_DIR}/config/stack.json")

# ── cache 段热更新判据（守住「冷字段绝不被偷偷应用」）────────────────────────
# 尤其 max_rows：它是环的模数，运行中改会让 slot 映射错位、未上送的行静默消失。
add_executable(cache_hotcfg_test EXCLUDE_FROM_ALL
    test/cache_hotcfg_test.cpp
)
target_include_directories(cache_hotcfg_test PRIVATE ${CMAKE_SOURCE_DIR}/include)
target_link_libraries(cache_hotcfg_test PRIVATE nlohmann_json)
target_compile_options(cache_hotcfg_test PRIVATE -Wall -Wextra)
