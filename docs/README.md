# 文档索引

## 当前文档

- [功能清单与验收标准（Markdown）](development/功能清单与验收标准.md)：按代码基线`3cf6806`整理188项功能和贯通操作；逐项填写本机实测，包含开发库、WSL、附加依赖与异常恢复。

- [当前概要设计V1.6（PDF）](design/overview/papertrail-overview.pdf)：导言、系统部署设计、架构设计、模块设计、数据设计、界面设计六章；[TeX源文件](design/overview/main.tex)、[九页可编辑UML与界面图](design/overview/papertrail-overview.drawio)、[构建方法](design/overview/README.md)。正式文档统一采用宋体TeX/PDF。

- [组员大数据与算法验证任务书（单人版）](iterations/023/README.md)：检索、主题/热点任务、300篇协作样本与可运行代码验收。

- [开发交接手册（PDF）](development/papertrail-wsl-handoff.pdf) · [LaTeX源文件](development/wsl-handoff.tex)：项目上下文、模块入口、Windows＋WSL 2启动与数据迁移验收。
- [运行与迁移](运行与迁移.md)：Windows＋WSL 2启动、新版前端构建、SciBERT模型交接、可选服务和迁移。
- [Windows版建仓记录](iterations/115/README.md)：GitHub版本基线、验收和操作边界。

- [数据源与采集运行说明](research/计算机论文数据源评估与接入方案.md)：当前来源、真实规模、额度、脚本和稳定采集待办的统一入口。
- [当前需求分析V0.15](requirements/需求分析说明书.md)：新增用户/管理员、公共数据审核和可恢复更新，历史V0.2保留。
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

| [011](iterations/011/README.md) | 统一论文模型、融合与采集复用 | 1099篇安全登记；真实缓存HDFS/Spark重放；页面改版待下一轮 |

| [012](iterations/012/README.md) | 一键更新中心、自动分批及统一执行记录 | 121项后端、30项前端通过；真实旧任务浏览器验收 |

| [013](iterations/013/README.md) | 空库年份建库、统一分区与每日衔接 | 小样本验收，旧试验库停用；全量留给用户启动 |

| [014](iterations/014/README.md) | 收录精准度、日期可靠性及只读缓存核查 | 80条实际隔离发布：64通过、5过滤、11待核实；全量保持暂停 |

| [015](iterations/015/README.md) | 固定大小分批发布、逐批恢复与历史分页 | 真实12条两批HDFS/Spark通过；当前缓存100条、累计5100条任务保持暂停 |

| [016](iterations/016/README.md) | 数据管理、任务删除、文件回收与恢复 | 隔离SQLite/本地/HDFS/Spark及网页小样本通过；正式数据保留 |

| [017](iterations/017/README.md) | 旧数据可恢复清理与2023年建库前检查 | 工作库与任务归零，环境及3条真实来源探测通过；全量留给用户，永久清理待确认 |

| [018](iterations/018/README.md) | 共享书目、独立调度、缺项恢复与运行指标 | 190项后端、40项前端及真实HDFS/Spark小样本通过；11407篇与暂停状态保留 |

| [019](iterations/019/README.md) | 运行任务审查与数据渠道规则核验 | 只读审查；记录数据库锁/暂停/占用回收与全文规则缺口，待修复；185项后端、40项前端通过 |

| [020](iterations/020/README.md) | 数据库并发、暂停恢复与发表日期精度 | 213项后端、41项前端及年/月/日隔离页面通过；原63张业务表与暂停状态保留 |

| [021](iterations/021/README.md) | 参考文献主列表与折叠的来源核对依据 | 文案和结构已更新；41项前端及默认折叠/展开隔离页面验收通过 |

| [022](iterations/022/README.md) | 下载双槽、OpenAlex两批并行与Crossref缺项补漏 | 232项后端、41项前端通过；隔离计时与原63张业务表核对通过；正式任务保持暂停 |

| [023](iterations/023/README.md) | 单组员算法任务、统一实验契约与300篇协作样本 | A检索、B主题/热点为必做，C图分析选做；样本与交接文档完成，算法验证待组员执行 |

| [024](iterations/024/README.md) | 摘要作者/会议书目污染的只读核查 | 主库524条模板候选、原样本15条；原始来源核对完成，排除清单已提供，生产修复未实施 |

| [025](iterations/025/README.md) | 新采集摘要校验、ACL官方XML定向获取与来源追踪 | 253项后端及三篇真实/5条HDFS-Spark小样本通过；现有数据库、样本与运行任务不处理 |

| [026](iterations/026/README.md) | 摘要采集取消ACL依赖，保留OpenAlex本地核验 | 257项后端通过；正式库与任务不处理，服务重启后加载 |

