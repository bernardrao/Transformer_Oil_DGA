// src/mqtt_publisher.cpp
#include "mqtt_publisher.h"
#include "cache_hotcfg.h"
#include <mqtt/async_client.h>
#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>
#include <stdexcept>
#include <chrono>

using json = nlohmann::json;
namespace industrial {

// ── 回调 ─────────────────────────────────────────────────────────────────────
class MqttCb : public mqtt::callback, public mqtt::iaction_listener {
public:
    MqttCb(std::atomic<bool>& conn,
           mqtt::async_client& cli,
           mqtt::connect_options& opts,
           MqttPublisher& owner)
        : conn_(conn), cli_(cli), opts_(opts), owner_(owner) {}

    void connection_lost(const std::string& cause) override {
        conn_ = false;
        spdlog::warn("MQTT 断开: {}", cause.empty() ? "未知" : cause);
        try { cli_.connect(opts_, nullptr, *this); }
        catch (...) { spdlog::error("MQTT 重连失败"); }
    }
    void connected(const std::string&) override {
        conn_ = true;
        spdlog::info("MQTT 已连接");
        owner_.onConnected();   // (重)订阅指令主题 + 触发积压排空
    }
    void on_failure(const mqtt::token&) override { conn_ = false; }
    void on_success(const mqtt::token&) override {}
    void message_arrived(mqtt::const_message_ptr msg) override {
        if (msg) owner_.onCommand(msg->get_topic(), msg->to_string());
    }
    void delivery_complete(mqtt::delivery_token_ptr) override {}

private:
    std::atomic<bool>&     conn_;
    mqtt::async_client&    cli_;
    mqtt::connect_options& opts_;
    MqttPublisher&         owner_;
};

// ── 构造 / 析构 ───────────────────────────────────────────────────────────────
MqttPublisher::MqttPublisher(const MqttConfig& cfg) : cfg_(cfg) {
    std::string server = "tcp://" + cfg.broker + ":" + std::to_string(cfg.port);
    client_ = std::make_unique<mqtt::async_client>(server, cfg.client_id);

    auto b = mqtt::connect_options_builder()
        .keep_alive_interval(std::chrono::seconds(cfg.keepalive))
        .clean_session(true)
        .automatic_reconnect(std::chrono::seconds(2), std::chrono::seconds(30));
    if (!cfg.username.empty())
        b.user_name(cfg.username).password(cfg.password);
    connOpts_ = std::make_unique<mqtt::connect_options>(b.finalize());
}

MqttPublisher::~MqttPublisher() {
    try { disconnect(); } catch (...) {}
}

void MqttPublisher::attachCache(DataCache* cache, const CacheConfig& cc) {
    cache_ = cache;
    { std::lock_guard<std::mutex> lk(cacheCfgMtx_); cacheCfg_ = cc; }
    cacheOn_ = (cache != nullptr && cache->ok() && cc.enabled);
}

// ── cache 段热更新 ───────────────────────────────────────────────────────────
// 只放行 cache_hotcfg.h 判定可热改的字段。★被忽略的改动一律出声★。
void MqttPublisher::updateCacheConfig(const CacheConfig& cc) {
    std::string oldCmd, newCmd;
    CacheHotMerge m;
    {
        std::lock_guard<std::mutex> lk(cacheCfgMtx_);
        m = mergeHotCacheConfig(cacheCfg_, cc);
        oldCmd    = cacheCfg_.command_topic;
        newCmd    = m.merged.command_topic;
        cacheCfg_ = m.merged;
    }
    if (!m.changed_hot.empty()) {
        std::string s;
        for (auto& f : m.changed_hot) { if (!s.empty()) s += ", "; s += f; }
        spdlog::info("[cache] 热更新已生效: {}", s);
    }
    if (!m.ignored_cold.empty()) {
        std::string s;
        for (auto& f : m.ignored_cold) { if (!s.empty()) s += ", "; s += f; }
        // ★不能只是 info★：改的人以为生效了，实际没有——这正是本次要根治的问题。
        spdlog::warn("[cache] ★以下改动需重启采集器才生效，本次未应用★: {}", s);
    }
    if (!m.dead_unimplemented.empty()) {
        std::string s;
        for (auto& f : m.dead_unimplemented) { if (!s.empty()) s += ", "; s += f; }
        spdlog::warn("[cache] ★以下字段**根本没有实现**，改了不起任何作用（不是重启就好）★: {}"
                     "（环形缓存的保留期由 max_rows 表达，没有按小时删除的逻辑）", s);
    }
    // command_topic 变了要重订阅，否则中心下发的续传指令再也收不到（静默失联）
    if (oldCmd != newCmd && connected_ && cacheOn_) {
        try {
            if (!oldCmd.empty()) client_->unsubscribe(oldCmd);
            if (!newCmd.empty()) client_->subscribe(newCmd, 1);
            spdlog::info("[cache] 续传指令主题已切换: {} -> {}", oldCmd, newCmd);
        } catch (const std::exception& e) {
            spdlog::error("[cache] 切换指令主题失败（仍在旧主题上）: {}", e.what());
        }
    }
}

// 连一次，不抛。成功 true；失败 false 且回填 err。可安全重复调用。
bool MqttPublisher::tryConnect(std::string* err) {
    // 回调只装一次：重试时重复 set_callback 会白白丢弃旧对象。
    if (!cb_) {
        auto cb = std::make_shared<MqttCb>(connected_, *client_, *connOpts_, *this);
        cb_ = cb;                   // 成员持有，保证回调对象存活到发布器销毁
        client_->set_callback(*cb);
    }
    try {
        // ★先问一句"是不是已经连上了"★
        // connOpts_ 开了 automatic_reconnect：首连失败后 Paho 会在后台自己重试，
        // broker 一恢复它就把会话建起来了。此时若再调一次 connect()，返回的 token
        // 永远不会完成，wait_for 每次都超时 → 重试线程永远停在"首连失败"，
        // 而底层会话其实是活的（broker 侧能看到本客户端的 PINGREQ）。
        // 后果极隐蔽：onConnected() 的订阅与**回放线程都不会启动** =
        // 北向静默中断 —— 本地采集/落库/界面全部正常，只是数据再也到不了中心。
        // 复现：broker 未起时启动采集器，之后再起 broker。
        if (client_->is_connected()) {
            connected_ = true;
            spdlog::info("MQTT 已由自动重连建立连接 {}:{}", cfg_.broker, cfg_.port);
        } else {
            // ★必须看 wait_for 的返回值★ 主机不可达（而非拒绝连接）时它不抛异常、
            // 只是超时返回 false —— 忽略返回值会把"超时"当成"连上了"。
            if (!client_->connect(*connOpts_)->wait_for(std::chrono::seconds(10))) {
                if (err) *err = "连接超时(10s)";
                connected_ = false;
                return false;
            }
            connected_ = true;
            spdlog::info("MQTT 连接成功 {}:{}", cfg_.broker, cfg_.port);
        }
    } catch (const mqtt::exception& e) {
        if (err) *err = e.what();
        connected_ = false;
        return false;
    }
    onConnected();   // 首次连接也订阅（connected 回调时序不确定，幂等）

    // 启动回放线程（幂等：已在跑就不重复起）
    if (cacheOn_ && !replayThread_.joinable()) {
        stop_ = false;
        replayThread_ = std::thread(&MqttPublisher::replayLoop, this);
    }
    return true;
}

void MqttPublisher::connect() {
    std::string err;
    if (!tryConnect(&err))
        throw std::runtime_error("MQTT 连接失败: " + err);
}

void MqttPublisher::connectAsync(int retry_interval_sec) {
    if (connThread_.joinable()) return;      // 已在重试中
    stopConn_ = false;
    connThread_ = std::thread([this, retry_interval_sec]() {
        int attempt = 0;
        while (!stopConn_.load()) {
            std::string err;
            if (tryConnect(&err)) return;    // 连上即收工；之后掉线由
                                             // automatic_reconnect 接管
            ++attempt;
            spdlog::warn("MQTT 首连失败(第{}次): {} —— {}秒后重试。"
                         "本地采集/落库/监控页不受影响，数据照写本地缓存。",
                         attempt, err, retry_interval_sec);
            // 可中断等待：停止时立刻退出，不必等满一个间隔
            for (int i = 0; i < retry_interval_sec * 10 && !stopConn_.load(); ++i)
                std::this_thread::sleep_for(std::chrono::milliseconds(100));
        }
    });
}

void MqttPublisher::disconnect() {
    // ★先停首连重试线程★ 必须早于 client_->disconnect()，否则重试线程可能正在
    // connect 同一个 client_，与断开动作打架。
    if (connThread_.joinable()) {
        stopConn_ = true;
        connThread_.join();
    }
    // 再停回放线程
    if (replayThread_.joinable()) {
        stop_ = true;
        reqCv_.notify_all();
        replayThread_.join();
    }
    if (client_ && client_->is_connected()) {
        client_->disconnect()->wait();
        connected_ = false;
        spdlog::info("MQTT 已断开");
    }
}

// ── 订阅指令主题（首连 + 每次重连都要，clean_session 会清订阅）──────────────
void MqttPublisher::onConnected() {
    if (!cacheOn_) return;
    try {
        const std::string ct = cacheSnapshot().command_topic;
        client_->subscribe(ct, 1);
        spdlog::info("已订阅续传指令主题: {}", ct);
    } catch (const std::exception& e) {
        spdlog::warn("订阅指令主题失败: {}", e.what());
    }
    // ★重连后自动排空积压★ 原先只有中心下 cmd/replay 命令才补送 —— broker 在
    // 中心侧、走广域网，断连是常态；靠中心主动发现缺口再来要，边缘这边无法保证
    // 数据最终送达，而保留期照样在删。
    requestDrain();
}

// ── 收到指令：解析后入队，重活交回放线程 ────────────────────────────────────
void MqttPublisher::onCommand(const std::string& topic, const std::string& payload) {
    if (!cacheOn_ || topic != cacheSnapshot().command_topic) return;
    Req req;
    req.mode = Mode::RESUME; req.since = 0;
    try {
        auto j = json::parse(payload.empty() ? "{}" : payload);
        if (j.contains("start") && j.contains("end")) {
            req.mode  = Mode::RANGE;
            req.start = j["start"].get<std::string>();
            req.end   = j["end"].get<std::string>();
        } else if (j.contains("since")) {
            req.mode  = Mode::SINCE;
            req.since = j["since"].get<int64_t>();
        }
    } catch (const std::exception& e) {
        spdlog::warn("续传指令解析失败，按普通续传处理: {}", e.what());
    }
    {
        std::lock_guard<std::mutex> lk(reqMtx_);
        reqQ_.push_back(req);
    }
    reqCv_.notify_one();
    spdlog::info("收到续传指令 mode={}",
        req.mode==Mode::RESUME ? "resume" : req.mode==Mode::SINCE ? "since" : "range");
}

// ── 回放线程主循环 ────────────────────────────────────────────────────────────
void MqttPublisher::replayLoop() {
    while (!stop_) {
        Req req;
        {
            std::unique_lock<std::mutex> lk(reqMtx_);
            // ★带超时的等待★ 定时醒来自查一次积压：只在"连上时"排空是不够的，
            // 稳态下新数据源源不断进缓存，没人排空的话游标永远不动，
            // 水位线就一直停在原地 —— 表现是"什么都不敢删"，磁盘照样涨。
            const CacheConfig cc = cacheSnapshot();   // ★锁下拷一份再用★
            const auto period = std::chrono::seconds(
                cc.drain_interval_sec > 0 ? cc.drain_interval_sec : 30);
            reqCv_.wait_for(lk, period, [this]{ return stop_ || !reqQ_.empty(); });
            if (stop_) break;
            if (reqQ_.empty()) {                 // 超时醒来：自查积压
                lk.unlock();
                if (connected_ && cacheOn_ && cc.auto_drain)
                    doReplay({Mode::RESUME, 0, "", ""});
                continue;
            }
            req = reqQ_.front(); reqQ_.pop_front();
        }
        doReplay(req);
    }
}

void MqttPublisher::doReplay(const Req& req) {
    // ★整轮回放用同一份快照★：中途换 history_topic / chunk 会把一个 block-ack 块
    // 劈成两半——半块发到旧主题、半块发到新主题，而游标按"整块确认"推进，
    // 结果是推进了却有半块没到中心 = 静默丢数据。热改在**下一轮**回放生效。
    const CacheConfig cc = cacheSnapshot();
    const std::string& htopic = cc.history_topic;
    const int chunk = cc.replay_chunk > 0 ? cc.replay_chunk : 200;
    int64_t cursor = (req.mode == Mode::RESUME) ? cache_->sendCursor()
                   : (req.mode == Mode::SINCE)  ? req.since : 0;
    int64_t lastSent = cursor;
    int64_t count = 0;

    while (!stop_) {
        std::vector<CacheRow> rows = (req.mode == Mode::RANGE)
            ? cache_->queryRange(req.start, req.end, cursor, chunk)
            : cache_->querySince(cursor, chunk);
        if (rows.empty()) break;

        // ★★ 本块内的 token 全部确认之后，才推进游标 ★★
        //
        // 为什么按**块**等、而不是给每条建 token→行号 的映射：
        //   QoS1 的 PUBACK 是**乱序**返回的。发 1~5 若回来 1,2,3,5（4 还在飞），
        //   取 max(已确认)=5 就会把 4 当成已送达 —— 之后按保留期删掉，中心永远
        //   收不到，而且没有任何报错。这是北向的漏报。
        //   "整块确认完才推进"从结构上就是连续前缀：不可能跳过中间的缺口。
        //
        // 另外这样一来，等待发生在**回放线程**上，网络线程只管回调，
        // 不需要从 paho 的线程里去碰 SQLite（一个连接跨线程写会静默损坏库）。
        std::vector<std::pair<mqtt::delivery_token_ptr, int64_t>> inflight;
        inflight.reserve(rows.size());
        bool aborted = false;

        for (const auto& r : rows) {
            if (stop_) return;
            if (!connected_) {
                spdlog::warn("回放中断（MQTT 断开），本块 {} 条不推进游标",
                             (long long)inflight.size());
                aborted = true;
                break;
            }
            json w;
            w["cursor"] = r.id;          // 断点游标
            w["device"] = r.device_id;
            w["ts"]     = r.ts;
            w["topic"]  = r.topic;
            try { w["data"] = json::parse(r.payload); }
            catch (...) { w["data"] = r.payload; }

            auto tok = publishTracked(htopic, w.dump(), cfg_.qos);
            if (!tok) { aborted = true; break; }
            inflight.emplace_back(tok, r.id);

            std::this_thread::sleep_for(
                std::chrono::milliseconds(cc.replay_rate_ms));
        }

        // 等本块全部 PUBACK。任何一条超时/失败，整块都不算送达。
        int64_t blockLast = lastSent;
        bool allAcked = !inflight.empty();
        for (auto& [tok, id] : inflight) {
            bool ok = false;
            try {
                ok = tok->wait_for(std::chrono::milliseconds(cc.ack_timeout_ms));
            } catch (const mqtt::exception& e) {
                spdlog::warn("等待 PUBACK 异常: {}", e.what());
            }
            if (!ok) {
                spdlog::warn("PUBACK 超时(id={}), 游标停在 {} —— "
                             "该行及之后的数据视为未送达，不会被保留期删除",
                             (long long)id, (long long)blockLast);
                allAcked = false;
                break;                // ★遇到缺口立刻停★ 后面即使确认了也不算
            }
            blockLast = id;
            ++count;
        }

        if (allAcked) lastSent = blockLast;
        cursor = rows.back().id;       // 查询游标照常前进，避免死循环

        if (req.mode == Mode::RESUME) cache_->setSendCursor(lastSent);
        if (aborted || !allAcked) return;
    }

    // 结束标记
    json done;
    done["_replay"] = "done";
    done["cursor"]  = lastSent;
    done["count"]   = count;
    publish(htopic, done.dump(), cfg_.qos, false);
    if (count)
        spdlog::info("续传完成：{} 条已确认送达，末游标 {}",
                     (long long)count, (long long)lastSent);
}

// ── 实时发布 ─────────────────────────────────────────────────────────────────
void MqttPublisher::publish(const std::string& topic,
                             const std::string& payload,
                             int qos, bool retain) {
    if (!connected_) return;     // 离线丢弃（实时通道）；缓存在 publishPoints 已写
    try {
        client_->publish(mqtt::make_message(topic, payload, qos, retain));
    } catch (const mqtt::exception& e) {
        spdlog::error("MQTT 发布失败 {}: {}", topic, e.what());
    }
}

// 发布并留住 delivery token。★可靠通道专用★
// publish() 会把 token 丢掉（发完即忘），那样即使 QoS=1，确认回来了也无从对应
// 到具体哪条数据 —— 边缘就永远不知道中心收没收到。
mqtt::delivery_token_ptr MqttPublisher::publishTracked(const std::string& topic,
                                                       const std::string& payload,
                                                       int qos) {
    if (!connected_) return nullptr;
    try {
        return client_->publish(mqtt::make_message(topic, payload, qos, false));
    } catch (const mqtt::exception& e) {
        spdlog::error("MQTT 发布失败 {}: {}", topic, e.what());
        return nullptr;
    }
}

// 请求排空缓存（连上时、以及定时触发）。已有待处理请求就不重复入队。
void MqttPublisher::requestDrain() {
    if (!cacheOn_ || !cacheSnapshot().auto_drain) return;
    {
        std::lock_guard<std::mutex> lk(reqMtx_);
        for (const auto& r : reqQ_)
            if (r.mode == Mode::RESUME) return;   // 已排着，别叠
        reqQ_.push_back({Mode::RESUME, 0, "", ""});
    }
    reqCv_.notify_one();
}

void MqttPublisher::publishPoints(const DataPoints& points,
                                   const std::string& prefix,
                                   int qos, bool retain,
                                   int64_t event_warn, int64_t event_alarm) {
    std::string batch = buildBatchJson(points);

    // 1) 无条件写本地缓存（在线/离线都写），device_id=prefix；报警双掩码随行落库
    if (cacheOn_)
        cache_->store(prefix, nowIso(), prefix + "/batch", batch, event_warn, event_alarm);

    // 2) 实时发布（离线则被 publish 丢弃，best-effort）
    for (const auto& p : points)
        publish(prefix + "/" + p.name, buildPointJson(p), qos, retain);
    publish(prefix + "/batch", batch, qos, retain);
}

std::string MqttPublisher::buildPointJson(const DataPoint& p) {
    json j;
    j["name"]        = p.name;
    j["quality"]     = qualityStr(p.quality);
    j["timestamp"]   = p.timestamp;
    j["unit"]        = p.unit;
    j["description"] = p.description;
    auto v = p.toDouble();
    j["value"]     = v.has_value()  ? json(*v)  : json(nullptr);
    auto r = std::visit([](auto&& x) -> std::optional<double> {
        using T = std::decay_t<decltype(x)>;
        if constexpr (std::is_same_v<T, std::monostate>) return std::nullopt;
        else return static_cast<double>(x);
    }, p.raw_value);
    j["raw_value"] = r.has_value() ? json(*r) : json(nullptr);
    return j.dump();
}

std::string MqttPublisher::buildBatchJson(const DataPoints& pts) {
    json j;
    j["timestamp"] = nowIso();
    for (const auto& p : pts) {
        auto v = p.toDouble();
        j["points"][p.name] = {
            {"value",   v.has_value() ? json(*v) : json(nullptr)},
            {"quality", qualityStr(p.quality)},
            {"unit",    p.unit}
        };
    }
    return j.dump();
}

} // namespace industrial
