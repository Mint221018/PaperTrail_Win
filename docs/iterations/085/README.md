# 第085轮 Windows 11＋WSL 2 实机迁移验收

## 目标与范围

在 Windows 11 的 WSL 2 Ubuntu 上从 Gitee 检出项目，重建依赖，并验证工作台、账户与论文集、SQLite/OpenSearch 检索、HDFS/PySpark 数据链路。代码改动保持 macOS 原有默认路径可用。本轮使用独立开发库和一条本机测试论文；不启动全量采集，不迁移组员的正式数据库。

验收条件：Windows 能访问 WSL 工作台；前后端回归通过；真实 OpenSearch 查询与 HDFS/Spark 小样本往返通过；在含中文和空格的新目录重建环境并读取已有开发数据。

## 环境与基线

- 日期：2026-11-15。Windows 11 家庭中文版，系统版本 10.0.26300.0；WSL 2 `Ubuntu 24.04.4 LTS`，用户 `mint`。
- 基线：Gitee `main` 的 `3cf6806`；本地工作分支 `windows-ver`，主目录 `/home/mint/projects/PaperTrail`。
- Python 3.12.3、PySpark 3.5.8、Java 11.0.33、Hadoop 3.3.5、Node 24.22.3 LTS、Docker 29.1.3、OpenSearch 3.9.0。
- 开发库：`data/app/dev.db`，管理员凭据保存在同目录的 `dev-admin.txt`，均不提交 Git。HDFS 是 WSL 内单机伪分布式，1 个 DataNode；本轮没有验证多机性能。

## 实施与跨平台修复

1. Windows Git 已能访问组内私有 Gitee，最初的 WSL Git 没有凭据和代理配置，直接克隆停在远程传输。先由 Windows Git 检出，再复制到指定的 WSL Linux 文件系统；随后仅在本机 `.git/config` 配置 Windows Git Credential Manager 和可达的 Windows 代理地址，WSL 内 `git fetch origin main` 已成功。该地址可能随 WSL 网络重建变化，不能提交到仓库；访问令牌也未复制进项目。
2. Windows Git 的 `core.autocrlf` 曾把 Bash 脚本检出为 CRLF，`bootstrap.sh` 报 `pipefail\r: invalid option name`。`.gitattributes` 新增 `*.sh text eol=lf`，使 Mac、Windows Git 和 WSL 检出时脚本均为 LF。本机把已检出的脚本还原成 LF 后完成初始化。
3. Ubuntu 的 Python 3.12 原先缺少 `python3.12-venv`，安装后重建 `.venv`。Ubuntu 仓库提供的 Node 18 缺少测试所需的默认 Web Crypto，16 项前端测试失败；改用官方 Node 24 LTS 并通过本机 `.env` 的 `PAPERTRAIL_NODE` 指定后，148 项全部通过。网页运行本身不依赖 Node。
4. 安装 Java 11、Hadoop 3.3.5 与本机 Docker。仅在确认 NameNode 数据目录不存在后格式化**新建的开发 NameNode**，没有处理其他 HDFS 数据。HDFS 的 NameNode/DataNode 由本机 systemd 服务管理，避免短时终端结束后进程收到 SIGHUP。
5. Docker Hub 在本机连接超时，OpenSearch 官方 Amazon ECR 镜像可用。`scripts/opensearch-local.sh` 新增 `PAPERTRAIL_OPENSEARCH_IMAGE` 配置，默认仍是原 Docker Hub 地址；本机 `.env` 使用 `public.ecr.aws/opensearchproject/opensearch:3.9.0`。现有容器按原镜像复用，改配置仅影响新建容器。

## 实际验证

| 检查 | 结果 |
| --- | --- |
| `bash scripts/doctor.sh` | Python、依赖、FTS5、目录写入、Java 和 Node 通过 |
| `RUN_SPARK_TESTS=1 bash scripts/test.sh` | 523 项通过，无跳过；测试报告 `OK` |
| `bash scripts/test-frontend.sh`（Node 24） | 148 项通过，0 失败 |
| `bash scripts/doctor.sh --full --spark` | HDFS `hdfs://localhost:9000/user/mint/papertrail` 可访问；Spark 真实写入并读取 3 条 Parquet 记录，求和为 3，诊断目录清理 |
| `bash scripts/dev.sh serve --database data/app/dev.db --port 8769` | Windows 访问 `http://127.0.0.1:8769/` 返回 HTTP 200 |
| 独立开发库 HTTP 烟测 | 管理员登录、普通用户注册与登录、论文详情、论文集创建与加入论文、真实 OpenSearch 检索均通过；Windows 请求返回 `total=1, result_backend=opensearch` |
| 中文及空格目录迁移 | `/home/mint/projects/迁移 验收/PaperTrail` 重新建 `.venv`，`doctor --full --spark` 通过；迁入的开发库在 Windows 访问 8770 端口时返回 `total=1, result_backend=sqlite` |

测试论文只有一条，标识由 `wsl-smoke-001` 计算 SHA-256 得到，作为可重复的本机烟测数据。迁移副本的数据库和管理员凭据没有进入 Git。真实 OpenSearch 索引由独立开发库自动建立；HDFS 诊断仅清理自身随机目录。

## 使用与恢复

正常开发在 WSL 内运行：

```bash
cd ~/projects/PaperTrail
bash scripts/doctor.sh --full --spark
bash scripts/dev.sh serve --database data/app/dev.db --port 8769
```

Windows 浏览器访问 `http://127.0.0.1:8769`。本机 Docker、HDFS 和开发工作台已注册为 systemd 服务；若 WSL 重启后不可用，先检查 `systemctl status docker papertrail-namenode papertrail-datanode papertrail-web`，然后重跑诊断。只做轻量网页开发时，可停止本机工作台服务，再在命令前设置 `PAPERTRAIL_OPENSEARCH_ENABLED=0` 手动启动，仍可用 SQLite。外部数据源 Key 在账户页设置；不把 `.env`、开发数据库或凭据提交仓库。

## 验收边界与下一步

本轮没有全量论文数据、外部来源凭据、DeepSeek Key 或 SPECTER 模型缓存，因此没有声称 60 万篇索引重建、真实在线采集、AI 命名及语义模型在此机完成。相关模块的自动化回归已通过，使用这些功能前按任务配置数据和额度，并从网页手动启动小范围任务。Mac 上原有实测结论见前序迭代；本轮只证明当前 Windows/WSL 机器。

具体命令、校验输出和本机系统配置见 [验证记录](evidence/verification.md)。