| [027](iterations/027/README.md) | 多语言题名误判及批次发布恢复 | 264项后端及四篇真实HDFS/Spark、HTTP恢复通过；正式任务保留 |

| [028](iterations/028/README.md) | 真实身份冲突逐条隔离、批次核对明细与摘要率审计 | 271项后端、43项前端及3条真实HDFS/Spark恢复通过；正式任务保留 |

| [029](iterations/029/README.md) | 控制台性能诊断、分阶段提速与HBase适用方案 | 只读计时与方案完成，性能代码和HBase尚未实施 |

| [030](iterations/030/README.md) | 控制台轻重分离、后台统计、慢查询与分页优化 | 282项后端、48项前端、80篇HTTP及真实库只读计时通过；重启加载，无新增HBase |

| [031](iterations/031/README.md) | 基于已有数据的UP用户功能迭代与2025年至今验收方案 | 只读核对与计划完成，未开始新功能或采集 |

| [032](iterations/032/README.md) | 宋体TeX概要设计与可编辑UML | 设计及六张图完成，编译与排版核验记录见该轮；未修改业务数据 |

| [033](iterations/033/README.md) | 六章面向对象概要设计与黑白UML/界面 | 按课件及示例章节内容重写，保留宋体TeX/PDF与九页图源；编译排版核验见该轮 |
| [034](iterations/034/README.md) | 个人论文集服务端工作区、条目整理与版本选择 | 持久化、权限、并发、迁移及回收恢复隔离验证完成；历史提交留至下一轮 |
| [035](iterations/035/README.md) | 论文集返回、成员规则与文件版本提示 | 加入即成员、备注可选；无文件版本不显示空选择框 |
| [036](iterations/036/README.md) | 论文集固定历史、比较、安全恢复和历史导出 | 当前整理自动保存，阶段历史显式保存；恢复保留原历史及未保存整理 |
| [037](iterations/037/README.md) | 研究分支、独立整理、冲突核对及三方合并 | 从阶段建分支；切换保留整理；确认后快进或记录两个父阶段 |
| [038](iterations/038/README.md) | 主线保护、分支删除与真实检索第一版 | 删除前核对范围；多词、DOI、作者、年份范围与排序；明确热点时间口径 |

| [039](iterations/039/README.md) | 管理员生成并发布主题与系统论文集 | HDFS冻结输入、Spark归组、预览命名、质量提醒、历史版与用户原子采用 |

| [040](iterations/040/README.md) | 同模型年度热点、区间选择与可比窗口 | Spark年度聚合；年度分布与占比变化分开；缺覆盖、抽样或未完成年禁止增长排名 |

| [041](iterations/041/README.md) | 持久FTS5/BM25、独立索引同步与命中高亮 | 398项后端/90项前端共同回归通过；未运行正式全量 |

| [042](iterations/042/README.md) | 真实引用图、可靠端点、有界展开与批次度数 | 真实局部图、隔离网页及HDFS/Spark小样本通过；未运行正式全量 |

| [043](iterations/043/README.md) | 集合图漏边修复与集合／单篇按需引用补全 | 有界追溯、共享目录、额度等待、任务控制及归档验证 |

| [044](iterations/044/README.md) | 图卡片布局、双击与全部展开 | 有界广度优先、分页、停止及101节点密集图验证 |

| [045](iterations/045/README.md) | 圆形菱形、题名开关、图内查找及补全留页更新 | 4秒任务轮询、增量读取、视图保留与孤点过滤 |

| [046](iterations/046/README.md) | 双向引用补全与范围弹框 | 正向参考文献／反向引用者，年份、层数与游标续跑 |
| [047](iterations/047/README.md) | 引用图申请收录、管理员审核与标准按篇发布 | 小样本网页闭环及真实HDFS/Spark单篇发布通过；未运行正式全量 |
| [048](iterations/048/README.md) | 热点方向卡片、同窗论文集工作页与Spark短语模型对照 | 固定时间范围浏览与收藏、年度代表预聚合 |
| [049](iterations/049/README.md) | 热点卡片空占位修复 | 前端回归通过 |
| [050](iterations/050/README.md) | 正式界面清理 | 导航、旧链接与导出验收通过 |
| [051](iterations/051/README.md) | 独立月度热点、冻结时段论文与收藏 | 真实300篇HDFS/Spark交叉核对、37项后端及14项前端回归通过；浏览器视觉走查待补 |

| [052](iterations/052/README.md) | 月度排队恢复、系统论文集加载提速 | 原300篇任务真实计算完成；设置HTTP约0.05秒，55项后端及15项前端回归通过 |

| [053](iterations/053/README.md) | 热点标签接通与探索首页仪表盘 | 300篇标签/图表一致，52项后端及118项前端通过，真实桌面/窄屏验收 |

| [054](iterations/054/README.md) | 检索与数据管理提速、页码跳转、统一侧栏图标 | 60.4万篇实库、真实末页跳转与管理页验收；81项后端/121项前端通过 |

