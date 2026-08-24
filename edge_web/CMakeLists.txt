# edge_web/CMakeLists.txt — 边缘 Web 管理界面（★独立进程★，P3·D）
#
# 由 edge_collector/CMakeLists.txt 通过 add_subdirectory 引入：三方库的 imported
# target（httplib / ssl_static / crypto_static / sqlite3_static / nlohmann_json /
# spdlog_iface）与 web_assets 目标都定义在父作用域，这里直接用。
#
# ★进程是分开的，构建仍是一次 make★——两个可执行文件：
#   industrial_collector  采集（不含任何 HTTP）
#   edge_web_server       HTTP + 前端 + 只读查询

set(EDGE_COLLECTOR_DIR "${CMAKE_SOURCE_DIR}")   # 契约头 snapshot_ipc.h / config.h 在采集器侧

add_executable(edge_web_server
    src/main.cpp
    src/web_server.cpp
    src/snapshot_reader.cpp
    src/control_client.cpp
    # config.{h,cpp} 复用采集器那份：两个进程读同一份 stack.json，
    # 解析必须是同一段代码，否则迟早出现"采集器认这个字段、Web 不认"的漂移。
    "${EDGE_COLLECTOR_DIR}/src/config.cpp"
)
add_dependencies(edge_web_server web_assets)

target_include_directories(edge_web_server PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${EDGE_COLLECTOR_DIR}/include
    ${CMAKE_BINARY_DIR}          # web_assets_gen.h
)

target_link_libraries(edge_web_server PRIVATE
    sqlite3_static      # /api/diagnosis 只读查询
    nlohmann_json
    httplib
    spdlog_iface
    ssl_static          # HTTPS：必须 ssl 在 crypto 之前、二者在 dl 之前
    crypto_static
    pthread
    dl
    m
)

target_compile_options(edge_web_server PRIVATE -Wall -Wextra -O2)

# debug 模式默认前端目录（源码 www/ 绝对路径），供 --debug / web.debug 实时伺服。
# ★这条必须跟过来★：丢了它，改前端就又要重编 —— 那是拆分不该弄丢的既有能力。
# CPPHTTPLIB_OPENSSL_SUPPORT=1 开启 httplib 的 HTTPS（链接静态 OpenSSL）
target_compile_definitions(edge_web_server PRIVATE
    IC_WEB_SOURCE_DIR="${WEB_DIR}"
    CPPHTTPLIB_OPENSSL_SUPPORT=1)

install(TARGETS edge_web_server DESTINATION bin)

# ── 契约纯函数回归（make snapshot_ipc_test）──────────────────────────────────
# 守住"采集器不在时绝不显示成正常"。无文件/无网络依赖，可离线跑。
add_executable(snapshot_ipc_test EXCLUDE_FROM_ALL
    test/snapshot_ipc_test.cpp
    src/snapshot_reader.cpp
)
target_include_directories(snapshot_ipc_test PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${EDGE_COLLECTOR_DIR}/include
)
target_link_libraries(snapshot_ipc_test PRIVATE nlohmann_json spdlog_iface pthread)
target_compile_options(snapshot_ipc_test PRIVATE -Wall -Wextra)
