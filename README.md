# 任务2.2 多源信息融合诊断模型 —— 参考实现

对应课题2任务2.2（D-S证据理论 / 贝叶斯网络 / Transformer / GNN 两级融合），
是可运行的代码骨架，不是最终产品代码。核心设计目标：**把所有需要专家知识
或实测数据标定的部分都做成显式参数**，代码结构和接口先跑通，具体数值由你
后续逐步补充。

## 文档索引

**本文档只讲任务2.2 的模型骨架**（中心侧融合算法）。全系统的其它方面各有专文：

| 文档 | 讲什么 | 什么时候看 |
|---|---|---|
| **[BUILD_AND_RUN.md](BUILD_AND_RUN.md)** | 编译、启动顺序、端口、打实施包、排障 | 想把系统跑起来 |
| **[FILES.md](FILES.md)** | **全系统每个目录/文件是干什么的** + 数据流 + 改动铁律 | 第一次接手、找不到某个功能在哪 |
| **[ALGORITHM.md](ALGORITHM.md)** | **诊断怎么判**：召回优先闸门 / 趋势判别 / 三比值 / D-S，含★哪些已验证哪些是占位★ | 要改诊断逻辑或标定参数 |
| **[ALERT_CODES.md](ALERT_CODES.md)** | 装置级**报警**双掩码位定义（边↔中心契约）、SOE 事件解码 | 做中心消费端、查报警含义 |
| **[edge_web/README.md](edge_web/README.md)** | 边缘 Web **独立进程**：为什么拆、快照/套接字两条通道、依赖方向、排障 | 改界面、查"采集器未运行"、改进程拓扑 |
| **[center_sink/README.md](center_sink/README.md)** | 中心侧消费入库（MQTT → ClickHouse）联调与生产化 | 搭中心侧 |
| **[center_web/README.md](center_web/README.md)** | 中心侧看板（Vue3+Element Plus）：一页一后端的结构、三条硬约束、OpenBridge 四主题、前端选型论证 | 改中心页面、加中心查询 |
| **[adv_edge_web/README.md](adv_edge_web/README.md)** | 边缘"高级版"（Vue3+Flask，:15681）：与基础版的分工、数据源选型、与 center_web 的三处差异 | 改边缘高级版 |
| **[adv_edge_web/UI_REFERENCE.md](adv_edge_web/UI_REFERENCE.md)** | 高级版参照的现场界面：页面清单、**数据缺口表**、竖屏约束、局放/振动存储设计、加标量点的 8 步清单 | 做边缘高级版页面、加新测点 |
| **[TODO.md](TODO.md)** | 待办 + **已完成项的决策记录与踩过的坑** | 想知道某处为什么是这样 |

> ★**报警**（装置级越限，`stack.json` 的 `alert_limits`）与**诊断**（IEC 60599 三比值，
> `config/dga_params.json`）是两回事，别混——见 ALGORITHM.md 第 10 节。

## 想直接把系统跑起来？

本文档讲的是**模型骨架**。若要跑完整的在线监测系统（模拟数据 → 采集 → 诊断 →
Web 页面），看 **[BUILD_AND_RUN.md](BUILD_AND_RUN.md)**：编译、启动顺序、端口、
打实施包、排障。

```
本仓库已按边缘/中心拆分
├── edge_datasource/    数据模拟（61850 模拟源）
├── edge_collector/     采集服务（C++）
├── edge_web/           边缘页面
├── edge_diagnose/      边缘诊断（召回优先闸门，只需 numpy）
├── center_sink/        中心接收（MQTT broker + 入库桥）
├── center_diagnose/    中心诊断（本文档这些融合算法，需 torch 栈）
├── center_web/         中心页面（Vue3+Element Plus，只读看板）
├── adv_edge_web/       边缘高级版页面（Vue3+ElementPlus+Flask，:15681）
├── shared/             两侧共用代码 ★不能有第二份★
└── config/             可调参数 dga_params.json
```

## 目录结构

```
config/dga_params.json       # ★所有可调数值★ 改它不用动代码
shared/                      # 两侧共用
├── iec60599_table.py        #   三比值查表逻辑（数值已外置）
├── ds_evidence.py           #   算法1：D-S证据理论
├── history_discriminator.py #   长周期趋势判别
└── params.py                #   参数唯一读取入口
center_diagnose/models/
├── bayesian_network.py      # 算法2：贝叶斯网络
├── transformer_model.py     # 算法3：时序Transformer
├── gnn_model.py             # 算法4：图神经网络
└── fusion.py                # 算法5：两级融合总入口
edge_diagnose/
├── models/recall_first_triage.py   # 召回优先快照闸门（边缘实际跑的）
├── models/recall_first_scheme.py
└── pipeline/{storage,service,snapshot_runner,diagnosis_main}.py
```

## 安装

```bash
pip install -r center_diagnose/requirements.txt --break-system-packages
```

> **边缘端不要装这个。** `requirements.txt` 里的 torch / torch-geometric / pgmpy
> 约 2 GB，是**中心侧**融合模型（本文档这些算法）才用的。边缘端只跑快照闸门
> （`edge_diagnose/models/recall_first_triage.py`，纯标准库），实际只需要 `numpy`——导入链上
> 用得到，判别逻辑本身一行都不用。详见 BUILD_AND_RUN.md §2.3。

