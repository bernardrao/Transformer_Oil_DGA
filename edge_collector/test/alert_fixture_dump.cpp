/**
 * alert_fixture_dump.cpp — 把 dga_2321.csv 里「补充-」那些夹具行喂给
 * **采集器自己那份评估器**（alert_codes.h::evaluateAlerts），把算出来的
 * event_warn / event_alarm 以 JSON 打到 stdout。
 *
 * ★这不是一个"自测"，是给 Python 侧当权威用的★
 * adv_edge_web/common/alerts.py 是同一套判据的**第二份实现**（因为掩码按类别
 * 编码，界面要给每根柱子上色只能自己再判一次，见那个文件的开头）。两份实现
 * 之间的漂移是这套设计唯一的真风险：采集器判了告警、屏幕上画成绿色 = 漏报。
 *
 * 于是让两份实现吃**同一批数据、同一份 stack.json 阈值**，把 C++ 算出来的掩码
 * 交给 Python 侧的 cross_check() 去对账。对不上就当场失败 ——
 * 这比任何一边的自测都硬：它比的是两份实现本身，不是各自对自己的期望。
 *
 * 用法：alert_fixture_dump <stack.json> <dga_2321.csv>
 */
#include "alert_codes.h"
#include "config.h"

#include <nlohmann/json.hpp>

#include <cstdio>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

using namespace industrial;
using json = nlohmann::json;

namespace {

std::vector<std::string> splitCsv(const std::string& line) {
    std::vector<std::string> out;
    std::string cur;
    for (char c : line) {
        if (c == ',') { out.push_back(cur); cur.clear(); }
        else if (c != '\r')  cur.push_back(c);
    }
    out.push_back(cur);
    return out;
}

// ★空单元格 = 没采到，不是 0★ present=false 让评估器一路"不表态"。
AlertSignal sig(const std::string& cell) {
    AlertSignal s;
    if (cell.empty()) return s;                 // present=false, good=false
    try { s.value = std::stod(cell); } catch (...) { return s; }
    s.present = s.good = true;
    return s;
}

} // namespace

int main(int argc, char** argv) {
    if (argc < 3) {
        std::fprintf(stderr, "用法: %s <stack.json> <dga_2321.csv>\n", argv[0]);
        return 2;
    }
    // 阈值从 stack.json 走**采集器自己的解析路径**取，不另写一份解析 ——
    // 否则这个工具就成了第三份口径。
    std::ifstream cf(argv[1]);
    if (!cf) { std::fprintf(stderr, "打不开配置 %s\n", argv[1]); return 2; }
    std::stringstream cs; cs << cf.rdbuf();
    const AlertLimits lim = appConfigFromJsonString(cs.str()).alerts;

    std::ifstream df(argv[2]);
    if (!df) { std::fprintf(stderr, "打不开数据 %s\n", argv[2]); return 2; }
    std::string line;
    if (!std::getline(df, line)) return 2;
    // 去掉 UTF-8 BOM（写 CSV 时特意加的，否则 Excel 打开中文是乱码）
    if (line.size() >= 3 && (unsigned char)line[0] == 0xEF) line = line.substr(3);
    std::vector<std::string> head = splitCsv(line);

    auto col = [&](const std::vector<std::string>& r, const char* name) -> std::string {
        for (size_t i = 0; i < head.size(); ++i)
            if (head[i] == name) return i < r.size() ? r[i] : std::string();
        return std::string();
    };

    json out = json::array();
    while (std::getline(df, line)) {
        if (line.empty()) continue;
        auto r = splitCsv(line);
        std::string label = col(r, "故障类型");
        // 只跑夹具行；原始 2321 条没有 CO/CO2，喂进来只会得到一堆"不表态"
        if (label.rfind("补充-", 0) != 0) continue;

        AlertInputs in;
        in.h2   = sig(col(r, "H2"));
        in.ch4  = sig(col(r, "CH4"));
        in.c2h6 = sig(col(r, "C2H6"));
        in.c2h4 = sig(col(r, "C2H4"));
        in.c2h2 = sig(col(r, "C2H2"));
        in.co   = sig(col(r, "CO"));
        in.co2  = sig(col(r, "CO2"));
        // ★辅助量：有这些列就读，没有就保持 present=false（"不表态"，不是正常）★
        // dga_2321.csv 没有这几列 → col() 返回空 → 行为与加这段之前**完全一致**。
        // 加它们是为了让模拟源的 CSV（dga_61850_server 的 DGA_DUMP_SEC 输出）
        // 能走同一个评估器：那边油温是会动的，而油温跨 95 会置 bit24 ——
        // 少读一列就会把现场真实存在的报警位算丢，然后"验证通过"。
        in.oil_temp      = sig(col(r, "oil_temp"));
        in.oil_level     = sig(col(r, "oil_level"));
        in.micro_water   = sig(col(r, "micro_water"));
        in.gas_content   = sig(col(r, "gas_content"));
        in.core_current  = sig(col(r, "core_current"));
        in.clamp_current = sig(col(r, "clamp_current"));

        const AlertResult res = evaluateAlerts(in, lim);
        out.push_back({{"label", label},
                       {"event_warn",  res.warn},
                       {"event_alarm", res.alarm}});
    }
    std::cout << out.dump() << std::endl;
    return 0;
}
