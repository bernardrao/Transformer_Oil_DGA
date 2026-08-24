// src/io_transport.cpp — 串口 / TCP 传输实现（POSIX，无外部依赖）
#include "io_transport.h"

#include <cerrno>
#include <cstring>
#include <stdexcept>
#include <string>

// ── POSIX 头文件 ──────────────────────────────────────────────────────────────
#include <fcntl.h>
#include <termios.h>
#include <unistd.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <netdb.h>

namespace industrial {

// ═════════════════════════════════════════════════════════════════════════════
// SerialTransport
// ═════════════════════════════════════════════════════════════════════════════

SerialTransport::SerialTransport(const std::string& port, int baud)
    : port_(port), baud_(baud) {}

int SerialTransport::baudConstant(int baud) {
    switch (baud) {
        case   1200: return B1200;
        case   2400: return B2400;
        case   4800: return B4800;
        case   9600: return B9600;
        case  19200: return B19200;
        case  38400: return B38400;
        case  57600: return B57600;
        case 115200: return B115200;
        default:     return B9600;
    }
}

void SerialTransport::open() {
    fd_ = ::open(port_.c_str(), O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (fd_ < 0)
        throw std::runtime_error("无法打开串口 " + port_ + ": " + strerror(errno));

    struct termios tty{};
    if (tcgetattr(fd_, &tty) != 0) {
        ::close(fd_); fd_ = -1;
        throw std::runtime_error("tcgetattr 失败: " + std::string(strerror(errno)));
    }

    cfsetispeed(&tty, baudConstant(baud_));
    cfsetospeed(&tty, baudConstant(baud_));

    // 8N1 原始模式
    tty.c_cflag &= ~(PARENB | CSTOPB | CSIZE | CRTSCTS);
    tty.c_cflag |=  (CS8 | CREAD | CLOCAL);
    tty.c_lflag &= ~(ICANON | ECHO | ECHOE | ISIG);
    tty.c_iflag &= ~(IXON | IXOFF | IXANY | ICRNL | INLCR);
    tty.c_oflag &= ~OPOST;
    tty.c_cc[VMIN]  = 0;
    tty.c_cc[VTIME] = 0;  // 非阻塞，用 select() 控制超时

    if (tcsetattr(fd_, TCSANOW, &tty) != 0) {
        ::close(fd_); fd_ = -1;
        throw std::runtime_error("tcsetattr 失败: " + std::string(strerror(errno)));
    }
    tcflush(fd_, TCIOFLUSH);
}

void SerialTransport::close() {
    if (fd_ >= 0) { ::close(fd_); fd_ = -1; }
}

void SerialTransport::flush() {
    if (fd_ >= 0) tcflush(fd_, TCIFLUSH);
}

int SerialTransport::write(const uint8_t* data, int len) {
    if (fd_ < 0) return -1;
    int total = 0;
    while (total < len) {
        int n = ::write(fd_, data + total, len - total);
        if (n < 0) return -1;
        total += n;
    }
    tcdrain(fd_);  // 等待发送完毕（RS485 半双工需要）
    return total;
}

int SerialTransport::read(uint8_t* buf, int len, int timeout_ms) {
    if (fd_ < 0) return -1;
    int total = 0;
    while (total < len) {
        fd_set fds; FD_ZERO(&fds); FD_SET(fd_, &fds);
        struct timeval tv{ timeout_ms / 1000, (timeout_ms % 1000) * 1000 };
        int r = select(fd_ + 1, &fds, nullptr, nullptr, &tv);
        if (r <= 0) break;  // 超时或错误
        int n = ::read(fd_, buf + total, len - total);
        if (n <= 0) break;
        total += n;
    }
    return total;
}

// ═════════════════════════════════════════════════════════════════════════════
// TcpTransport
// ═════════════════════════════════════════════════════════════════════════════

TcpTransport::TcpTransport(const std::string& host, int port)
    : host_(host), port_(port) {}

void TcpTransport::open() {
    struct addrinfo hints{}, *res = nullptr;
    hints.ai_family   = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    std::string portStr = std::to_string(port_);
    if (getaddrinfo(host_.c_str(), portStr.c_str(), &hints, &res) != 0 || !res)
        throw std::runtime_error("DNS 解析失败: " + host_);

    fd_ = socket(res->ai_family, res->ai_socktype, res->ai_protocol);
    if (fd_ < 0) { freeaddrinfo(res); throw std::runtime_error("socket() 失败"); }

    // 非阻塞 connect + select 超时（5s）
    int flags = fcntl(fd_, F_GETFL, 0);
    fcntl(fd_, F_SETFL, flags | O_NONBLOCK);

    int rc = connect(fd_, res->ai_addr, res->ai_addrlen);
    freeaddrinfo(res);
    if (rc < 0 && errno != EINPROGRESS) {
        ::close(fd_); fd_ = -1;
        throw std::runtime_error("TCP 连接失败 " + host_ + ":" + portStr);
    }
    if (rc != 0) {
        fd_set wfds; FD_ZERO(&wfds); FD_SET(fd_, &wfds);
        struct timeval tv{5, 0};
        if (select(fd_ + 1, nullptr, &wfds, nullptr, &tv) <= 0) {
            ::close(fd_); fd_ = -1;
            throw std::runtime_error("TCP 连接超时 " + host_ + ":" + portStr);
        }
        int err = 0; socklen_t el = sizeof(err);
        getsockopt(fd_, SOL_SOCKET, SO_ERROR, &err, &el);
        if (err) {
            ::close(fd_); fd_ = -1;
            throw std::runtime_error("TCP 连接错误: " + std::string(strerror(err)));
        }
    }
    // 恢复阻塞 + 禁用 Nagle
    fcntl(fd_, F_SETFL, flags);
    int one = 1;
    setsockopt(fd_, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
}

void TcpTransport::close() {
    if (fd_ >= 0) { ::close(fd_); fd_ = -1; }
}

void TcpTransport::flush() {
    if (fd_ < 0) return;
    // 丢弃 socket 接收缓冲区中的残余数据
    uint8_t tmp[64];
    fd_set fds; FD_ZERO(&fds); FD_SET(fd_, &fds);
    struct timeval tv{0, 0};
    while (select(fd_ + 1, &fds, nullptr, nullptr, &tv) > 0) {
        if (recv(fd_, tmp, sizeof(tmp), 0) <= 0) break;
        FD_ZERO(&fds); FD_SET(fd_, &fds);
        tv = {0, 0};
    }
}

int TcpTransport::write(const uint8_t* data, int len) {
    if (fd_ < 0) return -1;
    int total = 0;
    while (total < len) {
        int n = send(fd_, data + total, len - total, MSG_NOSIGNAL);
        if (n < 0) return -1;
        total += n;
    }
    return total;
}

int TcpTransport::read(uint8_t* buf, int len, int timeout_ms) {
    if (fd_ < 0) return -1;
    int total = 0;
    while (total < len) {
        fd_set fds; FD_ZERO(&fds); FD_SET(fd_, &fds);
        struct timeval tv{ timeout_ms / 1000, (timeout_ms % 1000) * 1000 };
        int r = select(fd_ + 1, &fds, nullptr, nullptr, &tv);
        if (r <= 0) break;
        int n = recv(fd_, buf + total, len - total, 0);
        if (n <= 0) break;
        total += n;
    }
    return total;
}

} // namespace industrial
