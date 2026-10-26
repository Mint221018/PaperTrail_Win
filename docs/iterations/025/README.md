# 025：新采集摘要校验与ACL自动获取

## 目标与结果

按用户要求修改后续爬虫脚本，不处理现有数据库。新流程会识别作者/会议书目冒充摘要；对有可靠ACL新式DOI的论文，自动从官方XML读取真正的abstract节点，核对身份后使用。正常的OpenAlex摘要直接复用，不额外访问ACL。

已经接入管理员新批次发布、命令行OpenAlex采集、试点采集、DOI补充采集和Crossref补全。不是开发者手工替换三篇内容，而是可重复运行的程序流程。

本轮**未连接正式库执行修复、未迁移业务表、未重写旧批次/样本、未操作运行任务或重启正式服务**。现有用户任务可能自行继续入库，本轮不以主库数量/字节不变作为验证结论。修改后的完整逻辑在下次启动相应脚本/服务时加载；不要为应用代码重放或覆盖既有冻结批次。

## 真实小样本验收

用第024轮保留的三条原始OpenAlex响应作为输入，直接调用新采集模块；临时缓存目录中只下载一个2023.acl官方合集XML，然后重新创建获取器重放三篇，全部复用缓存。

| 论文 | 错误书目文字长度 | 获取到的真实摘要长度 | 核对结果 |
| --- | --- | --- | --- |
| BLOOM+1 | 373字符 | 1358字符 | DOI、Anthology标识和题名一致 |
| A Survey for Efficient Open Domain Question Answering | 208字符 | 1015字符 | DOI、Anthology标识和题名一致 |
| Training Trajectories of Language Models Across Scales | 247字符 | 1296字符 | DOI、Anthology标识和题名一致 |

长度只作辅助核查，不是判断摘要正确的规则。实际取值来自官方结构化abstract节点，不使用网页description或作者/会议字段。真实验收共1次官方XML请求，未请求OpenAlex API、未使用项目Key，未写数据库。结果和指纹见[evidence/live-smoke.json](evidence/live-smoke.json)。

最终253项后端测试通过，包括21项新增摘要/故障/来源/内容修订验证。另用5条合成记录完成真实HDFS→Spark3.5.8→Parquet→临时SQLite往返：3条书目文本过滤为缺失，真实摘要和普通Findings研究句保留；恢复摘要的ACL字段来源正确。所有本轮HDFS及本地测试数据已删除，证据见[evidence/hdfs-spark-smoke.json](evidence/hdfs-spark-smoke.json)。没有进行全量采集、WSL或多机性能试验；没有前端改动。

## 新流程与数据依据

1. **先恢复并检查来源摘要。**校验OpenAlex倒排位置的类型、冲突和缺口。仅对明确占位语、整段作者/出版信息模板和明确引文格式判为缺失/拒绝；不因出现Proceedings或Findings单词就删除真实研究内容。
2. **仅缺失/拒绝时查可用补充源。**依据规范化10.18653/v1/YYYY.venue-volume.number标识，确定唯一合集、卷和论文。Findings的合集是YYYY.findings、卷是acl/emnlp等，不能拼成不存在的YYYY.findings-acl.xml。
3. **按合集缓存。**读取ACL官方仓库data/xml文件，同一合集24小时复用，进程内最多保留8个合集索引。文件锁避免同一合集同时下载，缓存带SHA-256。只请求命中合集，不克隆整个仓库或逐篇抓网页。
4. **先核对身份再提取。**合集/卷/论文标识必须相符，题名须通过已有保守匹配；XML声明DOI时必须相符。XML无DOI时明确记录“Anthology标识＋题名核对”，不假称完成DOI核对。只取paper/abstract，保留行内文字。
5. **保存质量与来源。**新增可选字符串字段abstract_original、abstract_status、abstract_reason、abstract_rule_version、abstract_source、abstract_source_id、abstract_observed_at、abstract_evidence、abstract_recovery_reason进入来源JSONL和Parquet。拒绝的原始文本与OpenAlex原始响应继续保留。abstract_evidence记录元数据URL、合集指纹及命中的原始paper XML节点，缓存刷新后仍能核对抽取片段。
6. **字段归属正确。**用现有paper_observations和paper_field_origins表为恢复摘要登记独立ACL来源依据；论文主身份与OpenAlex来源标识不改变。没有新增业务数据库表或列。观测时间变化不制造新的内容修订，文本/规则/来源依据变化仍参与内容校验。
7. **错误明确处理。**404/403或结构无效保留空摘要及原因并短期缓存，避免每篇重复请求；429、短暂服务错误和网络故障交回来源等待，暂停不记为失败。来源客户端继续负责访问节奏，不绕过拒绝访问。XML限定16MiB，禁用DTD/外部实体及网络实体解析，下载与解析不占用SQLite写事务。

SourceRecord与两个Spark处理入口都设置摘要边界，防止Crossref或旧来源文件携带同类书目文本进入新的分析投影。原始源记录不因过滤被删除。空摘要不会自动覆盖已有数据库值；跨来源冲突仍按现有规则留待核对，本轮不把旧坏摘要自动回填。

## 改动位置与复现

- text.py：纯文本质量规则、倒排摘要恢复、对应Spark表达式。
- abstracts.py：ACL标识、官方XML读取、核对与缓存模块；无业务数据库写入职责。
- adapters/openalex.py及collect.py、admin_publish.py、ingest/pilot_collect.py、ingest/enrichment.py：显式接入恢复器，纯适配器未注入恢复器时不隐式联网。
- crossref.py：JATS转文字后做同样校验，必要时获取ACL摘要；网络操作放在写事务之外。
- schemas.py、ingest/batch.py、pipeline.py、paper_model.py、paper_repository.py：保存质量依据并在新投影/新入库时过滤和追踪来源；没有初始化自动清理旧库的钩子。

项目根的离线验证命令：

```sh
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p test_abstracts_025.py -v
bash scripts/test.sh
```

测试文件构造合成XML、异常响应和临时库，不依赖外部网络。完整测试、单项输出、真实验收和HDFS结果集中在evidence。已有依赖lxml即可完成XML解析，没有新增运行依赖、账号配置或机器路径硬编码。单元测试不复制完整真实摘要进Git。

## 回归发现与边界

最终回归暴露此前下载互斥对所有阶段生效，导致同篇元数据可能等待慢PDF。现将互斥精确限制为同篇下载阶段，书目/摘要可独立推进，新增确定性测试。另修正第022轮下载槽测试的任务隔离：暂停setUp的无关书目任务，避免将书目调用误算成第三个下载。这两项均仅修改代码/测试，未操作实际任务。

当前恢复渠道覆盖ACL新式DOI。其他来源的明确伪摘要会被拒绝；缺少可靠补充渠道时保留缺失，不能宣称所有来源都已自动修复。未命中规则的文本也不等于人工确认有效。已冻结的旧来源批次、现有数据库和第023轮样本仍保持原样，旧样本继续使用第024轮排除清单。

下一步若用户要求处理旧库，应另做有备份、有预览和可撤销的定向修复，不直接运行全库覆盖。当前不启动这一工作。

## 官方依据

[ACL程序化数据访问说明](https://aclanthology.org/info/development/)公开了官方结构化XML与Python API；本轮复用项目已有XML依赖定向读取合集，不增加整库克隆或新的SDK依赖。[2023.acl官方XML](https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/2023.acl.xml)为三篇真实验收的获取入口。读取规则和自动流程已经程序验证，官方网页人工核查不冒充爬虫能力。
