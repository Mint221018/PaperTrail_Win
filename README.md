# 文海问津PaperTrail：论文检索、选题与追踪助手

面向科研选题前的论文探索，以及选题后的论文整理、研究脉络分析和持续追踪。

当前工作台支持从空库建立数据基础：选择计算机范围和起始年份，自动完成历史分区采集、HDFS/Spark处理、去重入库，再衔接每日更新。摘要、参考文献及公开原文可选择同时补全，或在建库后补齐。执行记录保留日期范围、结果、缺项与恢复位置。

当前正式数据库为`data/app/papertrail.db`，现有论文可用于功能开发；实际收录范围以管理台为准。个人论文集已支持保存历史、比较、恢复、分支、合并与导出。管理员可在“系统论文集”中选择已有数据，使用HDFS与PySpark生成主题候选，预览命名后发布；用户从首页选取加入个人集合。详见[第039轮](docs/iterations/039/README.md)与[第040轮](docs/iterations/040/README.md)。

检索已接入持久FTS5/BM25、全部/任一关键词、字段与短语检索、命中高亮；首次启动或存在待办时明确回退旧检索，后台分批同步。可从论文条目或论文详情进入真实引用图，也可在个人论文集的“研究脉络”查看当前分支本页成员间的引用；支持展开、年份过滤、可读列表和加入个人集合。详见[第041轮](docs/iterations/041/README.md)与[第042轮](docs/iterations/042/README.md)。

选题探索支持已发布的年度和月度热点。论文量、方向占比和聚类分布可以交互查看，点击主题可打开对应时段的论文。趋势沿用同一分析版本的统计口径，缺测、样本范围和历史对照条件会在页面提示。**全量采集和全量分析由用户在网页手动启动**。

论文检索支持题名和发表场所输入联想，以及中文关键术语的同义写法与英文检索。后端启动时默认准备本机OpenSearch，构建期间网页使用SQLite。搜索引擎可在检索页选择。见[启动与配置](docs/iterations/077/README.md)和[60万篇性能对照](docs/iterations/075/README.md)。

## 快速启动

Windows队友从[开发交接手册（PDF）](docs/development/papertrail-wsl-handoff.pdf)和[WSL 2启动与迁移步骤](docs/运行与迁移.md#wsl-2)开始；[第085轮](docs/iterations/085/README.md)记录了Windows 11＋WSL 2实机验收。Web和SQLite检索可以直接在WSL的Ubuntu内开发，OpenSearch与HDFS按任务启用。

新Mac或新检出目录先按[运行与迁移](docs/运行与迁移.md)初始化：`bash scripts/bootstrap.sh`，再用`bash scripts/doctor.sh --full`检查环境。

首次检出或更新前端后，在项目根目录构建完整工作台。项目支持Node.js 20.19及以上的20.x，或22.12及以上版本。

```bash
npm --prefix frontend ci
npm --prefix frontend run build
```

构建后由Python服务提供静态文件。启动工作台：

```bash
bash scripts/dev.sh serve --database data/app/papertrail.db --port 8769
```

浏览器打开http://127.0.0.1:8769。管理员登录信息首次启动后存于本机`data/app/papertrail-admin.txt`；普通用户可自行注册。该命令启动查询和后台任务服务；未暂停任务会恢复，明确启用的每日计划会排队。关闭浏览器不会停止后台任务，暂停的任务保持暂停。不指定数据库时也使用`data/app/papertrail.db`。

首次使用：管理员登录→管理工作台→更新中心→选择研究范围、起始年份→开始建立论文库。默认先建立目录；需要同时下载原文时，展开“选择后续补全资料”勾选。日常使用“更新最新论文”和“补齐缺失资料”，到“执行记录”查看结果、暂停或继续。

主题分析入口：管理员→管理工作台→系统论文集→默认最多300篇→生成→预览→确认发布。首版主要处理英文题名和有效摘要，缺摘要仍可用题名；结果显示年份、覆盖与质量提醒。旧环境请先运行`bash scripts/bootstrap.sh`同步新增的NumPy及SparkML兼容依赖，然后重启服务。

推荐在管理工作台补全已有论文；命令共用相同队列与管理员Key：

```bash
bash scripts/dev.sh enrich --database data/app/papertrail.db --limit 300
# 继续指定任务，不重复新建数据库或重新执行成功项。
bash scripts/dev.sh enrich --database data/app/papertrail.db --job 1
```

来源限流或服务故障时保存检查点；长等待返回退出码3，网页后台可在恢复时间继续。原有`enrich-library.sh`保留为旧的整库工具，使用说明见数据源文档。

环境使用项目Python3.12、PySpark3.5.8、已有Hadoop与Java11。完整参数、周期调用边界、其他数据入口和额度说明见[数据源与采集运行说明](docs/research/计算机论文数据源评估与接入方案.md)。周期任务模板尚未安装。

## 文档入口

- [文档索引](docs/README.md)
- [功能清单与验收标准（Markdown）](docs/development/功能清单与验收标准.md)：188项操作、前置条件、通过标准和结果记录，供组员逐项验收。
- [开发交接手册（PDF）](docs/development/papertrail-wsl-handoff.pdf) · [LaTeX源文件](docs/development/wsl-handoff.tex)
- [当前需求分析V0.10](docs/requirements/需求分析说明书.md)与[最新决策](docs/requirements/最新决策与待同步项.md)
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
Python标准库HTTP服务与SQLite提供账户隔离的本机查询与管理。前端工作台使用Vue 3、Element Plus和Vite，研究图表使用ECharts，三维论文地图使用Plotly。

- docs/：需求、调研、参考材料和逐轮迭代文档。
- src/papertrail/：采集、计算、查询投影、HTTP服务及页面。
- scripts/：独立环境配置与运行入口。
- tests/：采集、数据质量和HTTP功能验证。
- data/：本地数据及运行产物，默认不提交Git。

旧试验库保存在本机`data/retired/013/`，不会自动并入新库。历史批次数量见各轮记录，不代表当前新库收录量。旧的300篇采样脚本仅作历史实验工具，不是全量建库入口。
完整数据、论文全文、处理输出及密钥不提交Git。协作约定见[AGENTS.md](AGENTS.md)。

早期年度采样、CCF映射、算法计划和交互原型资料保留在[第001轮](docs/iterations/001/README.md)，其历史数量与状态不作为当前汇总。
