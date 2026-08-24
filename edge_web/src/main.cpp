// edge_web/src/main.cpp — 边缘 Web 管理界面**独立进程**入口（P3·D）
//
// 与采集器的关系：单向依赖。本进程连不上采集器时照常提供服务，界面如实显示
// "采集器未运行"。★采集器绝不依赖本进程★——那会把"消除故障链"变成"新增故障链"。

#include "config.h"
#include "web_server.h"

#include <spdlog/spdlog.h>
#include <spdlog/sinks/rotating_file_sink.h>
#include <spdlog/sinks/stdout_color_sinks.h>

#include <chrono>
#include <csignal>
#include <iostream>
#include <memory>
#include <string>
#include <thread>
#include <vector>

namespace {
//: ★信号处理函数里只许置一个标志位，别的什么都不许做★
//:
//: 原来这里是 `spdlog::warn(...)` + `g_web->stop()`，而 `stop()` 内部会
//: `thread_.join()`。信号默认投递到**主线程**，而主线程此刻正阻塞在
//: `web.join()`（也就是同一个 `thread_.join()`）里 —— 于是处理函数在
//: pthread_join 中途又对同一个线程 pthread_join 一次，**死锁**。
//: 表现：SIGTERM 收到了（日志里有"收到信号 15"），进程却再也不退，
//: systemd 等满 TimeoutStopSec=10 → SIGKILL → 单元停在 failed。
//: ★而"单元长期停在 failed"会掩盖真正的崩溃★ —— 人会学会忽略它。
//:
//: 顺带：`spdlog::warn` 也不是异步信号安全的（要拿 sink 的锁），
//: 信号若正好打断一次日志写入，同样死锁。日志改到主线程里打。
//: `volatile sig_atomic_t` 是标准明文允许在处理函数里写的类型。
volatile std::sig_atomic_t g_stop = 0;

void onSignal(int sig) { g_stop = sig; }

void usage(const char* argv0) {
    std::cout <<
        "边缘 Web 管理界面（独立进程）\n"
        "用法: " << argv0 << " [选项]\n"
        "  -c, --config <path>   配置文件（默认 stack.json）★与采集器同一份★\n"
        "  -p, --port   <port>   覆盖监听端口\n"
        "      --debug           前端从磁盘实时伺服（改完刷新即可，无需重编）\n"
        "  -h, --help            显示本帮助\n";
}
}  // namespace

int main(int argc, char* argv[]) {
    std::string cfgPath = "stack.json";
    int  portOverride = 0;
    bool debugWeb     = false;

    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if ((a == "-c" || a == "--config") && i + 1 < argc)      cfgPath = argv[++i];
        else if ((a == "-p" || a == "--port") && i + 1 < argc)   portOverride = std::atoi(argv[++i]);
        else if (a == "--debug")                                 debugWeb = true;
        else if (a == "-h" || a == "--help")                   { usage(argv[0]); return 0; }
        else { std::cerr << "未知参数: " << a << "\n"; usage(argv[0]); return 1; }
    }

    industrial::AppConfig cfg;
    try { cfg = industrial::loadConfig(cfgPath); }
    catch (const std::exception& e) {
        std::cerr << "[FATAL] " << e.what() << "\n";
        return 1;
    }
    if (portOverride > 0) cfg.web.port = portOverride;
    if (debugWeb)         cfg.web.debug = true;

    // 日志单独一份，不与采集器抢同一个文件（rotating sink 多进程写会互相截断）
    try {
        std::string file = cfg.logging.file;
        auto dot = file.find_last_of('.');
        file = (dot == std::string::npos) ? file + "_web" : file.substr(0, dot) + "_web" + file.substr(dot);
        std::vector<spdlog::sink_ptr> sinks{
            std::make_shared<spdlog::sinks::stdout_color_sink_mt>(),
            std::make_shared<spdlog::sinks::rotating_file_sink_mt>(
                file, cfg.logging.max_bytes, cfg.logging.backup_count)};
        auto lg = std::make_shared<spdlog::logger>("edge_web", sinks.begin(), sinks.end());
        lg->set_level(spdlog::level::from_str(cfg.logging.level));
        lg->flush_on(spdlog::level::warn);
        spdlog::set_default_logger(lg);
    } catch (const std::exception& e) {
        std::cerr << "[WARN] 日志文件初始化失败（只输出到控制台）: " << e.what() << "\n";
    }

    if (!cfg.web.enabled) {
        // 配置里关掉了 web —— 但本进程存在的唯一目的就是提供 web。
        // ★明确退出并说清楚★，别静默空转让人以为在跑。
        spdlog::error("stack.json 里 web.enabled=false，Web 进程无事可做，退出。"
                      "（要停用请 systemctl disable edge-web）");
        return 0;
    }

    industrial::WebServer web(cfg);
    std::signal(SIGINT,  onSignal);
    std::signal(SIGTERM, onSignal);

    spdlog::info("edge_web 独立进程启动｜配置 {}｜运行时目录 {}｜快照过期阈值 {}s",
                 cfgPath, cfg.runtime.dir, cfg.runtime.stale_after_s);
    web.start();

    // ★停机编排在主线程，不在信号处理函数里★（理由见 onSignal 上面那段）
    // 同时盯 web.finished()：监听失败（端口被占）时线程会自己结束，
    // 不盯的话进程会在这里空转，systemd 看到的是"服务活着"而其实一个请求也接不了。
    while (!g_stop && !web.finished())
        std::this_thread::sleep_for(std::chrono::milliseconds(100));

    if (g_stop) spdlog::warn("收到信号 {}，正在停止 Web 服务…", (int)g_stop);
    web.stop();
    if (web.listenFailed()) {
        // ★监听失败必须非零退出★ 返回 0 的话 Restart=on-failure 不会自愈，
        // 服务就那么"正常地"死着，而端口占用往往是临时的。
        spdlog::error("Web 服务因监听失败退出");
        return 1;
    }
    spdlog::info("Web 服务已退出");
    return 0;
}
