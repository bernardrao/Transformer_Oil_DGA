#pragma once
/**
 * web_server.h — 边缘 HTTP 管理界面（★独立进程版★，P3·D）
 *
 * 拆分前：本类住在采集器进程里，直接读 SharedState 的内存。
 * 拆分后：三个数据源，全部是进程外的 ——
 *   ① 实时数据  = 采集器写的快照文件（SnapshotReader，inotify 唤醒，实时性没退化）
 *   ② 配置/控制 = Unix 套接字（ControlClient）
 *   ③ 诊断结论  = 只读 SQLite（stack.db，SELECT-only）
 *
 * 前端 API 契约一字未改：/api/all 的响应体就是快照文件的内容 + 两个存活字段。
 *
 * httplib.h 的 SSL/zlib/brotli 支持通过"不定义宏"来禁用（见 CMakeLists.txt）
 */

#include "config.h"
#include "snapshot_reader.h"
#include "control_client.h"
#include <atomic>
#include <memory>
#include <string>
#include <thread>

namespace httplib { class Server; struct Request; struct Response; }

namespace industrial {

class WebServer {
public:
    // cfg 是 Web 进程自己从 stack.json 读的那份，用于：监听参数、debug 根目录、
    // sysinfo 的库路径。★活配置（设备/MQTT）一律走 ControlClient 向采集器要★
    WebServer(const AppConfig& cfg);
    ~WebServer();

    void start();
    void stop();
    void join();

    //: 监听线程是否已自行结束（监听失败，或 stop() 之后）。
    //: ★主线程靠它判断"服务其实没在服务"★ —— 端口被占时 listen() 立刻返回，
    //: 不盯这个标志的话进程会一直活着而一个请求也接不了，
    //: systemd 看到的是 active，屏幕上看到的是连不上。
    bool finished() const     { return threadDone_.load(std::memory_order_acquire); }
    bool listenFailed() const { return listenFailed_.load(std::memory_order_acquire); }

private:
    AppConfig                        cfg_;
    SnapshotReader                   snap_;
    ControlClient                    ctl_;
    int                              port_;
    std::string                      bind_;
    bool                             debug_;
    std::string                      debugRoot_;
    std::unique_ptr<httplib::Server> svr_;
    std::thread                      thread_;
    bool                             tlsActive_ = false;

    // ★停机意向★ —— SSE 的 chunked provider 靠它退出，见 handleApiStream。
    // httplib 的 stop() 只关监听、**不打断已在跑的 content provider**：
    // provider 只要一直返回 true，工作线程就一直在，listen() 回不来、join() 卡死，
    // 于是 systemd 等满 TimeoutStopSec=10 再 SIGKILL，单元停在 failed ——
    // 而 failed 会掩盖真正的崩溃（"它一直是 failed 啊"）。
    // 必须在 svr_->stop() **之前**置位：provider 可能正好在两次检查之间。
    std::atomic<bool>                stopping_{false};
    std::atomic<bool>                threadDone_{false};
    std::atomic<bool>                listenFailed_{false};

    void setupRoutes();
    void handleApiAll      (const httplib::Request&, httplib::Response&);
    void handleApiStream   (const httplib::Request&, httplib::Response&);
    void handleApiStatus   (const httplib::Request&, httplib::Response&);
    void handleApiPoints   (const httplib::Request&, httplib::Response&);
    void handleApiLogs     (const httplib::Request&, httplib::Response&);
    void handleApiConfig        (const httplib::Request&, httplib::Response&);
    void handleApiConfigPut     (const httplib::Request&, httplib::Response&);
    void handleApiConfigFullGet (const httplib::Request&, httplib::Response&);
    void handleApiConfigFullPost(const httplib::Request&, httplib::Response&);
    void handleApiControl       (const httplib::Request&, httplib::Response&);
    void handleApiDiagnosis     (const httplib::Request&, httplib::Response&);
    void handleApiSysinfo       (const httplib::Request&, httplib::Response&);   // CPU/内存/DB/磁盘

    // 快照 → 对外响应体（含存活注入 / 降级）。n = 日志条数上限。
    std::string currentAllJson(int n);
};

} // namespace industrial
