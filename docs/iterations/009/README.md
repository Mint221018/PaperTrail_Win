# 009：管理工作台接通论文内容补全

日期：2026年10月23日。需求版本V0.6。本轮实现与验收已完成，对应提交见Git历史。

## 目标

把现有能力接入同一管理流程：OpenAlex发现论文→arXiv下载→参考文献书目补全→公开正式版获取。管理员能选来源、看结果、暂停恢复；用截图论文和约300篇验证。DBLP独立发现与Crossref补全下一轮接入，WSL本轮不测试。

## 结果

工作台已在[本地数据更新页](http://127.0.0.1:8769/#admin/updates)运行。

- 新计划可选择后续三项补全；已有计划可修改以后任务的来源，默认迁移为仅元数据，避免自动启动历史下载。
- 可以补全已有论文，也可以从论文详情补全单篇。默认批量300篇，低频来源配置折叠显示。
- 逐篇保存进度与缺失原因，支持暂停、继续、仅重试失败项；来源等待时继续其他可运行论文。元数据日期与内容完整率分开显示。
- 来源页显示当前数量、最近请求结果、Key对应的额度观测和恢复时刻；详细下载站点记录折叠显示。
- 范围扩为全部计算机主要分类、计算机相关的任一主题及11个子领域；分类依赖来源，不能保证收齐所有计算机或AI论文。

### 300篇真实验收

复用原六方向试点中的299篇，加上用户截图论文，共300篇。复用已验证缓存，不能称为“本轮新下载300份PDF”。300篇的900个阶段结果均已处理，并完成HDFS归档和Spark核验。

| 阶段 | 本轮结果 | 含义 |
| --- | --- | --- |
| arXiv | 299篇本地可用，1篇不可取得 | 文件经过指纹与题名核对；明确版本按来源和PDF线索登记 |
| 参考文献 | 194篇的来源书目题名补齐，105篇仍有部分缺项，1篇来源未提供关系 | 共11,292条关系，11,040条有题名；不代表逐一核对了PDF全部参考文献 |
| 公开正式版 | 34篇可用，217篇未发现公开PDF，49篇来源不可用 | 优先使用明确的公开直链，必要时解析OA正式页面的公开PDF元数据；未绕过登录、付费或403 |
| HDFS与Spark | 300篇输入、900项结果、11,292条引用关系、333份PDF及333份文本 | 保存真实文件；生成事项、论文及全文的Parquet结果，核对数量后关闭任务 |

主查询库目前1089篇，含918篇摘要、299篇本地arXiv版本和34篇公开正式版。以上300篇验收数量与全库数量分开统计。元数据“处理到某日”表示既定范围已发布，不表示全部原文和引用都齐全。

截图论文为《Investigation of cardinality classification for bacterial colony counting using explainable artificial intelligence》，OpenAlex标识W7155402212，DOI为10.1007/s00500-026-11483-9：

- 程序自动取得arXiv2604.20026v1，54页；本地阅读链接可用。
- 从OA正式页面声明的PDF地址取得Springer正式发表版，35页；浏览器实际打开了本地PDF。
- OpenAlex当前记录没有提供参考文献关系。详情明确显示“来源暂未提供，不表示原文没有参考文献”，仍需后续来源补齐。

[任务完成画面](evidence/admin-complete.png) · [本地阅读入口](evidence/paper-reading.png) · [实际打开正式版PDF](evidence/local-published.png)

## 如何使用

1. 管理员进入“数据更新”，添加范围和首次日期，选择发布后的补全来源。首次默认从昨天开始，历史范围须明确设置。
2. 现有计划点“调整后续补全来源”；修改只影响以后创建的任务。需要补历史论文时用“补全已有论文”。
3. 在“内容补全任务”看阶段统计，点“查看逐篇结果”查看缺失原因与等待时刻。失败项可单独重试，来源缺失与运行失败分别处理。
4. 论文详情可直接打开本地正式版和arXiv版本。管理员还可安排单篇补全，普通用户继续使用问题反馈。

在项目目录启动或推进同一队列：

```bash
bash scripts/dev.sh serve --database data/app/pilot.db --port 8769
bash scripts/dev.sh enrich --database data/app/pilot.db --limit 300
bash scripts/dev.sh enrich --database data/app/pilot.db --job 1
```

命令默认读取admin账户保存的Key，`--account`可指定已有管理员；不借用普通用户Key。`--sources arxiv,references`可调整阶段，`--recheck`也检查成功项，仍复用有效文件。长等待、人工暂停或失败返回退出码3，状态已经保存。网页后台随服务运行，到期恢复；关机不执行。遇后台持有工作锁时，命令保留任务并提示到网页查看。

## 问题与下一步

本轮已经真实遇到正式版来源的服务错误。原实现会让整批等待，现改为逐篇等待并继续其他论文；服务恢复后继续原项。HTTP429及额度等待遵守来源时间；实际服务/网络错误连续3次则记录失败，允许后续单独重试。未将自动限速产生的短等待误报为额度耗尽。

仍有以下边界：

- OpenAlex分类和引用关系会遗漏或变化；“书目补齐”只针对来源提供的关系。主体收录的文献类型与跨来源覆盖还需随着DBLP接入进一步核定。
- 正式版类型来自来源publishedVersion标注，并做首页题名初查；不等于严格逐篇鉴定出版终稿。
- 目前优先复用有效文件；完整的新版本发现、论文版本库及用户集合提交历史仍按原需求后续实现。
- 尚未验证长期无人值守稳定性、新Mac全新安装或WSL；当前迁移基础与限制见第008轮。

下一轮先接DBLP独立发现，再接Crossref补全，沿用当前身份、来源、检查点和额度规则；不将尚未接通的来源显示为可操作功能。

## 实施与审查记录

### 对象与职责

| 对象/模块 | 保存什么、负责什么 |
| --- | --- |
| 元数据计划与任务 | 范围、起点、连续完成日期、分页检查点；创建任务时固定后续来源 |
| 补全任务enrichment_jobs | 发起管理员、固定论文范围、来源、整体状态、归档位置 |
| 任务论文enrichment_papers | 每篇本轮采用的原始OpenAlex输入；后来的元数据更新不改变它 |
| 阶段结果enrichment_items | 每篇每阶段的结果、原因、尝试次数、恢复时刻及取得文件的记录 |
| 来源访问记录source_access/source_budgets | arXiv共享间隔、下载站点封锁、实际凭据对应的OpenAlex额度；不存Key明文 |
| EnrichmentOperations/ManagedSources | 单篇获取、缓存验证、身份核对、来源访问；长等待交回队列 |
| EnrichmentWorker/归档器 | 选择到期项、依赖顺序、独立等待、逐项提交；真实HDFS/Spark归档 |

单篇按arXiv→参考文献→正式版顺序执行，前项缺失或失败会留下结果后继续。不同论文可独立前进；只有全部可前进项都在等待时，整体显示最早恢复时刻。HTTP请求期间不持有SQLite写事务。已完成步骤不因重启重做；失败重试只重置失败项，成功项保留。任务中的文件路径和指纹固定，后续版本不静默改写已完成任务的文件指向。

SQLite用于网页查询、任务、账户和文件索引；PDF及文本留在项目data/fulltext供阅读，同批输入、关系、文件和处理结果归档HDFS。新模块使用统一项目根和HDFS配置，无用户名、Homebrew前缀或Codex运行时硬编码。无新增运行依赖。

新增主要模块为enrichment_store、enrichment_worker、enrichment_ops、managed_sources、enrichment_archive、enrichment_cli和scope_rules；界面补全组件独立为enrichment-panel.js。关键恢复、身份、事务及文件边界均有注释。需求同步FR01e、FR19a、AT27、AT28。

### 验证证据

- [后端测试](evidence/backend-tests.txt)：96项通过，含300篇/900项的故障注入、重启、暂停、额度等待、其他论文继续、失败重试和文件版本固定。
- [前端测试](evidence/frontend-tests.txt)：24项通过，覆盖来源选择、只读缺失含义、显式启动与论文阅读入口。
- [300篇清单](evidence/acceptance-scope.json)、[逐项结果](evidence/acceptance-result.json)、[简明统计](evidence/acceptance-summary.json)。
- [真实运行](evidence/acceptance-run.txt)、[恢复与归档](evidence/acceptance-resume.txt)、[HDFS/Spark报告](evidence/hdfs-spark-report.json)。
- [最终归档重放](evidence/archive-replay.json)：300篇重放复用同一内容路径，未再次下载PDF或产生重复正式批次；派生Parquet重新核验。
- [截图论文数据](evidence/screenshot-paper.json)。限流及失败恢复的控制场景使用隔离来源替身，未主动耗尽真实额度或修改真实来源。

本轮测试库与模拟文件全部使用自动清理的临时目录；未在业务库新增测试账号、集合或虚构论文。归档暂存目录已清空，临时脚本、截图中转文件及测试缓存已清理。真实论文、下载缓存、任务审计与HDFS正式成果保留，供后续阅读和恢复使用。清理检查见[cleanup.json](evidence/cleanup.json)。

分类与引用规则依据：[计算机领域及子领域](https://api.openalex.org/fields/17)、[OpenAlex主题规则](https://help.openalex.org/data/topics/)、[引用覆盖说明](https://help.openalex.org/data/works/citations/)。arXiv共享请求间隔遵循[官方接口规则](https://info.arxiv.org/help/api/tou.html)。
