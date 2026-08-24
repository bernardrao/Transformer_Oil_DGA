/**
 * alert_limits_dump.cpp — 把采集器**实际持有**的报警阈值以 JSON 打到 stdout。
 *
 * ★为什么需要它★
 * 同一套阈值在系统里有四份消费者：
 *   ① alert_codes.h 的 AlertLimits 默认值（配置里没有该项时的兜底）
 *   ② edge_collector/config/stack.json      模板
 *   ③ run/stack.json                        实际生效
 *   ④ edge_web/www/assets/dga.js            边缘 HMI ★编进二进制，不读配置★
 * 其中 ④ 与另外三份漂移的后果是：同一台设备的同一个值，:15680 画一种颜色、
 * :15681 画另一种。2026-08-06 一天之内手工撞见两次（total_hc 500 vs 600、
 * gas_content 5 vs 8），说明这不是偶发 —— 需要一条自动对账。
 *
 * ★为什么用序列化器而不是自己列字段★
 * 本工具不重新列一遍 AlertLimits 的字段名，而是直接走 appConfigToJsonString。
 * 自己列一份就是**第五份**口径，而它一定会在某次加字段时被漏掉 ——
 * 那正是本工具要防的那类错误。
 *
 * ★effective 必须由 C++ 算★ 不能让 Python 侧拿"③ 覆盖在 ① 上"自己合并：
 * 那是在 Python 里重写一遍 C++ 的合并语义，迟早与真实行为分叉。
 *
 * 用法：alert_limits_dump [stack.json]
 *   不给路径     只输出 defaults
 *   给了路径     输出 {"defaults":…, "effective":…}
 */
#include "config.h"

#include <nlohmann/json.hpp>

#include <fstream>
#include <iostream>
#include <sstream>
#include <string>

using namespace industrial;
using json = nlohmann::json;

namespace {

json limitsOf(const AppConfig& c) {
    // 走真正的序列化器：字段清单只有那一份
    return json::parse(appConfigToJsonString(c)).at("alert_limits");
}

}  // namespace

int main(int argc, char** argv) {
    json out;
    out["defaults"] = limitsOf(AppConfig{});      // 默认构造 = 编译期默认值

    if (argc > 1) {
        std::ifstream f(argv[1]);
        if (!f) {
            std::cerr << "打不开配置：" << argv[1] << "\n";
            return 2;
        }
        std::ostringstream ss;
        ss << f.rdbuf();
        try {
            // 解析侧本就是"默认值 + 配置覆盖"，所以这就是生效值
            out["effective"] = limitsOf(appConfigFromJsonString(ss.str()));
        } catch (const std::exception& e) {
            std::cerr << "解析配置失败：" << e.what() << "\n";
            return 2;
        }
    } else {
        out["effective"] = nullptr;
    }
    std::cout << out.dump(2) << std::endl;
    return 0;
}
