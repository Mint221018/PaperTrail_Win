# 第034轮：个人论文集服务端工作区

日期：2026年10月26日。状态：实现与隔离验收完成。基线提交016c81d；本轮不自动提交或推送。

## 目标与结果

让已有论文能被用户可靠整理，研究问题与范围不再只留在浏览器。本轮完成创建/编辑研究信息、追加和移出成员、筛选状态、已登记文件版本选择、分页、所有者隔离及并发冲突处理。历史提交、比较、恢复属于第035轮，不把工作区修订冒充不可变历史。

- 名称、研究问题、范围、来源说明和整理属性保存到服务端；刷新/重新登录可读取。
- 状态为“待筛选、已纳入、暂不纳入”；暂不纳入须填写理由，条目仍保留供复查。移出仅解除本人集合关联，不删除公共论文、文件或其他人的成员。
- 版本候选只来自本论文paper_version_files登记；引用ID绑定论文、kind和文件sha256。未知不捏造v1；所选版本登记后来移除时保留原选择并提示。此处登记状态不等于PDF当前可用，本轮不新增指定历史文件阅读接口。
- 旧浏览器备注不自动迁入账号，用户可在编辑表单明确点击、核对归属后保存；旧键不删除、不再作为正式读写来源。
- 当前CSV/BibTeX清单在同一次读取事务固定研究信息、修订号和所选版本说明，不声称已实现不可变快照导出。

## 实现与对象边界

| 模块 | 职责 |
| --- | --- |
| collection_service.py | CollectionService组织所有者、修订、筛选与版本归属规则；VersionSelection是登记引用，不是另一套论文身份 |
| collection_repository.py | CollectionRepository执行参数化SQL；migrate负责一次性备份和原子增表 |
| server.py | 静态资源白名单、鉴权与接口分派；写事务先取得写槽，GET在一个读快照中取页头与条目 |
| static/collection-workspace.js | 研究信息编辑、条目整理、版本选择、移出确认和分页；失败保留输入，不静默覆盖 |
| data_retention.py | 新工作区保留为私人研究信息；条目设置随受影响成员回收/恢复；预览标记包含工作区修订 |

HTTP不请求来源或复制PDF。服务不自行提交；调用方在短事务内协调授权、校验、写入和响应。公开操作与关键理由有注释，新增Python文件按项目可用Black格式化；无新增业务运行依赖。

## 数据结构与迁移

新增collection_workspaces(collection_id,question,scope,origin,revision,updated)和collection_entry_settings(collection_id,paper_id,status,reason,selected_version,version_evidence)。旧collections/collection_items不增列、不改变列序，保留已有位置插入的兼容性；新业务写入均用明确列名。

工作区与集合一对一，设置与旧成员一对一；复合外键在移出时级联清理设置。成员插入/删除触发器推进修订，覆盖旧代码和公共数据回收/恢复路径；条目属性修改由仓储推进修订。重复加入是无变化操作，不重置理由、状态、版本或修订。

首次正常启动发现旧库无工作区结构时，有旧集合则先使用SQLite backup API备份至数据库旁的<库名>-backups/before-collections-v1-<随机标识>.db，权限0600，之后BEGIN IMMEDIATE原子增表。提前估算完整备份所需磁盘空间并预留余量，不足时不启动结构升级。备份连接明确关闭；备份失败清理不完整目标，迁移失败回滚，新结构已存在时不重复备份。无旧集合时仅事务新增空结构。

本轮正式库只通过mode=ro与query_only抽取公共小样本；没有对正式服务调用make_handler或迁移函数，未重启服务、创建正式备份、改已有集合、恢复任务或启动采集。正常重启后才会加载新逻辑；大库首次完整备份耗时取决于数据量与磁盘。

## 接口约定

| 接口 | 输入与输出 |
| --- | --- |
| GET /api/collections | 当前所有者集合列表，含question/scope/origin/revision/updated/paper_count |
| POST /api/collections | name及可选question/scope/origin；所有者只取服务端会话，返回id/collection |
| GET /api/collection-workspace | id、offset(默认0)、limit(默认20，最多100)，可选expected_revision；返回同一读快照的collection/items/total/offset/limit |
| POST /api/collection-workspace | collection_id、expected_revision、name/question/scope；内容未变化不推进修订 |
| POST /api/collection-items | collection_id、paper_id，可选expected_revision；保留旧追加接口，重复追加changed=false |
| POST /api/collection-entry | collection_id、paper_id、expected_revision；编辑提交status/reason/selected_version，null表示未指定；action=remove表示移出 |
| GET /api/collection-items | 兼容现有完整清单导出；响应新增collection和选定版本说明，网页列表改走分页工作区接口 |

未登录401；不存在/越权统一404；参数及错误版本400；过期修订409并附code=workspace_conflict。版本ID只能选服务端返回的本论文选项，不能提交浏览器伪造的题名或文件路径。enforce_auth=False仍只用于旧隔离夹具，正常serve启用授权。

## 验证与证据

- 296项后端回归通过（包含既有真实Spark本地测试）；53项前端通过。新增后端覆盖迁移备份/回滚/空间不足、版本归属、重复加入、分页、权限、并发、HTTP重启持久化和回收恢复；新增5项前端覆盖显式旧备注填入、409输入保留、版本、移出及分页。
- 全回归前后另有定向测试；最终结果以evidence/backend-tests.log、frontend-tests.log为准。首次受限环境禁止本地监听，改用授权的隔离HTTP监听验证；不把该环境限制当业务失败。
- 从现有正式库只读抽取105篇公共论文和5条版本登记，在临时库新建合成账号/集合，按统一身份追加、分页和选定版本通过。没有复制真实账户、Key或个人集合；摘要/全文质量未因此视为已核实。见evidence/real-sample.json。
- 25条合成论文的真实浏览器：登录→新建研究信息→检索加入2篇→选择v2并保存理由→刷新→移出1篇→编辑研究问题→刷新，结果正确；公共论文仍25篇，整理修订5。窄视口验收图见evidence/workspace-header.png和workspace-entry.png；不代替多浏览器或全量验收。未测试下载，也没有外部来源请求。
- 概要设计V1.2同步实现状态，21页宋体PDF、九幅黑白图及TeX源保留；逐页渲染核验、字体与文件指纹见verification.json。图仍描述目标接口，提交方法尚未实现。
- git diff --check与脚本/JS语法检查通过。临时库、测试服务、渲染图和编译重复产物完成后清理，只保留必要证据。

## 下一步

第035轮增加不可变提交、固定书目修订、差异比较、恢复为新提交及历史导出。另需将选定版本与具体文件阅读入口一致关联；本轮公共论文详情仍展示当前公共资料。第033轮V1.1源可从基线提交016c81d恢复。本轮无需HBase、Kafka、搜索引擎或新的算法依赖。

清理确认：临时浏览器页已关闭，测试HTTP服务已停止；105篇真实元数据副本、25篇合成样本库、备份夹具、缓存与PDF渲染中间图均已删除。仅保留测试日志、汇总JSON和两张必要界面证据。正式服务保持原状态，本轮代码尚未提交Git。