| [055](iterations/055/README.md) | 紧凑检索、Git式历史节点图 | 37项历史/分支后端、124项前端通过，隔离真实合并图和桌面/窄屏验收 |

| [056](iterations/056/README.md) | 全量主题分析内存溢出修复 | 定位特征写出OOM；300条真实HDFS/Spark及18项回归通过，原全量未重跑 |

| [057](iterations/057/README.md) | 参考升温、最近历史回退与配对变化图 | 现有2026月度结果显示3个升温方向；34项后端/126项前端通过 |
| [058](iterations/058/README.md) | DeepSeek论文集命名、简介与人工发布 | 85项后端/130项前端及隔离浏览器通过；真实API待配置验证 |
| [059](iterations/059/README.md) | 密集引用图聚焦、方向布局与双向首屏 | 38项后端/135项前端及124篇隔离浏览器验证通过 |
| [060](iterations/060/README.md) | 修复补全后自动递归展开导致的图膨胀 | 正式库只读回查，137项前端通过；数据未回滚 |

| [061](iterations/061/README.md) | 聚类明确门槛、五万篇同粒度对照与真实Spark合同 | 偏题减少、直接相关尚未达标；独立人评待完成，不发布 |

| [062](iterations/062/README.md) | 放宽任务粒度、全新五万篇与领域均衡验证 | 双批次相关性改善；五万篇HDFS/Spark逐条一致；直接同任务未达40%，不发布 |

