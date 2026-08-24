#pragma once
/**
 * control_client.h — Web 进程 → 采集器 的控制通道客户端（入向通道的写侧）
 *
 * 服务端：edge_collector/src/control_server.cpp。一次连接一个请求，短连接，
 * 无状态 —— 采集器重启不需要 Web 做任何重连处理，下次请求自然就通了。
 */

#include "snapshot_ipc.h"
#include <nlohmann/json.hpp>
#include <string>

namespace industrial {

class ControlClient {
public:
    explicit ControlClient(const RuntimeConfig& rt) : rt_(rt) {}

    // 采集器不在时返回 ok=false + 明确原因（前端会把它显示出来），
    // ★绝不静默成功★ —— 用户点了"保存配置"却没保存上，是最坏的一种失败。
    ctrl::Reply call(const std::string& verb,
                     const nlohmann::json& args = nlohmann::json::object()) const;

private:
    RuntimeConfig rt_;
};

} // namespace industrial
