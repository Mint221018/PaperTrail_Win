# PaperTrail Win

文海问津 PaperTrail 的 Windows＋WSL 2 开发版。它把论文检索、论文集、引用图、研究趋势和系统论文集管理放在同一个工作台里。

本仓库从已在 Windows 11＋WSL 2 运行的 `65f6d5e` 继续开发。它包含新版 Vue 工作台和 SciBERT 固定 11 主类分类。原版项目、需求和上游迭代见 [Gitee PaperTrail](https://gitee.com/hMintT/PaperTrail)。

## 下载完整 Windows 版

[Windows v0.1.0 发行页](https://github.com/Mint221018/PaperTrail_Win/releases/tag/windows-v0.1.0)的 `PaperTrail_Win-v0.1.0-full.zip` 包含完整项目、已构建的网页和配套 SciBERT 模型。解压后从包内的 `开始运行.md` 开始。GitHub 自动生成的源码压缩包对应常规 Git 检出。

## 在 Windows 上启动

在 PowerShell 中执行 `wsl -l -v`，确认使用 WSL 2。已验证的搭配是 Ubuntu 24.04、Python 3.12 和 Node.js 24。把项目与 SQLite 数据库放在 Ubuntu 的 Linux 文件系统，比如 `~/projects`。

以下命令在 **WSL Ubuntu** 里执行。安装 Python 和 Git 后，先确认 WSL 里的 `node --version` 为可用的 Node 24。

```bash
sudo apt update
sudo apt install -y git python3.12 python3.12-venv

mkdir -p ~/projects
cd ~/projects
git clone https://github.com/Mint221018/PaperTrail_Win.git
cd PaperTrail_Win

bash scripts/bootstrap.sh --python python3.12
bash scripts/doctor.sh
npm --prefix frontend ci
npm --prefix frontend run build

PAPERTRAIL_OPENSEARCH_ENABLED=0 bash scripts/dev.sh serve --database data/app/dev.db --port 8769
```

在 Windows 浏览器打开 [http://127.0.0.1:8769](http://127.0.0.1:8769)，保持运行服务的 WSL 终端打开。首次启动会初始化 `dev.db`，初始管理员信息在同目录的 `dev-admin.txt`。已有迁入数据库时，用 `--database` 指向它。已有 `.env` 时，检查里面的检索配置符合预期。

首次登录可验收账号与工作台。要看到论文，管理员在「更新中心」选择范围建立论文库，或先迁入已有开发库。含数据的更新、分析和补全任务会在后端执行。

## 按功能启用服务

| 要做什么 | 所需环境 |
| --- | --- |
| 打开网页、管理账号、基础检索 | 上面的 WSL＋SQLite 启动方式 |
| 使用 OpenSearch 检索 | 可用的 Docker 和 OpenSearch，索引可从 SQLite 重建 |
| 采集、处理、生成论文集或统计 | JDK 11、Hadoop 3.3.5 和可访问的 HDFS。先运行 `bash scripts/doctor.sh --full --spark` |
| 用 SciBERT 给系统论文集分主类 | HDFS、Spark、分类依赖及本地模型，见下节 |

## 启用 SciBERT 分类

在项目根目录安装分类依赖：

```bash
.venv/bin/python -m pip install -e '.[topic-classifier]'
.venv/bin/python -m pip check
```

把组内交接的 `scibert-tuned.pt`、`auxiliary.joblib`、`config.json` 和 `vocab.txt` 一起放入 `data/models/papertrail-classification-107/`。这四个文件要单独交接。重启后端，用管理员账号进入「管理工作台 → 系统论文集」，选择「SciBERT 论文主类分类」，先生成小样本，核对代表论文和实际分组后再发布。

算法根据题名和摘要从 11 个预设主类中选择一个，只显示有论文的组。原有 TF-IDF 和配置可用时的 SPECTER 聚类均可继续选用。WSL 上已跑通 24 篇的分类小样本，生成了 9 个候选组。算法部署与实验口径见 [第110轮](docs/iterations/110/README.md)。

## 开发与交接

- [运行与迁移](docs/运行与迁移.md)覆盖 WSL、附加服务、网页连通性排查和数据备份。
- [功能清单与验收标准](docs/development/功能清单与验收标准.md)可供组员逐项验收。
- [文档索引](docs/README.md)汇总需求、设计以及历史迭代。
- [Windows 实机验收](docs/iterations/085/README.md)记录 OpenSearch 和 HDFS/Spark 小样本。 [在线采集验收](docs/iterations/087/README.md)记录从 OpenAlex 采集到网页检索的两篇实测。
- [Windows 版建仓记录](docs/iterations/115/README.md)记录当前版本和可复现检查。

`frontend/` 存放新版界面，`src/papertrail/` 存放后端，`scripts/` 提供环境和启动入口，`tests/` 是回归测试。日常回归可执行：

```bash
bash scripts/test-frontend.sh
RUN_SPARK_TESTS=0 bash scripts/test.sh
```

数据库、论文全文、模型权重、OpenSearch 索引和密钥在 Git 之外交接。更新前端后重新运行 `npm --prefix frontend run build`。协作约定见 [AGENTS.md](AGENTS.md)。