| [063](iterations/063/README.md) | 父专题内任务细分与标题特征对照 | 同批24锚点评阅和5万篇推断，附伪代码与实验记录 |
| [064](iterations/064/README.md) | 近邻图对照与项目工单误收修正 | 5万篇推断，移除27条误收工单，保留其他原收录记录 |
| [065](iterations/065/README.md) | 三种主题算法对照与SPECTER接入 | 24组同条件选型，真实HDFS/Spark及管理员预览发布验收 |
| [066](iterations/066/README.md) | 主题算法选择与自动分组 | 样本比较组数，保留手动设置与发布核对 |
| [067](iterations/067/README.md) | 自动选组与命名按比例取样 | 比例与上下限、两档命名材料、Spark大样本取样验收 |
| [068](iterations/068/README.md) | 中英文术语检索对照与接入 | 60万篇现有索引，BM25基线与两种扩展对照 |
| [069](iterations/069/README.md) | 组合筛选与OpenSearch同库对照 | CCF筛选接入SQLite，60万篇真实索引对照 |
| [070](iterations/070/README.md) | PaperTrail技术报告 | LaTeX与宋体PDF，记录核心算法、对照实验和运行规模 |
| [071](iterations/071/README.md) | 技术报告V1.1与对照补测 | 六段伪代码、60万篇索引的分步性能对照及三份热点快照回放 |
| [072](iterations/072/README.md) | 统一热点统计与论文标签 | 默认版本固定、统一活跃/升温口径、真实库只读核验 |
| [073](iterations/073/README.md) | 论文集删除与界面统一 | 删除预览、所有者权限、全站控件和窄屏浏览器核验 |
| [074](iterations/074/README.md) | 接入前检索基线与OpenSearch选型 | 60万篇真实库，单请求与5并发HTTP对照协议 |
| [075](iterations/075/README.md) | OpenSearch试用、搜索联想与中文术语扩展 | 604,047篇真实HTTP对照，保留SQLite默认与回退 |
| [076](iterations/076/README.md) | 论文检索引擎切换 | 用户按次选择，显示实际引擎与回退原因 |
| [077](iterations/077/README.md) | OpenSearch随工作台启动 | 后台建索引、重启复用和缺失恢复 |
| [078](iterations/078/README.md) | 题名显示修复与双引擎衔接 | 真实检索核对、结构化浏览与相关性分页回退 |
| [079](iterations/079/README.md) | 修复作者词首命中提示 | 核对真实排名依据和第2000页行为 |
| [080](iterations/080/README.md) | 个人论文集简介与 DeepSeek 草稿 | 手工编辑、分支与历史、授权和数据边界 |
| [081](iterations/081/README.md) | PaperTrail项目介绍展示版 | 10页宋体PDF，含架构图、系统流程图与实验入口 |
| [082](iterations/082/README.md) | CCF场所与已有DOI联合核验 | 604,047条现有记录只读对照，双引擎在相同样本上验证筛选 |
| [083](iterations/083/README.md) | 研究趋势与聚类可视化 | 月度及年度交互图、聚类面积图、桌面及手机实库快照验收 |
| [084](iterations/084/README.md) | Windows＋WSL开发交接 | 项目上下文、启动和数据迁移手册，WSL实机验收待接手组员执行 |
| [085](iterations/085/README.md) | Windows 11＋WSL 2实机迁移验收 | 523项后端、148项前端、真实HDFS/Spark和OpenSearch小样本通过；全量与外部Key功能未验收 |
| [085](iterations/085/frontend.md) | 全功能验收清单 | 188项功能、操作和通过标准；验收结果留待队友逐项填写 |
| [086](iterations/086/README.md) | 交接开发库与WSL链路验收 | 621篇样本功能、真实HDFS/Spark离线批次和HTTP发布通过；在线OpenAlex匿名搜索遇到429，待Key或来源恢复 |
| [086](iterations/086/frontend.md) | 前端框架与三套风格预览 | 同栈交互预览、离线单文件构建和浏览器验证 |
| [087](iterations/087/README.md) | OpenAlex真实采集至Windows查询发布 | 配置Key后2篇真实论文完成采集、HDFS、PySpark、Parquet、SQLite和Windows HTTP检索 |
| [087](iterations/087/frontend.md) | 紧凑工作台检索 | Vue检索页、真实收藏、构建与兼容发布 |
| [088](iterations/088/README.md) | 紧凑检索页导航合并 | 账号合入主导航，去掉重复面包屑 |
| [089](iterations/089/README.md) | 论文详情抽屉与滚动检索 | 统一搜索区交互，保留来源和补全操作 |
| [090](iterations/090/README.md) | 选题探索与图表联动 | 组合趋势、热力图、专题视图和样本论文地图 |
| [091](iterations/091/README.md) | 论文地图扩容与三维投影 | 分层抽样、5,000点和二维／三维切换 |
| [092](iterations/092/README.md) | 方向侧栏与论文集阅读工作台 | 统一滚动、右侧抽屉和紧凑表格 |
| [093](iterations/093/README.md) | 个人论文集工作区 | 论文表格、分支和历史操作右侧抽屉 |
| [094](iterations/094/README.md) | 收录申请与引用补全任务工作台 | 紧凑列表、申请详情与任务分项进度 |
| [095](iterations/095/README.md) | 题名交互与引用图工作台 | 高对比度悬停、统一画布和节点详情 |
| [096](iterations/096/README.md) | 管理工作台导航和概览 | 分组导航、待处理任务和后台诊断 |
| [097](iterations/097/README.md) | 论文详情页 SciBERT 分类 | 接入第096轮模型并提供本地CPU推理与复现说明 |
| [097](iterations/097/frontend.md) | 管理工作台内容重构 | 紧凑表格、并排删除预览、管理抽屉和浏览器对比验证 |
| [098](iterations/098/README.md) | 管理表单样式与对齐 | 统一控件尺寸、生成表单列对齐和筛选栏响应式验证 |
| [099](iterations/099/README.md) | 前端收尾 | 账户工作台、共用右侧抽屉、系统论文集发布预览 |
| [100](iterations/100/README.md) | 热力图图例留白 | 调整图例与月份标签间距，验证三个窗口宽度 |
| [101](iterations/101/README.md) | 前端整体验收 | 干净构建、关键流程回归及部署说明 |
| [110](iterations/110/README.md) | 系统论文集主类分类 | 固定11类，保留人工核对，记录独立盲标和历史验收成绩 |
| [111](iterations/111/README.md) | Windows版融合新版前端 | 新版工作台与系统论文集固定主类分类回归 |
| [112](iterations/112/README.md) | 论文主类正式命名 | 99 类使用「其他学科」，兼容历史发布 |
| [115](iterations/115/README.md) | 建立 GitHub Windows 开发主分支 | 补齐从检出、构建到本机试用的文档 |
| [116](iterations/116/README.md) | Windows完整发行包 | 一次下载取得项目、前端构建产物及SciBERT模型 |

每轮默认维护一份主记录，讲清目标、结果、问题与下一步；必要时再拆分材料，详细日志集中放在evidence。下一轮新建目录，保留已有结论。

- [管理员领域对象UML](iterations/005/assets/admin-domain.drawio.png)与[更新任务状态UML](iterations/005/assets/update-state.drawio.png)：图像包含draw.io可编辑源数据。

## 当前数据与算法工作

- [CCF映射与相关性初查](iterations/001/CCF映射与相关性初查.md)
- [算法方案与评价计划](iterations/001/算法方案与评价计划.md)

- [核心交互原型与走查](iterations/001/核心交互原型与走查.md)
- [可编辑原型流程图](iterations/001/prototype-flow.drawio)

- [分类检索与论文标签分析设计](iterations/001/分类检索与论文标签分析设计.md)：从需求、领域对象到原型与验证的OOAD增量。

- [计算机论文数据源评估与接入方案](research/计算机论文数据源评估与接入方案.md)：已整合第002—004轮实际接入结果，运行方式以此说明为准。
