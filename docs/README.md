# 文档索引

## 当前文档

- [运行与迁移](运行与迁移.md)：新Mac初始化、环境检查、路径配置、数据搬迁与WSL准备边界。

- [数据源与采集运行说明](research/计算机论文数据源评估与接入方案.md)：当前来源、真实规模、额度、脚本和稳定采集待办的统一入口。
- [当前需求分析V0.7](requirements/需求分析说明书.md)：新增用户/管理员、公共数据审核和可恢复更新，历史V0.2保留。
- [最新决策与待同步项](requirements/最新决策与待同步项.md)：记录V0.2之后已确认和仍待验证的内容。
- [需求UML源文件](requirements/需求分析模型.drawio)
- [前期调研](research/)：历史调研材料，技术和接口结论使用前需再次核验。
- [老师要求](references/要求.md)
- [已有Hadoop部署记录](references/macOS_M5Pro_Hadoop_3.3.5_伪分布式安装与使用手册.md)：历史记录，不代表已实时复测。

## 迭代索引

| 编号 | 目标 | 状态 |
| --- | --- | --- |
| [001](iterations/001/README.md) | 数据链路验证与论文检索、领域趋势最小版本 | 已有可运行原型，业务验收待继续 |
| [002](iterations/002/数据流程验证记录.md) | 完整数据获取、跨来源关联与查询发布 | 数据链路验收通过 |
| [003](iterations/003/README.md) | 六方向300篇原文、摘要、引用与一键更新 | 完整链路验证通过，2篇原文来源不可用 |
| [004](iterations/004/README.md) | 本地阅读、公开正式版及完整可读参考文献 | 自动补全与阅读已验证，缺失和不可用逐项保留 |
| [005](iterations/005/README.md) | 用户与管理员、审核、按日更新和额度恢复 | 首条OpenAlex真实链路已验证，其他来源网页任务待接入 |
| [006](iterations/006/README.md) | 右上角账号入口、管理员导航与额度受限原因 | 56项后端、15项前端验证通过，暂停任务保留 |
| [007](iterations/007/README.md) | 账户内设置OpenAlexKey、凭据隔离与即时生效 | 65项后端、16项前端通过；真实Key与余额已验证 |
| [008](iterations/008/README.md) | Mac迁移基础、统一路径与环境诊断 | 80项后端、16项前端及真实HDFS/Spark通过；WSL未测 |
| [009](iterations/009/README.md) | 管理工作台接通预印本、参考文献与公开正式版补全 | 300篇真实归档与96项后端、24项前端验证通过；缺项逐项保留 |
| [010](iterations/010/README.md) | DBLP独立发现与Crossref登记、完整引文 | 10篇真实HDFS/Spark发布、重复新增0篇；截图论文57条引文；在线DBLP受限 |

每轮默认维护一份主记录，讲清目标、结果、问题与下一步；必要时再拆分材料，详细日志集中放在evidence。下一轮新建目录，保留已有结论。

- [管理员领域对象UML](iterations/005/assets/admin-domain.drawio.png)与[更新任务状态UML](iterations/005/assets/update-state.drawio.png)：图像包含draw.io可编辑源数据。

## 当前数据与算法工作

- [CCF映射与相关性初查](iterations/001/CCF映射与相关性初查.md)
- [算法方案与评价计划](iterations/001/算法方案与评价计划.md)

- [核心交互原型与走查](iterations/001/核心交互原型与走查.md)
- [可编辑原型流程图](iterations/001/prototype-flow.drawio)

- [分类检索与论文标签分析设计](iterations/001/分类检索与论文标签分析设计.md)：从需求、领域对象到原型与验证的OOAD增量。

- [计算机论文数据源评估与接入方案](research/计算机论文数据源评估与接入方案.md)：已整合第002—004轮实际接入结果，运行方式以此说明为准。
