// cache_hotcfg_test.cpp — cache 段热更新判据回归（纯函数）
//
// 编译：make cache_hotcfg_test && ./cache_hotcfg_test
//
// ★守住三条★
//  ① 可热改的字段真的被应用了（否则又回到"接口说生效、实际没生效"）；
//  ② ★不可热改的字段绝不能被偷偷应用★——尤其 max_rows，它是环的模数，
//     运行中改会让 slot 映射整体错位、未上送的行凭空消失且无报错；
//  ③ 被忽略的改动**必须出现在告警清单里**。静默忽略 = 换个姿势重演老问题。

#include "cache_hotcfg.h"
#include <algorithm>
#include <cstdio>
#include <string>

using namespace industrial;

static int g_pass = 0, g_fail = 0;
static void chk(bool cond, const char* what) {
    if (cond) ++g_pass;
    else { ++g_fail; std::printf("  ✗ %s\n", what); }
}
static bool has(const std::vector<std::string>& v, const std::string& s) {
    return std::find(v.begin(), v.end(), s) != v.end();
}

int main() {
    std::printf("── cache 热更新判据回归 ──\n");

    CacheConfig live;                       // 运行中的那份
    live.enabled = true;  live.db_path = "/data/stack.db";
    live.max_rows = 3000000;  live.retention_hours = 168;
    live.replay_rate_ms = 50; live.replay_chunk = 200;
    live.ack_timeout_ms = 15000; live.drain_interval_sec = 30;
    live.auto_drain = true;
    live.history_topic = "st01/history"; live.command_topic = "st01/cmd/replay";
    live.schema_locked = false;

    // ① 什么都没改 → 三个清单都空
    {
        auto r = mergeHotCacheConfig(live, live);
        chk(r.changed_hot.empty() && r.ignored_cold.empty()
            && r.dead_unimplemented.empty(), "①无改动时三个清单都空");
    }

    // ② 热字段逐个生效
    {
        CacheConfig in = live;
        in.replay_rate_ms = 0;
        in.replay_chunk = 500;
        in.ack_timeout_ms = 30000;
        in.drain_interval_sec = 10;
        in.auto_drain = false;
        auto r = mergeHotCacheConfig(live, in);
        chk(r.merged.replay_rate_ms     == 0,     "②replay_rate_ms 生效");
        chk(r.merged.replay_chunk       == 500,   "②replay_chunk 生效");
        chk(r.merged.ack_timeout_ms     == 30000, "②ack_timeout_ms 生效");
        chk(r.merged.drain_interval_sec == 10,    "②drain_interval_sec 生效");
        chk(r.merged.auto_drain         == false, "②auto_drain 生效");
        chk(r.changed_hot.size() == 5,            "②五项都记进 changed_hot");
        chk(r.ignored_cold.empty(),               "②没有误报冷字段");
    }

    // ③ ★冷字段绝不能被应用★（这是数据安全，不是配置洁癖）
    {
        CacheConfig in = live;
        in.max_rows      = 999;             // 环模数：改了 = 静默丢数据
        in.db_path       = "/tmp/other.db"; // 换库 = 积压失联
        in.enabled       = false;           // 关缓存 = 销毁回放线程正握着的对象
        in.schema_locked = true;
        auto r = mergeHotCacheConfig(live, in);
        chk(r.merged.max_rows      == 3000000,        "★③max_rows 保持原值（环模数不可变）★");
        chk(r.merged.db_path       == "/data/stack.db","★③db_path 保持原值★");
        chk(r.merged.enabled       == true,            "★③enabled 保持原值★");
        chk(r.merged.schema_locked == false,           "★③schema_locked 保持原值★");
        chk(has(r.ignored_cold, "max_rows"),      "★③max_rows 出现在告警清单★");
        chk(has(r.ignored_cold, "db_path"),       "③db_path 出现在告警清单");
        chk(has(r.ignored_cold, "enabled"),       "③enabled 出现在告警清单");
        chk(has(r.ignored_cold, "schema_locked"), "③schema_locked 出现在告警清单");
        chk(r.changed_hot.empty(),                "③没有把冷字段误记成已生效");
    }

    // ④ ★retention_hours 是死字段★——既不能算 live，也不能算"重启就好"
    {
        CacheConfig in = live;
        in.retention_hours = 720;
        auto r = mergeHotCacheConfig(live, in);
        chk(has(r.dead_unimplemented, "retention_hours"),
            "★④retention_hours 归入'根本没实现'，不是 hot 也不是 cold★");
        chk(!has(r.changed_hot, "retention_hours"),  "④不得声称已生效");
        chk(!has(r.ignored_cold, "retention_hours"), "④不得声称'重启就好'（重启也没用）");
    }

    // ⑤ 主题变更是热字段（换主题要重订阅，但值本身可热改）
    {
        CacheConfig in = live;
        in.command_topic = "st01/cmd/replay2";
        in.history_topic = "st01/history2";
        auto r = mergeHotCacheConfig(live, in);
        chk(r.merged.command_topic == "st01/cmd/replay2", "⑤command_topic 生效");
        chk(r.merged.history_topic == "st01/history2",    "⑤history_topic 生效");
        chk(r.changed_hot.size() == 2,                    "⑤两项都记账");
    }

    // ⑥ 冷热混改：热的生效、冷的原封不动，两边各自记账
    {
        CacheConfig in = live;
        in.replay_rate_ms = 5;              // 热
        in.max_rows       = 42;             // 冷
        in.retention_hours = 1;             // 死
        auto r = mergeHotCacheConfig(live, in);
        chk(r.merged.replay_rate_ms == 5,       "⑥混改：热的生效");
        chk(r.merged.max_rows == 3000000,       "★⑥混改：冷的仍然原封不动★");
        chk(r.changed_hot.size() == 1 && r.ignored_cold.size() == 1
            && r.dead_unimplemented.size() == 1, "⑥三个清单各记各的");
    }

    // ⑦ 清单函数与 merge 行为一致（接口回给前端的 live 数组从这里取，不能各说各话）
    {
        auto hot = cacheHotFieldNames();
        chk(!has(hot, "cache.max_rows"),        "★⑦对外的 live 清单里没有 max_rows★");
        chk(!has(hot, "cache.retention_hours"), "★⑦对外的 live 清单里没有死字段★");
        chk(has(hot, "cache.replay_rate_ms"),   "⑦replay_rate_ms 在 live 清单里");
        chk(has(cacheColdFieldNames(), "cache.max_rows"), "⑦max_rows 在 restart 清单里");
        chk(has(cacheDeadFieldNames(), "cache.retention_hours"), "⑦死字段单列一类");
    }

    std::printf("── 通过 %d / 失败 %d ──\n", g_pass, g_fail);
    if (g_fail == 0) std::printf("自测通过 %d/%d\n", g_pass, g_pass);
    return g_fail == 0 ? 0 : 1;
}
