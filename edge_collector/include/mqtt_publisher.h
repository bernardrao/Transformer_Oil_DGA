#pragma once
/**
 * mqtt_publisher.h — Paho MQTT C++ 异步发布器 + 本地缓存/断点续传
 */
#include "types.h"
#include "config.h"
#include "data_cache.h"
#include <atomic>
#include <condition_variable>
#include <deque>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <chrono>

#include <mqtt/async_client.h>

namespace industrial {

class MqttPublisher {
public:
    explicit MqttPublisher(const MqttConfig& cfg);
    ~MqttPublisher();

    // 在 connect() 之前调用：挂接本地缓存与续传配置（cache 可为 nullptr=禁用）
    void attachCache(DataCache* cache, const CacheConfig& cc);

    // ★cache 段热更新★（配置保存后由 ControlServer 回调进来）。
    // 只应用 cache_hotcfg.h 判定为"可热改"的字段；不可热改的改动会出声告警，
    // ★绝不静默忽略★——静默正是这条通道原来最大的问题。
    void updateCacheConfig(const CacheConfig& cc);

    void connect();
    // 非阻塞首连：连不上不再致命，后台按 retry_interval_sec 重试到成功为止。
    // 边缘优先——北向 broker 断线不得拖垮变电站本地的采集、落库与监控页面。
    // 离线期间数据照写本地缓存（publishPoints 无条件 store），恢复后可续传。
    void connectAsync(int retry_interval_sec = 10);
    void disconnect();
    void publish(const std::string& topic, const std::string& payload,
                 int qos = 1, bool retain = false);
    // 实时发布 + 无条件写入本地缓存（device_id=prefix）
    // event_warn/event_alarm：本轮装置级报警双掩码（采集侧算好，见 alert_codes.h），
    //   随缓存行落库供北向。默认 0 = 无报警（通用非变压器设备不评估、直接 0）。
    void publishPoints(const DataPoints& points,
                       const std::string& prefix, int qos, bool retain,
                       int64_t event_warn = 0, int64_t event_alarm = 0);

    bool isConnected() const { return connected_.load(); }

    // ── 由 MqttCb 回调触发 ──
    void onConnected();                                   // (重)订阅指令主题
    void onCommand(const std::string& topic, const std::string& payload);

private:
    MqttConfig  cfg_;
    DataCache*  cache_ = nullptr;
    // ★cacheCfg_ 被回放/排空线程读、被控制通道线程写★，必须加锁。
    // 读侧一律用 cacheSnapshot() 一次性拷出（同 main.cpp 采集循环"配置锁下拷一份"的
    // 写法）：回放过程中途换配置会把一个 block-ack 块劈成两半。
    mutable std::mutex cacheCfgMtx_;
    CacheConfig cacheCfg_;
    bool        cacheOn_ = false;
    CacheConfig cacheSnapshot() const {
        std::lock_guard<std::mutex> lk(cacheCfgMtx_);
        return cacheCfg_;
    }

    std::unique_ptr<mqtt::async_client>    client_;
    std::unique_ptr<mqtt::connect_options> connOpts_;
    std::shared_ptr<mqtt::callback>        cb_;   // 回调对象，生命周期随发布器
    std::atomic<bool> connected_{false};

    // ── 回放线程 ──
    enum class Mode { RESUME, SINCE, RANGE };
    struct Req { Mode mode; int64_t since; std::string start, end; };
    std::thread             replayThread_;
    std::mutex              reqMtx_;
    std::condition_variable reqCv_;
    std::deque<Req>         reqQ_;
    std::atomic<bool>       stop_{false};

    // ── 首连重试线程 ──
    // 独立于 stop_（那是回放线程的停止标志），避免两个线程抢同一个标志位。
    std::thread             connThread_;
    std::atomic<bool>       stopConn_{false};

    // 连一次，不抛异常；失败时回填原因。connect()/connectAsync() 共用。
    bool tryConnect(std::string* err);

    void replayLoop();
    void doReplay(const Req& req);

    // 发布并**留住 delivery token**，供调用方等待 PUBACK。
    // ★与 publish() 的区别就在这里★ publish() 把 token 丢了，发完即忘；
    // 可靠通道必须拿到 token 才能知道中心的 broker 到底收没收到。
    mqtt::delivery_token_ptr publishTracked(const std::string& topic,
                                            const std::string& payload,
                                            int qos);

    // 自动排空：连上之后、以及每 drain_interval_sec 一次，把缓存里
    // 游标之后的数据推到中心并等确认。
    void requestDrain();
    std::chrono::steady_clock::time_point lastDrain_{};

    static std::string buildPointJson(const DataPoint& p);
    static std::string buildBatchJson(const DataPoints& pts);
};

} // namespace industrial
