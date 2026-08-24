#pragma once
/**
 * control_server.h — Unix 域套接字控制通道（Web 进程 → 采集器的入向通道）
 *
 * 只承载**低频写操作**：配置读写、start/pause/stop。高频实时数据走反方向的快照文件。
 *
 * ★不开 TCP★：只有 Unix 套接字，权限就是文件权限（0660），跨主机根本连不上，
 * 也就没有引入新的网络攻击面 —— 拆进程不该顺手多开一个端口。
 */

#include "shared_state.h"
#include "snapshot_ipc.h"
#include <atomic>
#include <functional>
#include <string>
#include <thread>

namespace industrial {

class ControlServer {
public:
    // 配置写入成功后的回调：把新配置推给持有**自己副本**的组件（MqttPublisher 等）。
    // ★为什么要回调而不是让组件自己读 SharedState★：回放线程在 MqttPublisher 内部，
    // 让它反向依赖 SharedState 会把"采集器状态"和"北向发布器"耦成一团；
    // 回调是单向的，且谁需要热更新一目了然。
    using ConfigAppliedFn = std::function<void(const AppConfig&)>;

    ControlServer(SharedState& state, const RuntimeConfig& rt);
    ~ControlServer();

    // 必须在 start() 之前设置
    void setOnConfigApplied(ConfigAppliedFn fn) { onApplied_ = std::move(fn); }

    bool start();
    void stop();

private:
    SharedState&      state_;
    RuntimeConfig     rt_;
    int               fd_ = -1;
    std::thread       thread_;
    std::atomic<bool> stop_{false};
    ConfigAppliedFn   onApplied_;

    void        loop();
    std::string handle(const std::string& line);
};

} // namespace industrial
