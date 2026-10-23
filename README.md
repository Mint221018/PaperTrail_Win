# 文海问津PaperTrail：论文检索、选题与追踪助手

面向科研选题前的论文探索，以及选题后的论文整理、研究脉络分析和持续追踪。

当前状态：已形成交互原型，第002轮完成338,239篇人工智能CCF场所目录候选的批量处理；这些记录不都具备摘要和全文。第003轮完成六方向300篇完整数据链路验证。300篇均有摘要与引用信息，298篇已取得公开原文并提取文本，2篇来源不可用。HDFS与PySpark处理及查询发布已验证，提供一键更新命令。第004轮增加本地PDF阅读、正式发表入口及完整可读参考文献，自动取得29篇来源标注的公开正式版。自动热点推荐、完整论文版本管理与集合历史仍待实现。

第009轮已把arXiv下载、参考文献书目及公开正式版获取接入管理工作台，支持选择来源、逐篇等待、暂停恢复与仅重试失败项。300篇验收得到299篇可读arXiv版本、34篇公开正式版；来源缺失逐项保留。第010轮增加DBLP快照独立发现与Crossref可选补全；真实新增10篇，当前主库1099篇，后续以页面统计为准。在线DBLP本次受验证页限制，默认快照仍仅覆盖人工智能相关目录；截图论文57条Crossref原始参考文献可完整展示。

## 快速启动

新Mac或新检出目录先按[运行与迁移](docs/运行与迁移.md)初始化：`bash scripts/bootstrap.sh`，再用`bash scripts/doctor.sh --full`检查环境。

在项目根目录执行，查看当前论文库、本地PDF和参考文献：

```bash
bash scripts/dev.sh serve --database data/app/pilot.db --port 8769
```

浏览器打开http://127.0.0.1:8769。管理员登录信息首次启动后存于本机`data/app/pilot-admin.txt`；普通用户可自行注册。该命令启动查询和后台任务服务；未暂停任务会恢复，明确启用的每日计划会排队。关闭浏览器不会停止后台任务，暂停的任务保持暂停。不指定数据库时使用较早的原型库`data/app/papertrail.db`。

旧的固定六方向300篇抽样验证：

```bash
bash scripts/run-pipeline.sh
```

推荐在管理工作台补全已有论文；命令共用相同队列与管理员Key：

```bash
bash scripts/dev.sh enrich --database data/app/pilot.db --limit 300
# 继续指定任务，不重复新建数据库或重新执行成功项。
bash scripts/dev.sh enrich --database data/app/pilot.db --job 1
```

来源限流或服务故障时保存检查点；长等待返回退出码3，网页后台可在恢复时间继续。原有`enrich-library.sh`保留为旧的整库工具，使用说明见数据源文档。

环境使用项目Python3.12、PySpark3.5.8、已有Hadoop与Java11。完整参数、周期调用边界、其他数据入口和额度说明见[数据源与采集运行说明](docs/research/计算机论文数据源评估与接入方案.md)。周期任务模板尚未安装。

## 文档入口

- [文档索引](docs/README.md)
- [当前需求分析V0.7](docs/requirements/需求分析说明书.md)与[最新决策](docs/requirements/最新决策与待同步项.md)
- [第002轮：DBLP目录与跨源处理](docs/iterations/002/数据流程验证记录.md)
- [第003轮：300篇完整链路](docs/iterations/003/README.md)
- [第004轮：本地阅读、正式版与完整参考文献](docs/iterations/004/README.md)
- [第005轮：管理工作台与按日更新](docs/iterations/005/README.md)
- [第010轮：DBLP独立发现与Crossref补全](docs/iterations/010/README.md)
- [第009轮：管理工作台接通内容补全](docs/iterations/009/README.md)
- [第007轮：账户内设置OpenAlexKey](docs/iterations/007/README.md)：右上角头像进入账户，保存后立即生效，未填写可使用默认访问。
- [基础环境与分步运行指南](docs/iterations/001/运行指南.md)

## 技术与目录

HDFS保存原始及处理数据；PySpark完成批量清洗、关联和统计。
Python标准库HTTP服务与SQLite提供账户隔离的本机查询与管理原型，后续再按实际需要演进前后端和业务数据库。

- docs/：需求、调研、参考材料和逐轮迭代文档。
- src/papertrail/：采集、计算、查询投影、HTTP服务及页面。
- scripts/：独立环境配置与运行入口。
- tests/：采集、数据质量和HTTP功能验证。
- data/：本地数据及运行产物，默认不提交Git。

历史100条样本按相关性截取，当前300篇用于六方向数据链路验证；这些样本的年度分布不能代表全领域热点。两套查询库尚未统一，每日采样也不等于完整增量同步。
完整数据、论文全文、处理输出及密钥不提交Git。协作约定见[AGENTS.md](AGENTS.md)。

早期年度采样、CCF映射、算法计划和交互原型资料保留在[第001轮](docs/iterations/001/README.md)，其历史数量与状态不作为当前汇总。