## 快速验证（demo数值已填好，可直接运行完整测试）

`config/dga_params.json` 里的阈值/判据表已经填入
**演示用途的demo数值**（详见文件内注释），可以直接跑通端到端流程：

```bash
python -m center_diagnose.models.transformer_model
python -m center_diagnose.models.gnn_model
python -m shared.ds_evidence
python -m center_diagnose.models.bayesian_network
python -m center_diagnose.models.fusion
```

**完整端到端联调测试**（使用清华大学等机构开源的ETDataset真实数据 + demo构造的
故障案例，7个测试用例，含判断逻辑）：

```bash
python center_diagnose/tests/test_pipeline.py
```

测试结果与发现的问题详见配套文档《任务2.2_端到端联调测试记录.docx》，
里面如实记录了当前demo数值下测试出的问题（如证据框架不一致导致的高冲突、
部分BPA先验数值需要用真实数据重新标定等），正式上线前请先处理这些问题。

## 需要你补全/校准的部分（按优先级排序）

1. **`config/dga_params.json`**（数值已从代码外置，改配置即可，不用动代码）
   - `iec60599.fault_rules`：当前是demo阈值，参考公开DGA文献常见区间填写，
     请对照 IEC 60599 / DL/T 722 标准原文核实每一档的具体边界数值
   - 判据表：`fault_rules` 有 **6 条**判据（PD/D1/D2/T1/T2/T3）＝ **IEC 60599 Table 1 的全部**。
     ★不要再按"27 格只填了 6 格、还差 21 格"去理解★（旧文档的错误说法，已订正）：
     IEC 60599 Table 1 **本来就只有 6 个故障案例**（PD/D1/D2/T1/T2/T3），六条已全部实现，
     不存在"还有 21 格没填"。"27 格"来自**另一种表示法**——旧 IEC 599 / GB-T 7252 那种把每个
     比值量化成编码 0/1/2 的写法，3×3×3=27 个编码组合；标准在那张编码表里也**只给其中一部分
     指定了故障类型，其余是有意留空的**（＝"比值法不作判断"），不是等人去填的空格。
     `iec60599_table.py` 的文件头其实早就写明了这一点：判据含 NS 通配符，"因此没有沿用简单的
     3x3x3 网格查表"。
     比值不命中任何判据 → 返回 `None`（＝"比值法没给出倾向性结论"，**不是"确认正常"**）。
     实测 2321 条真实数据 **29.1% 落在 None**，这是比值法自身的覆盖上限，不是配置缺项。
   - `iec60599.fault_code_to_bpa`：故障编码到D-S证据理论初始信任度分配，当前是占位数值，
     测试记录里已发现这部分数值与其他证据源框架不一致导致冲突偏高，
     建议结合公司历史故障案例数据统计重新校准，而不是直接使用

2. **`config/dga_params.json` 的 `ds_evidence` 段**（代码在 `shared/ds_evidence.py`）
   - `CURRENT_JUMP_THRESHOLD` / `TEMP_TREND_THRESHOLD`：接地电流突变、油温趋势的
     判定阈值，建议直接对接任务2.1里已经做好的突变检测（CUSUM/Z-score）输出，
     而不是重新定义一套独立阈值

3. **`center_diagnose/models/bayesian_network.py`**
   - `NETWORK_EDGES`：网络因果结构，当前是一个"能跑通"的最小示例，需要对照
     标准里的因果链条重新确认
   - `CPD_TABLES`：各节点条件概率表，当前是占位数值，需要用历史数据统计或
     专家经验重新标定；样本量足够后也可以用 `pgmpy.estimators` 做参数学习

4. **`center_diagnose/models/gnn_model.py`**
   - `NODE_NAMES` / `EDGE_LIST`：图结构，必须依据任务2.1"多参量关联分析"的
     实际结论来确定边关系，不能保留示例里的图结构

5. **`center_diagnose/models/transformer_model.py`** / **`gnn_model.py`**
   - `TransformerConfig` / `GNNConfig` 里的超参数（窗口长度、特征通道数、
     类别数等），需要和实际接入的数据规模、故障标签体系对齐

## 快速验证（当前占位数值下即可运行）

以下两个模块不依赖 IEC 60599 表格，装好依赖后可以直接跑通，用来确认网络结构
没有写错：

```bash
python -m center_diagnose.models.transformer_model
python -m center_diagnose.models.gnn_model
```

以下模块需要先填好 `config/dga_params.json` 里的阈值和判据表：

```bash
python -m shared.ds_evidence
python -m center_diagnose.models.bayesian_network
python -m center_diagnose.models.fusion
```

## 关于模型权重

`center_diagnose/models/fusion.py` 里 `FusionPipeline.__init__` 目前只是构建了网络结构、随机初始化权重，
**没有加载任何训练好的参数**。Transformer 和 GNN 需要你用实际（或先用示范工程
之外的公开数据集预训练）标注数据训练后，把权重加载进去，对应代码里标了
`TODO: 加载训练好的权重` 的位置。

## 与可研报告技术附件的对应关系

本代码包里的五个模块，逐一对应此前技术附件里的"算法1～算法5"伪代码。
如果评审需要展示算法逻辑，用附件里的伪代码/流程图；如果需要实际验证或
开始训练，用这个代码包。
