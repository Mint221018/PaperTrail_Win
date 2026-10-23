# 010：DBLP独立发现与Crossref补全

日期：2026年10月23日。本轮增量已实现并完成小规模验证；未提交Git，不开展WSL测试。

## 目标与结果

把已有DBLP目录和Crossref登记能力接入管理工作台，管理员可以直接找论文、选择后续补全，并看到缺失、等待和恢复结果。不同来源共用论文身份，不另建一套用户论文库。

| 验收项 | 实际结果 | 边界 |
| --- | --- | --- |
| DBLP独立发现 | 从既有快照检索machine learning，扫描865条索引、选出10条，真实经过HDFS与Spark后新增10篇 | 当前快照是338,239条人工智能相关CCF目录候选；不代表所有计算机论文 |
| 重复发布 | 相同批次再发布：新增0篇、复用10篇；主库保持1099篇 | 真实重放，不只依赖模拟测试 |
| 在线DBLP | 已接入分页、检查点和等待；本次在线探针返回非JSON验证页 | 明确失败，建议选择本地快照；没有绕过验证，也没有将其计为空结果成功 |
| Crossref | 截图论文按DOI取得57条原始参考文献，42条有DOI且补到题名，15条无DOI但保留原始书目文字 | 来源参考文献与已关联引用关系分开；不声称逐条核对PDF或取得全部世界范围引用 |
| 归档与恢复 | Crossref响应和全部原始引文归档HDFS；持久任务逐项恢复，按来源等待 | 不扩写OpenAlex按日完成日期，不擅自给已有任务新增来源 |
| 回归验证 | 104项后端、26项前端通过；浏览器确认新入口与完整57条展示 | 本机Mac验证；没有新Mac重装或WSL实测结论 |

截图样本：Investigation of cardinality classification for bacterial colony counting using explainable artificial intelligence，DOI：`10.1007/s00500-026-11483-9`。本地arXiv和公开正式版继续沿用已有文件。

## 怎样使用

在项目根目录运行：

```bash
bash scripts/dev.sh serve --database data/app/pilot.db --port 8769
```

1. 管理员进入“管理工作台→数据更新”，找到“DBLP独立发现”。默认选择已有本地快照，输入英文关键词；快照按标题和场所中的词语交集筛选。默认上限100条，可在高级选项改为1—1000条，并选择后续补全步骤。
2. 任务显示扫描位置、候选上限、结果与等待时间。可以暂停和继续。完成只表示本批次处理结束，不表示整个领域或某天以前已经收齐。重复点击相同的未完成任务会复用已有任务。
3. Crossref可在更新计划或已有论文补全中勾选。仅凭可靠DOI查询，缺DOI明确列为缺失；题名冲突保留来源供核对。旧任务的来源选择保持原样。
4. 打开论文详情，在“Crossref原始参考文献”展开全部。无DOI的引文仍展示原始文字；“已关联的引用关系”单独显示可关联部分。

命令行补全与网页共用队列：

```bash
bash scripts/dev.sh enrich --database data/app/pilot.db --sources crossref --limit 10
# 指定已有任务继续，数字以本机任务记录为准。
bash scripts/dev.sh enrich --database data/app/pilot.db --job 4
```

