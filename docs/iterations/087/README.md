# 第087轮：WSL 真实在线采集至查询发布验收

## 目标和边界

2026-11-19，在用户已于本机配置 OpenAlex API Key 后，完成两篇真实来源论文的在线采集、本地原始响应保留、HDFS 上传、PySpark 清洗、Parquet 写入、独立 SQLite 查询投影发布，以及 Windows 浏览器到 WSL 服务的 HTTP 检索。整个流程与第086轮交接开发库隔离，不修改其 621 篇样本。只验证小批次功能与可迁移运行，不代表全量覆盖或多机性能。

Key 从 WSL 项目根目录本机 `.env` 加载，未记录在命令、报告或 Git 中。最初的变量检测命令受 PowerShell 引号展开影响误报为未配置；随后通过 `source scripts/env.sh` 和只判断变量是否存在的命令核实 Key 已加载，采集实际成功。

## 实际步骤和证据

1. 运行 `bash scripts/dev.sh collect --query "machine learning" --limit 2 --cutoff 2026-11-18 --output data/raw/wsl-20261119-online-key`，返回批次 `fa3f0bc25bc71a5b`。批次 `manifest.json` 为 `status=complete`、`records=2`，保存一页真实 OpenAlex 原始响应及两条规范化 JSONL。来源总命中数为 811,914，这不是本库收录数；本次仅截取相关性排序的两篇。
2. 两篇的 OpenAlex 身份为 `https://openalex.org/W3153990350`（Machine learning and deep learning，2021-04-08）和 `https://openalex.org/W3006150655`（Machine Learning in Python: Main Developments and Technology Trends in Data Science, Machine Learning, and Artificial In...，2020-04-04）。本地 `records.jsonl` SHA-256：`23f396db44b006c846ae8d7c3e1ef08d445aed2ed3847b207edb4e3a8fd78a37`。
3. 运行 `bash scripts/dev.sh upload --batch data/raw/wsl-20261119-online-key/fa3f0bc25bc71a5b --destination hdfs://localhost:9000/user/mint/papertrail/wsl-20261119-online-key`，成功上传原始响应、批次清单和规范化记录。HDFS 读回 `records.jsonl` 的 SHA-256 与本地相同。
4. 运行 `bash scripts/dev.sh process --input hdfs://localhost:9000/user/mint/papertrail/wsl-20261119-online-key/fa3f0bc25bc71a5b/records.jsonl --output hdfs://localhost:9000/user/mint/papertrail/wsl-20261119-online-key/fa3f0bc25bc71a5b/processed --report data/reports/wsl-online-key-report.json --cutoff 2026-11-18`。PySpark 3.5.8 从 HDFS 读入 2 条、有效 2 条、隔离 0 条、去重后 2 篇；HDFS Parquet 有 `year=2020` 和 `year=2021` 两个分区及 `_SUCCESS`。
5. 运行 `bash scripts/dev.sh publish --input hdfs://localhost:9000/user/mint/papertrail/wsl-20261119-online-key/fa3f0bc25bc71a5b/processed/papers --report data/reports/wsl-online-key-report.json --database data/app/wsl-online-key.db`，写入 2 条。数据库 `PRAGMA integrity_check=ok`，两条 `source_record_id` 与采集结果相同。
6. 用独立库在 WSL 运行工作台 8772 端口；Windows 请求 `http://localhost:8772/` 返回 HTTP 200，`/api/papers?q=machine%20learning&backend=sqlite` 返回 HTTP 200、`total=2`、`result_backend=sqlite`。首次管理员凭据保存在本机 `data/app/wsl-online-key-admin.txt`。服务使用 SQLite 模式；第086轮已对交接库验证 OpenSearch，本轮不重复构建索引。

## 结论和接续

“在线采集→HDFS→PySpark→Parquet→SQLite 发布→Windows HTTP 查询”已在本机独立小批次真实跑通。此前匿名搜索的 429 在配置 Key 后消失。采集是两篇按查询相关性截取的 2020/2021 年论文，不证明 2026 年日更新、全量数据处理、PDF 补全、真实多机吞吐或历史交接归档重放。若下一步要验收管理员网页中的建库或更新队列，应在独立库选择受控日期和小范围执行，并单独记录任务状态与额度。

本轮仅提交验证文档；`.env`、Key、数据库、原始响应、HDFS 和处理结果均留在本机。
