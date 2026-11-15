# 第085轮验证记录

## 本机环境准备

项目位于 `/home/mint/projects/PaperTrail`，分支 `windows-ver`，基线 `3cf6806`。Windows Git Credential Manager 中的既有组内授权用于检出；本机 WSL Git 通过 Windows 代理和凭据助手访问远端，`git fetch origin main` 成功。代理端口、Windows Git 安装位置和 WSL 网关地址仅保存在当前检出的 `.git/config`，其他机器需按自身配置重建，不写入共享文档命令或源码。

首次 `bash scripts/bootstrap.sh --python python3.12` 报 `pipefail\r: invalid option name`，原因是 Windows Git 检出的 `.sh` 为 CRLF。修复 `.gitattributes` 并将当前脚本行尾恢复为 LF 后，下一次因缺少 `ensurepip` 失败；安装 `python3.12-venv`，清空当次未完成的虚拟环境再运行，`pip check` 返回 `No broken requirements found`。

本机安装了 `openjdk-11-jdk-headless`、Docker 和 Node 24.22.3。Node 下载自官方发布包并通过 `SHASUMS256.txt` 核对。Hadoop 3.3.5 下载自 Apache Archive，tar.gz 的 SHA-512 为 `cc170df24976543a3e961a1353a194225e3ffc5d53d594dd63d71422765e1d816d1ffa877c02bf93f0183fcfbe4c10f4b7739deca69420ed83372a0b1f9d5dc7`，与发布方校验文件一致。

Hadoop 位于 `/home/mint/opt/hadoop`，本机 `core-site.xml` 使用 `hdfs://localhost:9000`，`hdfs-site.xml` 使用副本数 1 和独立的 `/home/mint/opt/hadoop-data/{namenode,datanode}`。首次格式化前确认该目录没有 NameNode `VERSION` 文件。`/etc/systemd/system/papertrail-namenode.service` 与 `papertrail-datanode.service` 以 `mint` 用户运行，`systemctl enable --now` 后均为 `active`；`hdfs dfsadmin -report` 显示 1 个 Live DataNode。这是单机伪分布式环境。`/etc/systemd/system/papertrail-web.service` 也已启用，使用独立开发库和 8769 端口。

Docker Hub 对 `opensearchproject/opensearch:3.9.0` 的请求超时；官方 ECR `public.ecr.aws/opensearchproject/opensearch:3.9.0` 拉取成功。容器 `papertrail-search` 通过项目脚本启动，`curl --noproxy '*' http://127.0.0.1:19200/` 返回 OpenSearch 3.9.0。Windows 端普通 PowerShell HTTP 请求曾受系统代理影响返回 502；加 `-NoProxy` 访问 `127.0.0.1` 后工作台返回 200。这是本机代理配置，不是应用返回的 502。

## 回归与真实链路

```text
bash scripts/doctor.sh                         -> 全部基础项通过
bash scripts/test-frontend.sh                  -> tests 148, pass 148, fail 0 (Node 24)
RUN_SPARK_TESTS=0 bash scripts/test.sh          -> Ran 523 tests, OK (skipped=7)
RUN_SPARK_TESTS=1 bash scripts/test.sh          -> Ran 523 tests in 185.376s, OK
bash scripts/doctor.sh --full --spark           -> HDFS 可访问；Spark 3 条写读与求和=3
```

真实 HTTP 烟测使用独立 `data/app/dev.db` 和一条测试论文。管理员登录、用户注册登录、论文详情、个人论文集创建/加入论文、OpenSearch 查询成功；Windows PowerShell `Invoke-RestMethod -NoProxy` 对 `/api/papers?q=WSL&backend=opensearch` 得到 `total=1`、`result_backend=opensearch`。测试账户与数据库只在本机，不在 Git。

迁移检查在 `/home/mint/projects/迁移 验收/PaperTrail` 的临时副本中执行：重新运行 bootstrap、复制停机后的开发库及其管理员凭据、运行 `doctor --full --spark`，全部通过；以 `PAPERTRAIL_OPENSEARCH_ENABLED=0` 启动 8770 端口，Windows 请求旧论文返回 `total=1`、`result_backend=sqlite`。临时副本验收后清理。原项目的 `.venv` 未复制。

## 保留事项

没有正式库、正式账号 Key 或 60 万篇索引；没有启动全量采集。DeepSeek 和 SPECTER 需要各自的 Key/模型缓存。若以后要验证大数据规模与在线来源，应另起隔离任务并记录额度、输入范围与数据版本。WSL Git 的本机代理网关可能变化，远端访问失败时应更新当前检出的代理地址并重验 `git fetch`。