新Mac没有本地DBLP快照时，页面不会虚构快照；需先迁移已有数据，或使用[数据源说明中的DBLP批量流程](../../research/计算机论文数据源评估与接入方案.md#43-dblp批量流程)生成索引。当前网页未提供下载/刷新完整快照按钮。

![DBLP独立发现入口与真实任务](evidence/discovery.png)

![完整参考文献展示](evidence/crossref.png)

## 问题与下一步

- 在线DBLP本次不可用。稳定默认路径使用官方批量文件的本地索引；后续需要将快照刷新也纳入网页，并扩展到明确的全计算机收录规则。
- 有DOI不代表Crossref必有摘要、引文或全文。Crossref步骤完成表示登记及来源引文已保存；缺项仍保留。公开正式版继续由既有公开来源下载流程执行。
- 同一被引论文的OpenAlex标识与DOI可能形成不同来源边，尚未完成统一引用身份归并；两份来源列表不相加作为独立参考文献数。
- 本轮验证的是小规模新来源接入；约300篇完整链路结果仍见第009轮，没有再将300篇全部重新下载。后续先补全10篇新增DBLP论文并检查质量，再扩大计算机目录覆盖和长期运行验证。
- 热点识别与选题算法仍待实现；不能将关键词命中或来源分类称为自动热点发现。

## 实施与接续记录

### 对象与模块

- `discovery.py`：DBLP响应适配、冻结检索批次、扫描/分页检查点、发布与身份关联。`discovery_jobs`保存参数与恢复阶段；`discovery_pages`保留来源页；`source_observations`保存来源记录。它们属于采集任务与来源修订，不是用户论文集提交或作者论文版本。
- `crossref.py`：精确DOI登记、缺失摘要补充、全部原始引文及目标题名查询。`crossref_records`保留登记，`crossref_references`按来源顺序保留含无DOI项的引文。原始来源和人工有效修订分别保存，不覆盖已有丰富字段。
- `managed_sources.py`：沿用持久限流与故障控制，新加DBLP两秒、Crossref一秒间隔。429及Retry-After交回队列，不伪装缺失；不伪造来源未提供的每日余额。当前没有动态解析Crossref限速头或配置联系邮箱。
- `enrichment_*`：Crossref作为可选第一步；之后arXiv→参考文献书目→公开正式版。每步持久化，Crossref每次最多查询5个缺题名DOI后交回队列，成功结果复用缓存。有效登记缓存七天，404或无题名负缓存一天。
- 网页HTTP处理只组织请求，管理员鉴权沿用现有服务边界；外部文本经安全DOM节点呈现。无新运行依赖，所有新增缓存与运行目录按项目根目录解析。

新增接口：管理员`POST /api/admin/discovery`、`POST /api/admin/discovery-control`；公开只读`GET /api/paper-crossref-references?id=...&offset=...&limit=...`。总览返回可选快照及发现任务，客户端不能指定任意磁盘路径。

### 发布与一致性

来源页内容形成固定批次，先写HDFS，再执行真实Spark清洗/核验与独立查询投影。核验拒绝记录非零则不合入主库。主库事务按精确DOI与已登记来源身份复用论文；两者指向不同身份时拒绝发布，留待核对。DBLP薄书目只补新身份，不覆盖已有摘要等字段；不按近似题名自动合并。发布失败保存已抓分页和处理阶段，恢复不会重新抓取已完成的来源页。

DBLP只有年份时不虚构月日，本轮按2020年至当前年份筛选。来源年精度无法证明截至昨天全量收齐，所以该任务不推进OpenAlex连续完成日期。批次上限作用于候选记录，过滤后实际发布量可能更小。

真实批次：`discovery/dblp-2a283bce35de80b19c50`；Crossref归档：`enrichment/9e42041712a573ddb9d2`，均位于配置的HDFS根目录下。本机发现任务#1；截图论文Crossref最终补题名任务#4，之前实际来源观测与任务记录保留审计。

### 验证与证据

运行`bash scripts/test.sh`、`bash scripts/test-frontend.sh`。本机Node不在默认PATH，前端复验显式传入`PAPERTRAIL_NODE`后26项通过；缺执行器时脚本明确报错，不静默跳过。项目未添加任何Codex运行时依赖，新环境按运行指南安装Node即可测试。新增隔离测试覆盖DOI与题名冲突、原始无DOI引文保留、限流不作空结果、发现任务防重复、发布失败恢复、异常空页，DBLP单条对象/多条数组响应兼容、跨来源DOI复用与身份冲突事务回滚。管理员HTTP测试也覆盖两个新入口的越权拒绝。测试使用临时目录，不写入主库；真实采集的10篇论文保留。

- [本轮需求V0.7原文快照](evidence/requirements-v0.7.txt)仅供版本审查，正常阅读使用当前需求说明。
- [后端测试](evidence/backend-tests.txt)、[前端测试](evidence/frontend-tests.txt)。
- [真实结果汇总](evidence/result.json)、[批次重放](evidence/discovery-replay.json)、[完整57条参考文献](evidence/crossref-sample.json)。
- [真实HDFS/Spark发布](evidence/live-discovery.txt)、[Crossref登记](evidence/live-crossref.txt)、[题名补充与归档](evidence/live-crossref-titles.txt)。
- [来源探针](evidence/probe.txt)记录在线DBLP返回非JSON与Crossref实际响应；[清理记录](evidence/cleanup.json)。

接口依据：[DBLP搜索API](https://dblp.org/faq/How%2Bto%2Buse%2Bthe%2Bdblp%2Bsearch%2BAPI.html)、[DBLP完整快照](https://dblp.org/faq/How%2Bcan%2BI%2Bdownload%2Bthe%2Bwhole%2Bdblp%2Bdataset.html)、[Crossref访问说明](https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/)。扩大采集前仍需复查当前政策。
