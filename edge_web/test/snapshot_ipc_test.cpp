// snapshot_ipc_test.cpp — 采集器↔Web 契约的纯函数回归（P3·D）
//
// 编译：make snapshot_ipc_test && ./snapshot_ipc_test
// 覆盖：路径拼接、存活判据、控制协议编解码、快照存活注入与降级视图。
// ★重点是"采集器不在时绝不显示成正常"★——这条与 alert_codes.h 的
//   "缺失/坏质量绝不当正常置位" 是同一条铁律在展示层的落点。

#include "snapshot_ipc.h"
#include "snapshot_reader.h"
#include <cassert>
#include <cstdio>
#include <string>

using namespace industrial;
using json = nlohmann::json;

static int g_pass = 0, g_fail = 0;
static void chk(bool cond, const char* what) {
    if (cond) { ++g_pass; }
    else      { ++g_fail; std::printf("  ✗ %s\n", what); }
}

int main() {
    std::printf("── snapshot_ipc 回归 ──\n");

    // ① 路径拼接：临时文件必须与目标同目录，否则 rename 跨文件系统不再原子
    {
        const std::string d = "/run/ic";
        chk(snapshotPath(d)    == "/run/ic/snapshot.json",       "①快照路径");
        chk(controlSockPath(d) == "/run/ic/control.sock",        "①套接字路径");
        auto tmp = snapshotTmpPath(d);
        chk(tmp.rfind(d + "/", 0) == 0,                          "①临时文件同目录(rename 原子性前提)");
        chk(tmp != snapshotPath(d),                              "①临时文件不与目标同名");
    }

    // ② 存活判据：★不存在 / 过期都判为"不在"★
    {
        chk(collectorAlive(0, 30)      == true,  "②刚写的快照=活");
        chk(collectorAlive(30, 30)     == true,  "②恰好等于阈值仍算活");
        chk(collectorAlive(30.1, 30)   == false, "②超阈值=不在");
        chk(collectorAlive(-1, 30)     == false, "★②文件不存在=不在，不是'正常'★");
        chk(collectorAlive(-1, 100000) == false, "★②阈值再大也救不了'文件不存在'★");
    }

    // ③ 控制协议：编码→解码往返
    {
        auto wire = ctrl::encodeRequest(ctrl::kControl, json{{"action","pause"}});
        chk(!wire.empty() && wire.back() == '\n',                "③请求以换行结尾(行分帧)");
        auto req = ctrl::decodeRequest(wire.substr(0, wire.size()-1));
        chk(req.valid,                                          "③请求可解");
        chk(req.verb == ctrl::kControl,                         "③verb 往返一致");
        chk(req.args.value("action", std::string()) == "pause", "③args 往返一致");
    }

    // ④ 坏请求不能被当成好请求
    {
        chk(!ctrl::decodeRequest("这不是 JSON").valid,          "④非 JSON 判无效");
        chk(!ctrl::decodeRequest(R"({"args":{}})").valid,       "④缺 verb 判无效");
        chk(!ctrl::decodeRequest("").valid,                     "④空串判无效");
    }

    // ⑤ 响应编解码；★失败必须带原因★
    {
        auto ok = ctrl::decodeReply(ctrl::encodeOk(json{{"full", json::object()}}));
        chk(ok.ok,                          "⑤成功响应可解");
        chk(ok.data.contains("full"),       "⑤data 往返一致");

        auto er = ctrl::decodeReply(ctrl::encodeErr("配置非法"));
        chk(!er.ok,                         "⑤失败响应 ok=false");
        chk(er.error == "配置非法",          "⑤错误原因保留");

        auto empty = ctrl::decodeReply("");
        chk(!empty.ok,                      "★⑤空响应绝不当成功★");
        chk(!empty.error.empty(),           "⑤空响应也要给原因");

        auto junk = ctrl::decodeReply("<html>500</html>");
        chk(!junk.ok,                       "★⑤垃圾响应绝不当成功★");
    }

    // ⑥ 存活注入：新鲜快照原样透传 + 两个新字段
    {
        json snap;
        snap["status"] = {{"running", true}, {"total_polls", 42}};
        snap["points"] = {{"dev1", json::array({json{{"name","h2"},{"value",1.5}}})}};
        snap["logs"]   = json::array();

        auto out = json::parse(SnapshotReader::withLiveness(snap.dump(), true, 1.0));
        chk(out["status"]["collector_alive"] == true,   "⑥活时 collector_alive=true");
        chk(out["status"]["running"]        == true,    "⑥活时 running 原样");
        chk(out["status"]["total_polls"]    == 42,      "⑥活时统计原样");
        chk(out["points"]["dev1"].size()    == 1,       "⑥活时测点原样透传");
        chk(out["status"]["snapshot_age_s"] == 1.0,     "⑥带出快照年龄");
    }

    // ⑦ ★快照过期：绝不把陈旧数据当成当前值显示★
    //    场景：采集器被 kill -9，来不及删快照，文件还留在那儿。
    {
        json snap;
        snap["status"] = {{"running", true}, {"total_polls", 42}};
        snap["points"] = {{"dev1", json::array({json{{"name","h2"},{"value",1.5}}})}};
        snap["logs"]   = json::array();

        auto out = json::parse(SnapshotReader::withLiveness(snap.dump(), false, 900.0));
        chk(out["status"]["collector_alive"] == false,  "★⑦过期 → collector_alive=false★");
        chk(out["status"]["running"]        == false,   "★⑦过期 → running 强制 false★");
        chk(out["points"].empty(),                      "★⑦过期 → 测点清空，不显示陈旧值★");
    }

    // ⑧ 快照损坏（理论上不该发生：写侧原子替换）也不能吐半截
    {
        auto out = json::parse(SnapshotReader::withLiveness("{\"status\":{\"run", true, 0));
        chk(out["status"]["collector_alive"] == false,  "⑧坏 JSON → 判不在");
        chk(out["points"].empty(),                      "⑧坏 JSON → 无测点");
    }

    // ⑨ 降级视图：没有采集器时的样子。★不能编造零值★
    {
        RuntimeConfig rt;
        rt.dir = "/tmp/ic_test_nonexistent_dir";
        SnapshotReader r(rt);

        auto v = r.read();
        chk(!v.ok,                  "⑨目录不存在 → 读不到");
        chk(v.age_s < 0,            "⑨不存在用 age<0 表示");
        chk(!v.alive,               "⑨不存在 → 不活");

        auto out = json::parse(r.degradedJson("快照文件不存在"));
        chk(out["status"]["collector_alive"] == false, "⑨降级 collector_alive=false");
        chk(out["status"]["running"]        == false,  "⑨降级 running=false");
        chk(out["points"].empty(),                     "★⑨降级 points 为空，不是 0 值★");
        chk(out["logs"].size() == 1,                   "⑨降级带一条说明日志");
        chk(out["logs"][0]["level"] == "ERROR",        "⑨说明日志是 ERROR 级");
    }

    std::printf("── 通过 %d / 失败 %d ──\n", g_pass, g_fail);
    if (g_fail == 0) std::printf("自测通过 %d/%d\n", g_pass, g_pass);
    return g_fail == 0 ? 0 : 1;
}
