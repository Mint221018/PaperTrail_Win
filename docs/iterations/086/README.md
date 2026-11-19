# 第086轮：交接开发库与 WSL 全流程验收

## 目标、范围与验收条件

2026-11-19，在 `windows-ver` 分支接收队友给出的开发数据包，保持原有本机开发库和交接源文件不变。验收交接 README 列出的检索、选题、引用和个人论文集功能，并通过真实 HDFS/PySpark 对独立小批次完成上传、清洗、发布与 HTTP 检索。在线采集须单独记录，不把离线构造样本算作成功采集。任务不包括全量性能、PDF、外部模型或多机性能。

输入为 Windows 目录 `PaperTrail-开发数据交接` 中的 `README.md` 和 `dev.db`，配套主线提交 `3cf6806`；当前 WSL 分支提交为 `46a3f03`。交接源库 9,740,288 字节，SHA-256 为 `dc3105b5240172bc2d713b2ccf5192ae4c87b082605a364be3218727f938fc10`，Windows 和 WSL 复制后均一致。SQLite `PRAGMA integrity_check` 为 `ok`。

## 实施与结果

1. 原有 `data/app/dev.db` 保留。交接库复制为 `data/app/teammate-dev.db`，首次启动生成独立的 `data/app/teammate-dev-admin.txt`。服务在 WSL 的 8771 端口启动，Windows 可访问 `http://localhost:8771`。开发库副本在管理员初始化和测试账户创建后会变动，因此其后续校验和不再等于只读交接源文件。
2. SQLite 搜索 `model` 得到 211 条，叠加 CCF A 类筛选为 1 条；FTS 索引为就绪、已处理 621 篇。系统论文集共 12 个，成员总数 572；2026 年 10 月月度热点处于就绪状态，返回 12 个主题。交接库共有 7,063 条参考记录，65 条两端均在样本内。
3. 按完整题名检索 `HarnessPAI: An Evolving Harness for Physical AI` 得到 1 篇；详情有 39 条参考文献。引用图双向返回 26 节点/25 边，引用它的方向 2 节点/1 边，它引用的方向 40 节点/39 边。
4. 用本地新建测试账户完成注册/登录，创建个人论文集、收藏该论文、保存历史、建立分支；独立管理员登录后首页概览显示 621 篇。测试账号和其数据只写入交接库副本。
5. 启用 OpenSearch 后后台显示索引就绪，共 621 篇。OpenSearch 对 `model`、CCF A 类的结果分别为 211、1，与 SQLite 一致。
6. `bash scripts/doctor.sh --full --spark` 返回 0：HDFS 可访问，Spark 实际写入读取 3 条记录、求和 3，并清理诊断临时目录。
7. 离线批次使用 3 条**本机生成的测试记录**（其中 1 条故意空题名），路径 `data/raw/wsl-handoff-offline/wsl-20261119-offline`，不属于 OpenAlex 采集，也不来自交接库。顺序运行 `bash scripts/dev.sh upload`、`process`、`publish`：HDFS 上传成功；PySpark 3.5.8 从 HDFS 读入 3 条，2 条有效、1 条隔离，2 条唯一论文写为 HDFS Parquet；独立库 `data/app/wsl-handoff-offline.db` 发布 2 条；真实 HTTP 请求 `/api/papers?q=WSL&backend=sqlite` 返回 200、总数 2。此环境是 `local[2]` 与单 DataNode，只证明本机链路。
8. 尝试 `bash scripts/dev.sh collect --query "machine learning" --limit 2 --cutoff 2026-11-18 --output data/raw/wsl-20261119-smoke`，采集失败并保留 `status=failed` 清单。再次用同样的匿名查询直接探测，OpenAlex 返回 HTTP 429、`Retry-After: 38`；响应解释为匿名搜索在搜索集群高负载期间暂时限流，并提示免费 API Key。因此“在线真实采集→HDFS/Spark→发布”尚未跑通，不能由离线批次代替该结论。

## 接续步骤

- 用户在 WSL 本机设置有效 OpenAlex API Key，或等待匿名搜索恢复后再次验证。命令行采集从 `OPENALEX_API_KEY` 环境变量读取；网页管理员采集可在管理员账户中设置并验证 Key。不要把密钥、数据库或管理员凭据提交 Git。
- 获取来源访问后，用 2 篇左右的真实响应在**独立数据库和独立 HDFS 批次**完成采集、上传、Spark 清洗、发布、HTTP 检索与管理台检查，记录来源日期和批次路径。交接包没有原始 OpenAlex 页面、HDFS 归档或 PDF，若需重放队友的历史采集，须另请队友提供相应归档。
- 交接库适用于界面和业务功能开发；其 621 篇是抽样，不用于论证全量覆盖或 60 万篇性能。外部补全、真实全量分析及模型生成需各自的数据、额度和模型环境，按后续任务逐项验收。

本轮只添加验证文档；所有数据库、凭据、HDFS 和运行产物留在本机，均未提交。
