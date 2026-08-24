#pragma once
/**
 * snapshot_reader.h — Web 进程读采集器快照（出向通道的读侧）
 *
 * 写侧是 edge_collector/src/state_snapshot.cpp：tmp + rename 原子替换。
 * 所以读侧永远能读到完整的一版，不需要锁、不需要重试半截 JSON。
 * SSE 的即时性靠 inotify（监听目录的 IN_MOVED_TO）保住 —— 采集器写完的下一毫秒就醒。
 */

#include "snapshot_ipc.h"
#include <string>

namespace industrial {

struct SnapshotView {
    bool        ok = false;      // 文件读到了（不代表新鲜）
    bool        alive = false;   // 读到了**且**不过期 → 采集器活着
    double      age_s = -1;      // <0 表示文件不存在
    std::string body;            // 快照原文（就是原 /api/all 的响应体）
};

class SnapshotReader {
public:
    explicit SnapshotReader(const RuntimeConfig& rt);
    ~SnapshotReader();

    SnapshotView read() const;

    // 等快照更新；返回 true=有更新，false=超时。
    // inotify 不可用时退化为定时轮询（返回 false 即触发调用方按超时重发）。
    bool waitForChange(int timeout_ms);

    // 快照不可用时给前端的降级视图。
    // ★绝不伪造数据★：points 为空、running=false、collector_alive=false，
    // 并在 logs 里明说原因 —— 界面显示"没有数据"，而不是显示"一切正常"。
    std::string degradedJson(const std::string& reason) const;

    // 往快照 JSON 里注入 status.collector_alive / status.snapshot_age_s。
    // 分开成静态纯函数是为了能离线测（快照体是什么样，注入后就该是什么样）。
    static std::string withLiveness(const std::string& snapshotBody,
                                    bool alive, double age_s);

private:
    RuntimeConfig rt_;
    int           inotify_fd_ = -1;
    int           watch_fd_   = -1;
};

} // namespace industrial
