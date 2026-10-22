# 文海问津PaperTrail：论文检索、选题与追踪助手

面向科研选题前的论文探索，以及选题后的论文整理、研究脉络分析和持续追踪。

当前状态：已形成交互原型，第002轮完成338,239篇人工智能CCF场所目录候选的批量处理；这些记录不都具备摘要和全文。第003轮完成六方向300篇完整数据链路验证。300篇均有摘要与引用信息，298篇已取得公开原文并提取文本，2篇来源不可用。HDFS与PySpark处理及查询发布已验证，提供一键更新命令。第004轮增加本地PDF阅读、正式发表入口及完整可读参考文献，自动取得29篇来源标注的公开正式版。自动热点推荐、完整论文版本管理与集合历史仍待实现。

第005轮增加登录、管理员工作台与按日更新：验收时新增748篇元数据、查询库1,048篇；之后规模随管理员任务变化，以页面实际统计为准。完整全文样本仍按第003—004轮单列。

## 快速启动

查看当前论文库、本地PDF和参考文献：

```bash
cd /Users/tonylizt/Projects/PaperTrail
bash scripts/dev.sh serve --database data/app/pilot.db --port 8769
```

浏览器打开http://127.0.0.1:8769。管理员登录信息首次启动后存于本机`data/app/pilot-admin.txt`；普通用户可自行注册。该命令启动查询和后台任务服务；未暂停任务会恢复，明确启用的每日计划会排队。关闭浏览器不会停止后台任务，暂停的任务保持暂停。不指定数据库时使用较早的原型库`data/app/papertrail.db`。

运行六方向300篇采集与更新：

```bash
bash /Users/tonylizt/Projects/PaperTrail/scripts/run-pipeline.sh
```

只补全已有库的正式版与参考文献：

```bash
bash /Users/tonylizt/Projects/PaperTrail/scripts/enrich-library.sh
```

环境使用项目Python3.12、PySpark3.5.8、已有Hadoop与Java11。完整参数、周期调用边界、其他数据入口和额度说明见[数据源与采集运行说明](docs/research/计算机论文数据源评估与接入方案.md)。周期任务模板尚未安装。

## 文档入口

- [文档索引](docs/README.md)
- [当前需求分析V0.5](docs/requirements/需求分析说明书.md)与[最新决策](docs/requirements/最新决策与待同步项.md)
- [第002轮：DBLP目录与跨源处理](docs/iterations/002/数据流程验证记录.md)
- [第003轮：300篇完整链路](docs/iterations/003/README.md)
- [第004轮：本地阅读、正式版与完整参考文献](docs/iterations/004/README.md)
- [第005轮：管理工作台与按日更新](docs/iterations/005/README.md)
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
