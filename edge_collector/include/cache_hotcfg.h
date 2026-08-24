#pragma once
/**
 * cache_hotcfg.h — cache 段配置的**热更新判据**（纯函数，可离线回归）
 *
 * 背景：`POST /api/config/full` 长期声称 `cache` 段"立即生效"，实际
 * `MqttPublisher::cacheCfg_` 只在启动时赋值一次、无更新入口——★接口主动给出了错误
 * 保证★。实测：`replay_rate_ms` 50→0，接口回 200 +"立即生效"，吞吐仍精确停在
 * 20 行/秒（=1000/50），旧值原样在用。
 *
 * 本文件把"哪些字段能热改、哪些绝不能"固化成**纯函数**，两个理由：
 *   ① 能离线测（同 iec104_quality.h / dga_throttle.h / alert_codes.h 的一贯做法）；
 *   ② 判据只有一份，`live` 数组、热更新实现、文档都从这里取，不会三处漂移。
 *
 * ★★ 绝不能热改的三个字段，以及为什么 ★★
 *   · `max_rows`  —— 它是**环的模数**（`slot = seq % max_rows`）。运行中改它，
 *                    slot 映射整体错位：老数据被当成别的 slot 覆写、未上送的行凭空
 *                    消失，而且**没有任何报错**。这是数据丢失，不是配置不生效。
 *   · `db_path`   —— 换库＝换掉正在写的文件与 send_cursor 语境，未送达的积压直接失联。
 *   · `enabled`   —— 关掉缓存意味着销毁 DataCache，而回放线程正握着它。
 *   · `schema_locked` 同理：列集在启动时冻结，运行中改无意义（见 cache_schema.h）。
 */

#include "config.h"
#include <string>
#include <vector>

namespace industrial {

// 把 incoming 里**可热改**的字段合到 live 上；不可热改的一律保留 live 的原值。
// changed_hot / ignored_cold 供调用方打日志——★被忽略的改动必须出声★，
// 否则又变成"以为改了其实没有"。
struct CacheHotMerge {
    CacheConfig              merged;
    std::vector<std::string> changed_hot;        // 真正生效了的字段
    std::vector<std::string> ignored_cold;       // 改了但要重启才生效的字段
    std::vector<std::string> dead_unimplemented; // 改了但该字段**根本没实现**（见下）
};

inline CacheHotMerge mergeHotCacheConfig(const CacheConfig& live,
                                         const CacheConfig& incoming) {
    CacheHotMerge r;
    r.merged = live;                          // 先全盘保留，再逐个放行热字段

    auto hot_i = [&](const char* name, int CacheConfig::*f) {
        if (live.*f != incoming.*f) {
            r.merged.*f = incoming.*f;
            r.changed_hot.emplace_back(name);
        }
    };
    auto hot_b = [&](const char* name, bool CacheConfig::*f) {
        if (live.*f != incoming.*f) {
            r.merged.*f = incoming.*f;
            r.changed_hot.emplace_back(name);
        }
    };
    auto hot_s = [&](const char* name, std::string CacheConfig::*f) {
        if (live.*f != incoming.*f) {
            r.merged.*f = incoming.*f;
            r.changed_hot.emplace_back(name);
        }
    };
    auto cold = [&](const char* name, bool differs) {
        if (differs) r.ignored_cold.emplace_back(name);
    };

    // ── 可热改 ────────────────────────────────────────────────────────────────
    hot_i("replay_rate_ms",     &CacheConfig::replay_rate_ms);
    hot_i("replay_chunk",       &CacheConfig::replay_chunk);
    hot_i("ack_timeout_ms",     &CacheConfig::ack_timeout_ms);
    hot_i("drain_interval_sec", &CacheConfig::drain_interval_sec);
    hot_b("auto_drain",         &CacheConfig::auto_drain);
    hot_s("history_topic",      &CacheConfig::history_topic);       // 下一轮回放起用
    hot_s("command_topic",      &CacheConfig::command_topic);       // 需重新订阅

    // ── 不可热改（改了只记账、不生效）────────────────────────────────────────
    cold("max_rows",      live.max_rows      != incoming.max_rows);
    cold("db_path",       live.db_path       != incoming.db_path);
    cold("enabled",       live.enabled       != incoming.enabled);
    cold("schema_locked", live.schema_locked != incoming.schema_locked);

    // ── ★死字段：retention_hours 根本没实现★ ────────────────────────────────
    // 它被存进 DataCache::retention_hours_、在启动日志里打印一次，**再无任何使用**。
    // 环形缓存的保留期完全由 `max_rows` 表达（slot = seq % max_rows，写满一圈就地覆写），
    // 没有任何按小时删除的逻辑。
    // ★所以它绝不能被列为"可热改"★——那等于承认它有效，比现在更糟。
    // 归到 dead：改了照样出声，但话要说对：不是"要重启"，是"这个字段不起作用"。
    if (live.retention_hours != incoming.retention_hours)
        r.dead_unimplemented.emplace_back("retention_hours");
    return r;
}

// 供 Web 的 live/restart 清单取用，保证"接口说的"与"实际做的"同源。
inline std::vector<std::string> cacheHotFieldNames() {
    return {"cache.replay_rate_ms", "cache.replay_chunk",
            "cache.ack_timeout_ms",  "cache.drain_interval_sec", "cache.auto_drain",
            "cache.history_topic",   "cache.command_topic"};
}
inline std::vector<std::string> cacheColdFieldNames() {
    return {"cache.max_rows", "cache.db_path", "cache.enabled", "cache.schema_locked"};
}
// ★这些字段解析了、存了、但没有任何代码使用★——接口必须如实说，不能混进 restart
// 让人以为"重启就好了"。
inline std::vector<std::string> cacheDeadFieldNames() {
    return {"cache.retention_hours"};
}

} // namespace industrial
