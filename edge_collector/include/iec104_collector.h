#pragma once
/**
 * iec104_collector.h — IEC 60870-5-104 客户端（原生 POSIX socket）
 *
 * 支持 ASDU 类型：1(单点遥信) 3(双点) 11(规一化) 13(短浮点) 15(累计量)
 * 帧处理：STARTDT / TESTFR 心跳 / S帧确认 / 总召唤
 */
#include "types.h"
#include "config.h"
#include <atomic>
#include <chrono>
#include <mutex>
#include <thread>
#include <unordered_map>

namespace industrial {

// ts = 该值最后一次「真正从设备收到」的时刻（steady_clock）；readAll 据此判新鲜度，
// 断链/停更后不再把它当 GOOD 返回（漏报闸门，见 iec104_quality.h）。
struct CachedValue {
    double  value = 0.0;
    uint8_t flags = 0;
    std::chrono::steady_clock::time_point ts{};
};

class IEC104Collector {
public:
    explicit IEC104Collector(const IEC104Config& cfg);
    ~IEC104Collector();

    void       connect();
    void       disconnect();
    DataPoints readAll();

    double pollInterval() const { return cfg_.poll_interval; }

private:
    IEC104Config cfg_;
    int          sockfd_ = -1;

    std::thread       recvThread_;
    std::atomic<bool> running_{false};
    // 链路存活标志：connect 成功 / 收到任一帧 → true；recvLoop 断开 / 发送失败 → false。
    // 断链时让 readAll 立刻全 BAD（不等新鲜度自然过期），触发 main.cpp 的重连链。
    std::atomic<bool> linkAlive_{false};

    mutable std::mutex                   cacheMtx_;
    std::unordered_map<int, CachedValue> cache_;
    // 上一轮 GI 时刻：作为本轮新鲜度下限（给一轮宽限）。只在 readAll（单一调用者）读写。
    std::chrono::steady_clock::time_point lastGiTs_{};

    uint16_t sendSeq_ = 0;
    uint16_t recvSeq_ = 0;

    void sendStartDT();
    void sendGI();          // General Interrogation
    void sendSFrame();
    void sendTestFrCon();
    bool sendRaw(const uint8_t* data, size_t len);
    bool recvExact(uint8_t* buf, size_t len);

    void recvLoop();
    void parseAPDU(const uint8_t* body, size_t len);
    void parseASDU(const uint8_t* asdu, size_t len);

    struct ElemResult {
        double value = 0; uint8_t flags = 0;
        int consumed = 1; bool valid = false;
    };
    static ElemResult  decodeElement(uint8_t tid, const uint8_t* d, size_t avail);
    static double      applyScale(double raw, float scale, float offset);
    static Quality     flagsToQuality(uint8_t flags);
};

} // namespace industrial
