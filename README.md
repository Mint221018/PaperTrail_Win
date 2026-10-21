# 文海问津PaperTrail：论文检索、选题与追踪助手

面向科研选题前的论文探索，以及选题后的论文整理、研究脉络分析和持续追踪。

当前状态：第001轮进行中。首个可运行增量已完成：公开机器学习样本采集、HDFS存储、PySpark清洗及年度统计、本地论文检索、论文集保存。尚未实现前沿推荐、多用户认证、论文内容版本和集合历史。

## 快速启动

现有环境已安装项目独立Python3.12环境与PySpark3.5.8，复用Hadoop的Java11：

```bash
cd /Users/tonylizt/Projects/PaperTrail
bash scripts/dev.sh serve
```

浏览器打开http://127.0.0.1:8765。若已有服务正在运行，直接访问即可。
完整的采集、HDFS、处理、发布及测试步骤见[第001轮运行指南](docs/iterations/001/运行指南.md)。

## 文档入口

- [文档索引](docs/README.md)
- [当前需求分析V0.3](docs/requirements/需求分析说明书.md)
- [最新决策及需求调整](docs/requirements/最新决策与待同步项.md)
- [第一次迭代](docs/iterations/001/README.md)
- [验证与复盘](docs/iterations/001/验证与复盘.md)

## 技术与目录

HDFS保存原始及处理数据；PySpark完成批量清洗、关联和统计。
Python标准库HTTP服务与SQLite提供单用户本地查询原型，后续再按实际需要演进前后端和业务数据库。

- docs/：需求、调研、参考材料和逐轮迭代文档。
- src/papertrail/：采集、计算、查询投影、HTTP服务及页面。
- scripts/：独立环境配置与运行入口。
- tests/：采集、数据质量和HTTP功能验证。
- data/：本地数据及运行产物，默认不提交Git。

当前100条样本按相关性截取，只验证数据链路；年度分布不能代表全领域热点。
完整数据、论文全文、处理输出及密钥不提交Git。协作约定见[AGENTS.md](AGENTS.md)。

新增年度采样增量：已按2020—2026年采集350条来源记录并用Spark完成规则校验，去重后252篇。见[年度数据质量报告](docs/iterations/001/年度数据质量报告.md)。

已增加官方CCF场所映射与Agent相关性初查；算法实现和评价范围见[算法方案](docs/iterations/001/算法方案与评价计划.md)。

核心交互原型已可体验：运行bash scripts/dev.sh serve --port 8766后访问http://127.0.0.1:8766/#explore。详见[原型走查与真实/演示边界](docs/iterations/001/核心交互原型与走查.md)。
