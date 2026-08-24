// 本文件由 scripts/gen_alert_limits.py 生成，★不要手改★。
// 改阈值请改 standards/custom_limit_policy.json 的 own_limits，然后重新构建。
// ★这个头文件被 alert_codes.h 在 struct AlertLimits 内部 include★
//   每行一个成员定义；顺序无关（是具名成员，不是位置化初始化）。
//   未标定的级是 kNoLevel(NaN)，不是 0 —— 0 在 GT 方向恒成立 = 永远最高级。

    // ★warn=0.3 是本项目按实测压的，手册里没有这个数（手册三档同为
    // 0.5/1.0/2/5）★ 2321 条标注样本、放电类 772 条：warn=1 漏 136
    // 条(17.6%)/误报 3.5%；0.5 漏 125(16.2%)/4.3%；0.3 漏 116(15.0%)/5.1%；0 漏
    // 98(12.7%)/7.8%。天花板 98 条是乙炔恰好等于 0.0
    // 的样本，任何阈值都抓不到。2026-08-11 用户定 0.3
    //   手册合并：全网按 110kV 选档 → 分档表「220kV 及以下」那一行
    //   手册合并：warn=0.3 ★永不放宽★ 既有值比手册的 1 更严
    //   手册合并：alarm=1 ★永不放宽★ 既有值比手册的 2 更严
    //   手册合并：danger=2 ★永不放宽★ 既有值比手册的 3 更严
    //   手册合并：trip=5 两边一致
    AlertRule c2h2          { 0.3, 1, AlertOp::GT, 2, 5 };

    // IEEE C57.104-91；手册没有这一项
    AlertRule c2h4          { 50, 100, AlertOp::GT, 200, kNoLevel };

    // IEEE C57.104-91；手册没有这一项
    AlertRule c2h6          { 65, 100, AlertOp::GT, 150, kNoLevel };

    // IEEE C57.104-91；★手册 v2 没有这一项★，原样生效
    AlertRule ch4           { 120, 400, AlertOp::GT, 1000, kNoLevel };

    // 夹件接地电流，同上
    AlertRule clamp_current { kNoLevel, 100, AlertOp::GE, 300, kNoLevel };

    // IEEE C57.104-91。★DL/T 722 表3 对 CO
    // 根本没有绝对注意值★，别说成有国标依据。手册的 500/800 比这松，永不放宽保住
    // 350/570
    //   手册合并：全网按 110kV 选档 → 分档表「220kV 及以下」那一行
    //   手册合并：warn=350 ★永不放宽★ 既有值比手册的 500 更严
    //   手册合并：alarm=570 ★永不放宽★ 既有值比手册的 800 更严
    //   手册合并：danger=1200 手册收紧（原 1400）
    //   手册合并：trip=1600 手册给了、我们原来没有
    AlertRule co            { 350, 570, AlertOp::GT, 1200, 1600 };

    // IEEE C57.104-91。★手册明写「CO₂无硬性浓度阈值」——
    // 那是**沉默**不是**许可**★，照字面删掉是往漏报方向减覆盖，保留
    AlertRule co2           { 2500, 4000, AlertOp::GT, 10000, kNoLevel };

    // ★方向是 CO 除以 CO2，越大越坏★ 0.33 ↔ CO2/CO≈3（DL/T 722 10.2.3.1）；0.10
    // ↔ CO2/CO=10，比 722 的 7 更早报。手册标量 0.25 更严，合并后 danger=0.25
    //   手册合并：手册标量 co_over_co2.concern_above=0.25 → 第 3 级（danger）
    //   手册合并：alarm=0.1 手册这一级写 '—'，保留既有值
    //   手册合并：danger=0.25 手册收紧（原 0.33）
    AlertRule co_over_co2   { kNoLevel, 0.1, AlertOp::GT, 0.25, kNoLevel };

    // 铁芯接地电流常用参考值，★无出处★；手册没有这一项
    AlertRule core_current  { kNoLevel, 100, AlertOp::GE, 300, kNoLevel };

    // 常用参考值，★无出处★，现场须标定；手册没有这一项
    AlertRule gas_content   { 2, 3, AlertOp::GE, 5, kNoLevel };

    // IEEE C57.104-91 关键气体表；warn=100 同时是 C57.104-2019 密封式的 90
    // 分位。手册在 alarm/trip 上更严，合并后成 100/300/—/700
    //   手册合并：全网按 110kV 选档 → 分档表「220kV 及以下」那一行
    //   手册合并：warn=100 ★永不放宽★ 既有值比手册的 150 更严
    //   手册合并：alarm=300 手册收紧（原 700）
    //   手册合并：danger=1800 手册这一级写 '—'，保留既有值
    //   手册合并：trip=700 手册给了、我们原来没有
    //   手册合并：danger=1800 比 trip=700 还松 → ★置空★（这一级在 h2
    //   上没有独立阈值，越限由 trip 抓）
    AlertRule h2            { 100, 300, AlertOp::GT, kNoLevel, 700 };

    // 35 = DL/T 596-1996 运行中变压器油水分注意值（≤110kV）；25
    // 是我们更严的一级。手册 110kV 行 30/35/40/50 只在 trip 上补了 50
    //   手册合并：全网按 110kV 选档 → 分档表「110kV 及以下」那一行
    //   手册合并：warn=30 手册给了、我们原来没有
    //   手册合并：alarm=25 ★永不放宽★ 既有值比手册的 35 更严
    //   手册合并：danger=35 ★永不放宽★ 既有值比手册的 40 更严
    //   手册合并：trip=50 手册给了、我们原来没有
    //   手册合并：warn=30 比 alarm=25 还松 → ★置空★（这一级在 micro_water
    //   上没有独立阈值，越限由 alarm 抓）
    AlertRule micro_water   { kNoLevel, 25, AlertOp::GE, 35, 50 };

    // ★唯一方向相反的量（低为坏）★ 无出处；op 翻成 >= 会让油位见底也不报警
    AlertRule oil_level     { kNoLevel, 10, AlertOp::LE, 5, kNoLevel };

    // 常用参考值。★手册按冷却方式分档（ONAN 80/85/95、ONAF·ODAF
    // 70/75/85），而铭牌里没有 cooling_mode —— 没有可分档的依据，挂起★
    AlertRule oil_temp      { kNoLevel, 85, AlertOp::GE, 95, kNoLevel };

    // IEEE C57.104-91 的 TDCG 行。★TDCG = 六种可燃气含
    // CO，不是总烃★，两者并存各判各的
    AlertRule tdcg          { 720, 1920, AlertOp::GT, 4630, kNoLevel };

    // 150 有出处（DL/T 722-2014 与 GB/T 7252 的注意值）；300/500
    // 是我们的分级升级点，无出处。方向是 >= 不是 >：注意值 150 本身即达到注意
    //   手册合并：全网按 110kV 选档 → 分档表「220kV 及以下」那一行
    //   手册合并：warn=150 两边一致
    //   手册合并：alarm=300 两边一致
    //   手册合并：danger=500 手册这一级写 '—'，保留既有值
    //   手册合并：trip=700 手册给了、我们原来没有
    AlertRule total_hc      { 150, 300, AlertOp::GE, 500, 700 };

    double c2h2_detect = 0;
