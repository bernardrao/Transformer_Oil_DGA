// control_client.cpp — Unix 域套接字控制通道客户端

#include "control_client.h"
#include <spdlog/spdlog.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>
#include <cerrno>
#include <cstring>

namespace industrial {

ctrl::Reply ControlClient::call(const std::string& verb,
                                const nlohmann::json& args) const {
    ctrl::Reply r;
    const std::string path = controlSockPath(rt_.dir);

    int fd = ::socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) {
        r.error = std::string("socket() 失败: ") + strerror(errno);
        return r;
    }
    sockaddr_un addr{};
    addr.sun_family = AF_UNIX;
    if (path.size() >= sizeof(addr.sun_path)) {
        ::close(fd);
        r.error = "控制套接字路径过长: " + path;
        return r;
    }
    std::strncpy(addr.sun_path, path.c_str(), sizeof(addr.sun_path) - 1);

    timeval tv{3, 0};
    ::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    ::setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    if (::connect(fd, (sockaddr*)&addr, sizeof(addr)) != 0) {
        int e = errno;
        ::close(fd);
        // ENOENT / ECONNREFUSED = 采集器没在跑。这是最常见的情况，说人话。
        r.error = (e == ENOENT || e == ECONNREFUSED)
                    ? "采集器未运行（控制通道 " + path + " 连不上）"
                    : std::string("连接控制通道失败: ") + strerror(e);
        spdlog::warn("[control] {}", r.error);
        return r;
    }

    const std::string req = ctrl::encodeRequest(verb, args);
    size_t sent = 0;
    while (sent < req.size()) {
        ssize_t n = ::send(fd, req.data() + sent, req.size() - sent, MSG_NOSIGNAL);
        if (n <= 0) { ::close(fd); r.error = "发送请求失败"; return r; }
        sent += (size_t)n;
    }

    std::string line;
    char buf[4096];
    ssize_t n;
    while ((n = ::recv(fd, buf, sizeof(buf), 0)) > 0) {
        line.append(buf, (size_t)n);
        if (line.find('\n') != std::string::npos) break;
        if (line.size() > 8u * 1024 * 1024) break;
    }
    ::close(fd);

    auto nl = line.find('\n');
    r = ctrl::decodeReply(nl == std::string::npos ? line : line.substr(0, nl));
    if (!r.ok && !r.error.empty()) spdlog::warn("[control] {} 失败: {}", verb, r.error);
    return r;
}

} // namespace industrial
