// src/iec104_collector.cpp — IEC 60870-5-104 原生 socket 实现
#include "iec104_collector.h"
#include "iec104_quality.h"
#include <spdlog/spdlog.h>

#include <sys/socket.h>
#include <arpa/inet.h>
#include <netdb.h>
#include <unistd.h>
#include <cerrno>
#include <cstring>
#include <cmath>
#include <stdexcept>
#include <chrono>
#include <thread>
#include <limits>

namespace industrial {

// ── 小工具 ───────────────────────────────────────────────────────────────────
static uint32_t readLE32(const uint8_t* p) {
    return uint32_t(p[0]) | (uint32_t(p[1])<<8) | (uint32_t(p[2])<<16) | (uint32_t(p[3])<<24);
}

// ── 构造 / 析构 ───────────────────────────────────────────────────────────────
IEC104Collector::IEC104Collector(const IEC104Config& cfg) : cfg_(cfg) {}
IEC104Collector::~IEC104Collector() { disconnect(); }

// ── 连接 ─────────────────────────────────────────────────────────────────────
void IEC104Collector::connect() {
    sockfd_ = ::socket(AF_INET, SOCK_STREAM, 0);
    if (sockfd_ < 0) throw std::runtime_error("socket() 失败");

    struct timeval tv{ cfg_.timeout_sec, 0 };
    ::setsockopt(sockfd_, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    ::setsockopt(sockfd_, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    struct sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port   = htons(uint16_t(cfg_.port));

    if (::inet_pton(AF_INET, cfg_.host.c_str(), &addr.sin_addr) != 1) {
        hostent* he = ::gethostbyname(cfg_.host.c_str());
        if (!he) { ::close(sockfd_); sockfd_ = -1;
            throw std::runtime_error("无法解析主机: " + cfg_.host); }
        std::memcpy(&addr.sin_addr, he->h_addr_list[0], sizeof(in_addr));
    }

    if (::connect(sockfd_, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
        std::string e = strerror(errno);
        ::close(sockfd_); sockfd_ = -1;
        throw std::runtime_error("IEC104 连接失败 " + cfg_.host + ":"
                                 + std::to_string(cfg_.port) + " — " + e);
    }
    spdlog::info("IEC104 TCP 已连接 {}:{} CA={}", cfg_.host, cfg_.port, cfg_.common_address);

    // ★重连后必须清空旧缓存★ 否则断链前的 GOOD 值会在「已连上、新数据未到」的窗口里
    // 被 readAll 当健康返回。清空 + 置 linkAlive_ + lastGiTs_=now，新鲜度基准从此刻起。
    { std::lock_guard<std::mutex> lk(cacheMtx_); cache_.clear(); }
    lastGiTs_  = std::chrono::steady_clock::now();
    linkAlive_ = true;

    running_ = true;
    recvThread_ = std::thread(&IEC104Collector::recvLoop, this);

    sendStartDT();
    std::this_thread::sleep_for(std::chrono::milliseconds(400));
    sendGI();
    std::this_thread::sleep_for(std::chrono::milliseconds(600));
}

// ── 断开 ─────────────────────────────────────────────────────────────────────
void IEC104Collector::disconnect() {
    running_ = false;
    if (sockfd_ >= 0) {
        ::shutdown(sockfd_, SHUT_RDWR);
        ::close(sockfd_);
        sockfd_ = -1;
    }
    if (recvThread_.joinable()) recvThread_.join();
    spdlog::info("IEC104 已断开");
}

// ── 读所有点 ─────────────────────────────────────────────────────────────────
DataPoints IEC104Collector::readAll() {
    sendGI();
    const auto giTs = std::chrono::steady_clock::now();   // 本轮总召唤时刻
    std::this_thread::sleep_for(
        std::chrono::milliseconds(int(cfg_.poll_interval * 400)));

    // ★漏报闸门★ 只有「链路活 + 本轮（含一轮宽限）刷新过」的点才可能是 GOOD；否则 BAD。
    // 断链后 recvLoop 已把 linkAlive_ 置 false → 这里全 BAD → main.cpp 连续 N 轮 good==0
    // 触发重连。绝不再把断链前的旧 GOOD 顶着新时间戳当健康返回（那就是稳定伪造健康数据）。
    const bool alive       = linkAlive_.load();
    const auto freshCutoff = lastGiTs_;   // 上一轮 GI = 新鲜度下限（给一轮宽限，防抖）

    DataPoints result;
    result.reserve(cfg_.points.size());

    std::lock_guard<std::mutex> lk(cacheMtx_);
    for (const auto& pt : cfg_.points) {
        DataPoint dp;
        dp.name        = pt.name;
        dp.unit        = pt.unit;
        dp.description = pt.description;
        dp.timestamp   = nowIso();

        auto it = cache_.find(pt.ioa);
        const bool hit = (it != cache_.end());
        if (hit) {
            // 值照填（便于前端「红框旧值」显示），但质量由闸门定夺 —— BAD 值不会被
            // DgaWriter 当健康入库（召回安全），也不会计入 good 触发不了重连。
            double eng = applyScale(it->second.value, pt.scale, pt.offset);
            dp.value     = static_cast<float>(eng);
            dp.raw_value = static_cast<float>(it->second.value);
        }
        dp.quality = iec104DecideQuality(
            hit, hit ? it->second.flags : uint8_t(0), alive,
            hit ? it->second.ts : std::chrono::steady_clock::time_point{}, freshCutoff);

        spdlog::debug("  IEC104 {} IOA={} = {} q={}", pt.name, pt.ioa,
                      dp.toDouble().value_or(std::numeric_limits<double>::quiet_NaN()),
                      qualityStr(dp.quality));
        result.push_back(std::move(dp));
    }
    lastGiTs_ = giTs;   // 供下一轮作新鲜度下限

    int good = 0;
    for (auto& p : result) if (p.quality == Quality::GOOD) ++good;
    if (good == 0)
        spdlog::warn("IEC104 采集: 0/{} 点 GOOD（链路{}）", result.size(),
                     alive ? "在但数据陈旧" : "已断开");
    else
        spdlog::info("IEC104 采集: {}/{} 点 GOOD", good, result.size());
    return result;
}

// ── 发送原语 ─────────────────────────────────────────────────────────────────
void IEC104Collector::sendStartDT() {
    uint8_t f[] = {0x68, 0x04, 0x07, 0x00, 0x00, 0x00};
    if (sendRaw(f, sizeof(f))) spdlog::debug("IEC104 → STARTDT_ACT");
}

void IEC104Collector::sendGI() {
    // C_IC_NA_1 TypeID=100, COT=6(激活), QOI=20
    uint8_t ca_lo = uint8_t(cfg_.common_address & 0xFF);
    uint8_t ca_hi = uint8_t((cfg_.common_address >> 8) & 0xFF);
    uint8_t c0 = uint8_t((sendSeq_ << 1) & 0xFF);
    uint8_t c1 = uint8_t((sendSeq_ >> 7) & 0xFF);
    uint8_t c2 = uint8_t((recvSeq_ << 1) & 0xFF);
    uint8_t c3 = uint8_t((recvSeq_ >> 7) & 0xFF);
    ++sendSeq_;
    uint8_t asdu[] = {0x64,0x01,0x06,0x00, ca_lo,ca_hi, 0x00,0x00,0x00, 0x14};
    uint8_t frame[6 + sizeof(asdu)];
    frame[0]=0x68; frame[1]=uint8_t(4+sizeof(asdu));
    frame[2]=c0; frame[3]=c1; frame[4]=c2; frame[5]=c3;
    std::memcpy(frame+6, asdu, sizeof(asdu));
    if (sendRaw(frame, sizeof(frame))) spdlog::debug("IEC104 → 总召唤");
}

void IEC104Collector::sendSFrame() {
    uint8_t c2 = uint8_t((recvSeq_ << 1) & 0xFF);
    uint8_t c3 = uint8_t((recvSeq_ >> 7) & 0xFF);
    uint8_t f[] = {0x68,0x04,0x01,0x00,c2,c3};
    sendRaw(f, sizeof(f));
}

void IEC104Collector::sendTestFrCon() {
    uint8_t f[] = {0x68,0x04,0x83,0x00,0x00,0x00};
    sendRaw(f, sizeof(f));
}

bool IEC104Collector::sendRaw(const uint8_t* data, size_t len) {
    if (sockfd_ < 0) return false;
    bool ok = ::send(sockfd_, data, len, MSG_NOSIGNAL) > 0;
    if (!ok) linkAlive_ = false;   // 发送失败也是断链信号（发送成功不算，死 socket 会缓冲）
    return ok;
}

bool IEC104Collector::recvExact(uint8_t* buf, size_t len) {
    size_t got = 0;
    while (got < len && running_) {
        ssize_t n = ::recv(sockfd_, buf+got, len-got, 0);
        if (n <= 0) return false;
        got += size_t(n);
    }
    return got == len;
}

// ── 接收主循环 ────────────────────────────────────────────────────────────────
void IEC104Collector::recvLoop() {
    spdlog::debug("IEC104 接收线程启动");
    while (running_ && sockfd_ >= 0) {
        uint8_t hdr[2];
        if (!recvExact(hdr, 2)) {
            if (running_) spdlog::warn("IEC104 连接断开");
            linkAlive_ = false;   // ★断链立即标记★ 让下一次 readAll 全 BAD → 触发重连
            break;
        }
        linkAlive_ = true;        // 收到任一帧即证明链路活着（比发送成功更可靠）
        if (hdr[0] != 0x68) continue;
        uint8_t len = hdr[1];
        if (len < 4) continue;
        std::vector<uint8_t> body(len);
        if (!recvExact(body.data(), len)) break;
        parseAPDU(body.data(), len);
    }
    spdlog::debug("IEC104 接收线程退出");
}

// ── 解析 APDU ─────────────────────────────────────────────────────────────────
void IEC104Collector::parseAPDU(const uint8_t* body, size_t len) {
    if (len < 4) return;
    uint8_t c0 = body[0];

    if (c0 & 0x01) {
        if ((c0 & 0x03) == 0x03) {
            // U帧
            if (c0 == 0x0B) spdlog::debug("IEC104 ← STARTDT_CON");
            else if (c0 == 0x43) sendTestFrCon(); // TESTFR_ACT → CON
        }
        // S帧：忽略
        return;
    }

    // I帧
    if (len < 6) return;
    uint16_t ns = uint16_t((body[0] >> 1) | (body[1] << 7));
    recvSeq_ = uint16_t(ns + 1);
    sendSFrame();

    if (len > 4) parseASDU(body + 4, len - 4);
}

// ── 解析 ASDU ─────────────────────────────────────────────────────────────────
void IEC104Collector::parseASDU(const uint8_t* asdu, size_t len) {
    if (len < 6) return;
    uint8_t typeId   = asdu[0];
    uint8_t vsq      = asdu[1];
    int     numElem  = vsq & 0x7F;
    // bool sq       = (vsq >> 7) & 1;

    size_t off = 6; // 跳过 TypeID VSQ COT ORG CA(2B)
    for (int i = 0; i < numElem && off + 3 <= len; ++i) {
        int ioa = int(asdu[off]) | (int(asdu[off+1])<<8) | (int(asdu[off+2])<<16);
        off += 3;
        if (off >= len) break;
        auto e = decodeElement(typeId, asdu + off, len - off);
        if (e.valid) {
            std::lock_guard<std::mutex> lk(cacheMtx_);
            cache_[ioa] = {e.value, e.flags, std::chrono::steady_clock::now()};
            spdlog::debug("  IEC104 ← IOA={} type={} val={:.4f}", ioa, typeId, e.value);
        }
        off += size_t(e.consumed);
    }
}

// ── 元素解码 ─────────────────────────────────────────────────────────────────
IEC104Collector::ElemResult
IEC104Collector::decodeElement(uint8_t tid, const uint8_t* d, size_t avail) {
    ElemResult r;
    switch (tid) {
        case 1:  // M_SP_NA_1  单点遥信
            if (avail < 1) break;
            r.value = (d[0] & 0x01) ? 1.0 : 0.0;
            r.flags = (d[0] >> 4) & 0x0F;
            r.consumed = 1; r.valid = true; break;

        case 3:  // M_DP_NA_1  双点遥信
            if (avail < 1) break;
            r.value = double(d[0] & 0x03);
            r.flags = (d[0] >> 4) & 0x0F;
            r.consumed = 1; r.valid = true; break;

        case 11: // M_ME_NB_1  规一化值 2B+QDS
            if (avail < 3) break;
            { int16_t v; std::memcpy(&v, d, 2);
              r.value = double(v) / 32767.0; }
            r.flags = d[2];
            r.consumed = 3; r.valid = true; break;

        case 13: // M_ME_NC_1  短浮点 4B+QDS
            if (avail < 5) break;
            { float v; std::memcpy(&v, d, 4); r.value = double(v); }
            r.flags = d[4];
            r.consumed = 5; r.valid = true; break;

        case 15: // M_IT_NA_1  累计量 4B+SCQ
            if (avail < 5) break;
            r.value    = double(readLE32(d) & 0x00FFFFFFu);
            r.flags    = d[4];
            r.consumed = 5; r.valid = true; break;

        default:
            r.consumed = 1; break;
    }
    return r;
}

double IEC104Collector::applyScale(double raw, float scale, float offset) {
    return raw * scale + offset;
}

Quality IEC104Collector::flagsToQuality(uint8_t flags) {
    return iec104FlagsToQuality(flags);   // 定义在 iec104_quality.h，与 readAll 用同一套判据
}

} // namespace industrial
