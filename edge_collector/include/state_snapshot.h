#pragma once
/**
 * state_snapshot.h — SharedState → 快照文件（采集器 → Web 进程的出向通道）
 *
 * 序列化那段就是原来 WebServer::buildAllJson 整体搬过来的，一字未改语义 ——
 * 快照文件的内容 **就是** 原来 /api/all 的响应体，Web 进程原样吐出去即可。
 * 这样"拆进程"对前端是完全透明的。
 */

#include "shared_state.h"
#include "snapshot_ipc.h"
#include <string>
#include <thread>
#include <atomic>

namespace industrial {

// status + points + logs（n = 带出的日志条数）
std::string stateToJson(SharedState& state, int n);

class SnapshotWriter {
public:
    SnapshotWriter(SharedState& state, const RuntimeConfig& rt);
    ~SnapshotWriter();

    // 目录不可写等致命问题在这里就报出来（返回 false），别等到 Web 起来才发现没数据
    bool start();
    void stop();

private:
    SharedState&      state_;
    RuntimeConfig     rt_;
    std::thread       thread_;
    std::atomic<bool> stop_{false};

    void loop();
    bool writeOnce();
};

} // namespace industrial
