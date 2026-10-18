# macOS M5 Pro：Hadoop 3.3.5 伪分布式安装与使用手册

> **课程**：软件产品综合研发实践（阶段二）  
> **设备**：MacBook Pro（Apple M5 Pro / ARM64）  
> **操作系统**：macOS 26.5.1  
> **Hadoop 版本**：3.3.5  
> **部署模式**：单节点 HDFS 伪分布式 + MapReduce 本地执行（**不启用 YARN**）  
> **整理日期**：2026-10-11  
> **状态**：HDFS 服务和 MapReduce Grep 示例已成功验证

## 1. 部署目标和最终结论

本次部署参考教师提供的《Hadoop安装和部署.pdf》第 2.3 节，重点对应第 13—18 页的“2.3.6 Hadoop 伪分布式安装”。课件使用 Ubuntu Linux 的命令和 `/usr/local/hadoop` 目录；本机改用 macOS 原生安装，保持 Hadoop 版本、HDFS 配置原理与 Grep 验证流程一致。

**最终结论：安装、启动和计算验证成功。** 本机目前可在单台 Mac 上运行 NameNode、DataNode、SecondaryNameNode 三个 HDFS 服务，使用 HDFS 保存输入与输出数据，在本地运行 MapReduce Grep 示例，且不需要 YARN。

已验证的证据：

| 验证项 | 实际结果 | 依据 |
|---|---|---|
| Hadoop 专用 Java | Java `11.0.32.1` | NameNode 格式化日志 `STARTUP_MSG: java = 11.0.32.1` |
| NameNode 初始化 | 成功 | 日志含 `has been successfully formatted` |
| HDFS Java 进程 | `NameNode`、`DataNode`、`SecondaryNameNode` 均存在 | `jps` 输出（见下文） |
| DataNode 健康度 | Live Nodes = **1**，Dead Nodes = **0** | NameNode Web UI 截图 |
| HDFS 数据操作 | 能读取 HDFS 输入，写入 HDFS 输出 | MapReduce 日志中 HDFS 读写计数，以及 `hdfs dfs -cat` 结果 |
| MapReduce Grep | `map 100% reduce 100%`，两个 local job 均成功 | 终端运行日志 |
| YARN | **未要求，也未配置** | 当前课件的伪分布式实验仅需 HDFS + 本地 MapReduce |

当时的 `jps` 输出为：

```text
5285 SecondaryNameNode
5046 NameNode
5803 Jps
5149 DataNode
```

Web UI 中还显示：Safemode is off、Configured Capacity 约 926.3 GB、DFS Remaining 约 602.8 GB。这些数值来自 DataNode 所在的本地文件系统，**并不是 Hadoop 单独预留了 926 GB**；空间会随 Mac 的实际磁盘使用而变化。

> **状态核对说明**：提供的 Web UI 截图显示 `1 files and directories, 0 blocks`，而先前的 MapReduce 日志确认曾在 HDFS 中成功写入输出文件。两份证据可能反映不同的页面状态或 HDFS 内容状态，不能仅凭截图确认目前 HDFS 内仍保留所有实验数据。如需检查，刷新页面并执行 `hdfs dfs -ls -R /user/tonylizt`、`hdfs dfsadmin -report`，以命令实时结果为准。

---

## 2. 环境信息与部署方案

### 2.1 安装前的实际环境

| 项目 | 实际信息 |
|---|---|
| macOS | 26.5.1，Build 25F80 |
| CPU 架构 | `arm64` |
| Homebrew | 7.0.7 |
| 安装前的默认 Java | Temurin OpenJDK `25.0.4.1` |
| 安装前的 Hadoop | `which hadoop` 返回 `hadoop not found` |
| 安装前目录 | `~/opt` 和 `~/var` 不存在，后续新建 |
| macOS 用户名 | `tonylizt` |

**Java 版本原则**：原来的 Java 25 保留；另外安装 Java 11，并在 Hadoop 自己的 `hadoop-env.sh` 里指定 Java 11。这样不需要为了运行 Hadoop 改动其他课程项目的默认 JDK。

**平台说明**：Hadoop 3.3.5 的官方目标环境主要是 GNU/Linux，macOS ARM64 原生运行可能遇到原生库相关提示。本次基础 HDFS + 本地 MapReduce 已验证可用，不能由此推断所有 Hadoop 生态组件（例如 YARN、Hive、Spark）在该平台上均无兼容性问题。

### 2.2 本次架构

```text
MacBook Pro M5 Pro（macOS / ARM64）
│
├── JDK 11（Hadoop 进程专用）
│
├── Hadoop 3.3.5
│   │
│   ├── HDFS（伪分布式，所有服务运行在本机）
│   │   ├── NameNode          元数据管理；RPC localhost:9000
│   │   ├── DataNode          存储 HDFS 数据块；副本数 1
│   │   └── SecondaryNameNode 元数据检查点
│   │
│   └── MapReduce（LocalJobRunner：本地计算）
│       ├── 输入：HDFS
│       └── 输出：HDFS
│
└── 不启动 YARN ResourceManager / NodeManager
```

为什么不需要 YARN？老师课件第 13—18 页只配置 `core-site.xml`、`hdfs-site.xml`，通过 `start-dfs.sh` 启动 HDFS，再用自带的 Grep 示例读写 HDFS。没有要求启动 `start-yarn.sh`，也没有要求配置 `mapreduce.framework.name=yarn`。因此当前方案既是**HDFS 伪分布式**，又是**MapReduce 本地执行**；这两件事不矛盾。

---

## 3. 本地目录规划与最终文件结构

采用“**程序目录、运行数据、课程项目**”分离的方式。

### 3.1 目录总览

下面是本次采用的安装路径与规划路径。`[已验证]` 表示能从已提供的命令或日志确认；`[规划]` 表示已按部署步骤设计，个别目录是否有实际文件仍需以本机 `ls` 检查。

```text
/Users/tonylizt/
├── opt/                                      [安装时新建]
│   ├── hadoop-3.3.5/                        [安装目录，按本次方案]
│   │   ├── bin/                             Hadoop / hdfs / yarn 等 CLI
│   │   ├── sbin/                            start-dfs.sh / stop-dfs.sh 等脚本
│   │   ├── etc/
│   │   │   └── hadoop/
│   │   │       ├── hadoop-env.sh            JDK 11 和日志/PID 路径
│   │   │       ├── core-site.xml            默认文件系统地址
│   │   │       ├── hdfs-site.xml            副本数、NameNode/DataNode 路径
│   │   │       └── workers                  localhost
│   │   ├── share/hadoop/mapreduce/          MapReduce 示例 JAR
│   │   └── ...
│   └── hadoop -> hadoop-3.3.5               [规划采用的软链接]
│
├── var/
│   └── hadoop/
│       ├── hdfs/
│       │   ├── name/                        [已验证：成功格式化]
│       │   │   └── current/                 NameNode 持久化元数据
│       │   └── data/                        [DataNode 已运行；路径来自配置]
│       ├── tmp/                             Hadoop 临时数据
│       ├── logs/                            Hadoop 守护进程日志
│       ├── pids/                            Hadoop 守护进程 PID
│       └── yarn/                            [预留，不代表已启用 YARN]
│           ├── local/
│           └── logs/
│
├── Projects/
│   └── Hadoop-Lab/                         [课程项目目录规划]
│       ├── src/                             自己编写的 MapReduce 程序
│       ├── input/                           本地测试输入
│       ├── output/                          本地导出的实验结果
│       └── README.md                        可按需创建
│
├── .ssh/
│   ├── id_ed25519                           [已生成，本机 SSH 私钥]
│   ├── id_ed25519.pub                       [已生成，本机 SSH 公钥]
│   ├── authorized_keys                      [已写入公钥]
│   ├── config                               原本已存在的 SSH 客户端配置
│   └── known_hosts                          SSH 已知主机指纹
│
└── .zshrc                                   Hadoop CLI 环境变量

/opt/homebrew/opt/openjdk@11/                Homebrew 管理的 Java 11
```

实际 Hadoop 安装目录通过 `~/opt/hadoop` 软链接统一访问；实际程序内容位于 `~/opt/hadoop-3.3.5/`。这样将来安装新版本时，只需切换软链接，而不必在每条命令中写版本号。

**HDFS 里的路径与 macOS 本地路径不同**：

- 本地文件：`/Users/tonylizt/Projects/Hadoop-Lab/input/`
- HDFS 逻辑目录：`/user/tonylizt/input/`
- HDFS NameNode 服务：`hdfs://localhost:9000`

例如，`hdfs dfs -put` 会把前者的文件写入 HDFS，而不是普通的本地复制。

### 3.2 核对实际目录的命令

```bash
ls -ld ~/opt/hadoop ~/opt/hadoop-3.3.5
ls -la ~/var/hadoop/
ls -la ~/var/hadoop/hdfs/name/current/
ls -la ~/var/hadoop/hdfs/data/
ls -la ~/Projects/Hadoop-Lab/
```

如果课程项目目录尚未创建，可以随时补建；如果 YARN 预留目录为空，也完全正常。

---

## 4. 从零复现：完整正确安装流程

> 以下命令用于**一台尚未安装本方案 Hadoop、且尚未格式化过 HDFS 的新 Mac**。你现在的电脑已经完成部署，**不要整套重复执行**，尤其不要再次格式化 NameNode 或覆盖已有 XML 配置。后续日常使用请直接看第 5 节。

### Step 0：检查环境

```bash
sw_vers
uname -m
brew --version
java -version
which hadoop
```

预期：CPU 为 `arm64`，Homebrew 正常。本机原有 Java 25 不影响 Hadoop 后续绑定 Java 11。

macOS 的 zsh 交互终端有时会把粘贴的 `# 注释` 当成命令并出现 `zsh: command not found: #`，可以先执行：

```bash
setopt interactivecomments
```

### Step 1：建立目录

```bash
mkdir -p ~/opt
mkdir -p ~/var/hadoop/hdfs/name ~/var/hadoop/hdfs/data
mkdir -p ~/var/hadoop/tmp ~/var/hadoop/logs ~/var/hadoop/pids
mkdir -p ~/Projects/Hadoop-Lab/src ~/Projects/Hadoop-Lab/input ~/Projects/Hadoop-Lab/output

# 可选：仅为未来 YARN 实验预留，不需要启动 YARN
mkdir -p ~/var/hadoop/yarn/local ~/var/hadoop/yarn/logs
```

### Step 2：用 Homebrew 安装 Java 11

```bash
brew install openjdk@11
brew --prefix openjdk@11
"$(brew --prefix openjdk@11)/libexec/openjdk.jdk/Contents/Home/bin/java" -version
```

版本应为 Java 11。**不要为了 Hadoop 把 Java 11 全局设成默认 Java**；原 Java 25 继续供其他开发任务使用。

### Step 3：下载安装 Hadoop 3.3.5

```bash
cd ~/opt
curl -fL --retry 3 -O \
  https://archive.apache.org/dist/hadoop/common/hadoop-3.3.5/hadoop-3.3.5.tar.gz

# 可选但推荐：用 Apache 官方 SHA-512 校验文件核对下载完整性
curl -fL -O \
  https://archive.apache.org/dist/hadoop/common/hadoop-3.3.5/hadoop-3.3.5.tar.gz.sha512
shasum -a 512 hadoop-3.3.5.tar.gz
cat hadoop-3.3.5.tar.gz.sha512

# 确认下载包无误后解压（仅首次安装）
tar -xzf hadoop-3.3.5.tar.gz
ln -s hadoop-3.3.5 hadoop
```

`ln -s` 只在软链接不存在时执行；如果已存在，不要无条件覆盖。官方发布归档：<https://archive.apache.org/dist/hadoop/common/hadoop-3.3.5/>。

### Step 4：配置终端的 Hadoop 环境变量

编辑 `~/.zshrc`：

```bash
nano ~/.zshrc
```

在末尾加入（**只需加一次**）：

```bash
# Hadoop 3.3.5 CLI
export HADOOP_HOME="$HOME/opt/hadoop"
export HADOOP_CONF_DIR="$HADOOP_HOME/etc/hadoop"
export PATH="$HADOOP_HOME/bin:$HADOOP_HOME/sbin:$PATH"
```

使之生效并检查：

```bash
source ~/.zshrc
echo "$HADOOP_HOME"
```

预期是 `/Users/tonylizt/opt/hadoop`。

**给 Hadoop 单独设置 Java 11**。打开：

```bash
nano "$HADOOP_CONF_DIR/hadoop-env.sh"
```

在文件末尾加入（仅首次配置）：

```bash
export JAVA_HOME="/opt/homebrew/opt/openjdk@11/libexec/openjdk.jdk/Contents/Home"
export HADOOP_LOG_DIR="/Users/tonylizt/var/hadoop/logs"
export HADOOP_PID_DIR="/Users/tonylizt/var/hadoop/pids"
```

然后检查：

```bash
hadoop version
```

应输出 `Hadoop 3.3.5`。NameNode 后续实际日志证实运行的是 Java `11.0.32.1`。

### Step 5：启用 SSH 并配置本机免密登录

macOS 自带 OpenSSH，但开始时 `ssh localhost` 曾提示：

```text
ssh: connect to host localhost port 22: Connection refused
```

这是由于 **SSH 服务器未启用**，不是因为生成的密钥无效。

在 **系统设置 → 通用 → 共享 → 远程登录（Remote Login）** 中开启远程登录，建议仅授权当前用户 `tonylizt`。

检查密钥：

```bash
ls -la ~/.ssh
```

本次部署初次检查时没有 `id_ed25519`，因此执行了：

```bash
mkdir -p ~/.ssh
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519
```

**如果私钥已经存在，绝对不要覆盖！** 本机最初创建时为便于本机启动脚本，使用了无口令密钥。再将公钥写入授权列表：

```bash
touch ~/.ssh/authorized_keys
cat ~/.ssh/id_ed25519.pub >> ~/.ssh/authorized_keys
chmod 700 ~/.ssh
chmod 600 ~/.ssh/authorized_keys
```

上面的 `cat >>` 重复执行会追加重复条目，已配置好就不必再运行。

确认 SSH 服务端口和免密登录：

```bash
nc -vz localhost 22
ssh localhost
```

首次连接本机时会提示确认 SSH 主机指纹，**确认目标确实是本机**后输入 `yes`，进入后运行 `exit`。最后执行：

```bash
ssh -o BatchMode=yes localhost 'echo SSH_OK'
```

应显示：

```text
SSH_OK
```

本步骤用于支持 `start-dfs.sh` 通过 SSH 启动本机各守护进程。

### Step 6：配置 `core-site.xml`

```bash
cat > "$HADOOP_CONF_DIR/core-site.xml" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<configuration>
    <property>
        <name>fs.defaultFS</name>
        <value>hdfs://localhost:9000</value>
    </property>
    <property>
        <name>hadoop.tmp.dir</name>
        <value>${HOME}/var/hadoop/tmp</value>
    </property>
</configuration>
EOF
```

- `fs.defaultFS`：HDFS NameNode 的访问地址，使用 `localhost:9000`。
- `hadoop.tmp.dir`：Hadoop 的基础临时目录，在本机用户目录下独立存储。

`cat >` 会**覆盖原配置文件**。此处仅用于首次复现安装；已经安装完成时切勿随意重跑。

### Step 7：配置 `hdfs-site.xml`

```bash
cat > "$HADOOP_CONF_DIR/hdfs-site.xml" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<configuration>
    <property>
        <name>dfs.replication</name>
        <value>1</value>
    </property>
    <property>
        <name>dfs.namenode.name.dir</name>
        <value>file://${HOME}/var/hadoop/hdfs/name</value>
    </property>
    <property>
        <name>dfs.datanode.data.dir</name>
        <value>file://${HOME}/var/hadoop/hdfs/data</value>
    </property>
    <property>
        <name>dfs.namenode.secondary.http-address</name>
        <value>localhost:9868</value>
    </property>
</configuration>
EOF
```

说明：

| 参数 | 本机值 | 作用 |
|---|---|---|
| `dfs.replication` | `1` | 单 DataNode 的 HDFS 副本数 |
| `dfs.namenode.name.dir` | `file:///Users/tonylizt/var/hadoop/hdfs/name` | 元数据持久化目录 |
| `dfs.datanode.data.dir` | `file:///Users/tonylizt/var/hadoop/hdfs/data` | 数据块存放目录 |
| `dfs.namenode.secondary.http-address` | `localhost:9868` | SecondaryNameNode HTTP 地址 |

配置单节点工作节点：

```bash
echo 'localhost' > "$HADOOP_CONF_DIR/workers"
```

### Step 8：首次格式化 NameNode（**只做一次**）

```bash
hdfs namenode -format
```

本机实际日志：

```text
STARTUP_MSG: java = 11.0.32.1
Storage directory /Users/tonylizt/var/hadoop/hdfs/name has been successfully formatted.
SHUTDOWN_MSG: Shutting down NameNode ...
```

`-format` 命令完成元数据初始化后退出，所以最后的 `SHUTDOWN_MSG` **不是故障**。本次初始化已成功，**以后启动/关闭 Hadoop 都不要再次执行 `namenode -format`**；它可能造成旧元数据与 DataNode 数据不一致，进而丢失已有 HDFS 内容。

### Step 9：启动 HDFS 并验收

```bash
start-dfs.sh
jps
hdfs dfsadmin -report
```

期望三个服务都在：

```text
NameNode
DataNode
SecondaryNameNode
```

浏览器打开：<http://localhost:9870>。本机截图确认 **Live Nodes = 1、Dead Nodes = 0**，符合单机伪分布式要求。

如 SSH 批量脚本无法工作，可以先排查 `ssh localhost`；也可针对单个服务使用 `hdfs --daemon start namenode` 等命令进行诊断，但不要在服务已运行时重复启动。

### Step 10：在 HDFS 创建目录并上传测试文件

```bash
hdfs dfs -mkdir -p /user/tonylizt/input
hdfs dfs -put "$HADOOP_HOME"/etc/hadoop/*.xml /user/tonylizt/input/
hdfs dfs -ls /user/tonylizt/input
```

上传的是**本地 Hadoop XML 文件**；目标是 **HDFS 逻辑目录**。通过 `hdfs dfs -ls` 能看到文件，即表示文件已写入 HDFS。

### Step 11：运行课件中的 MapReduce Grep

```bash
hadoop jar \
  "$HADOOP_HOME/share/hadoop/mapreduce/hadoop-mapreduce-examples-3.3.5.jar" \
  grep \
  /user/tonylizt/input \
  /user/tonylizt/output \
  'dfs[a-z.]+'
```

本机日志证明 Grep 作业成功：

```text
map 100% reduce 100%
Job job_local2068451033_0001 completed successfully
Job job_local698109242_0002 completed successfully
```

Grep 示例内部执行多阶段处理，因此可看到两个本地 MapReduce 作业。`job_local...` 和 `LocalJobRunner` 也证明本次执行**没有通过 YARN**。

查看输出：

```bash
hdfs dfs -cat /user/tonylizt/output/part-r-00000
```

实际得到的结果是：

```text
1    dfsadmin
1    dfs.replication
1    dfs.namenode.secondary.http
1    dfs.namenode.name.dir
1    dfs.datanode.data.dir
```

相比课件中的结果，多出的 `dfs.namenode.secondary.http` 来自本机增加的 SecondaryNameNode 配置，是正常现象。日志还显示 HDFS 读取、写入计数不为 0，说明本地计算任务确实使用 HDFS 存放输入输出。

> Hadoop 默认**不覆盖已存在的 MapReduce 输出目录**。第二次跑相同实验时应更换输出路径（例如 `/user/tonylizt/output2`）；确认旧结果不再需要时才删除旧目录。

---

## 5. 安装完成后的日常使用速查

### 5.1 每次开始实验

打开新的终端（一般会自动加载 `~/.zshrc`），检查命令是否在 PATH 中：

```bash
hadoop version
jps
```

如果 `jps` 已包含 NameNode、DataNode、SecondaryNameNode，则**不必重复启动**。否则执行：

```bash
start-dfs.sh
jps
hdfs dfsadmin -report
```

打开管理界面：<http://localhost:9870>。

### 5.2 常用 HDFS 文件命令

```bash
# 列出当前用户的 HDFS 目录
hdfs dfs -ls /user/tonylizt

# 递归查看所有实验文件
hdfs dfs -ls -R /user/tonylizt

# 在 HDFS 中建立目录
hdfs dfs -mkdir -p /user/tonylizt/demo

# 从 macOS 本地上传文件到 HDFS
hdfs dfs -put ~/Projects/Hadoop-Lab/input/example.txt /user/tonylizt/demo/

# 读取 HDFS 中的文本文件
hdfs dfs -cat /user/tonylizt/demo/example.txt

# 把 HDFS 文件下载到 macOS 本地
hdfs dfs -get /user/tonylizt/demo/example.txt ~/Projects/Hadoop-Lab/output/

# 查看 HDFS 文件/目录占用
hdfs dfs -du -h /user/tonylizt

# 删除一个实验文件（谨慎）
hdfs dfs -rm /user/tonylizt/demo/example.txt
```

上面 `example.txt` 是**用法示例**，运行上传命令前请先在本地创建此文件，例如：

```bash
printf 'hello hadoop\n' > ~/Projects/Hadoop-Lab/input/example.txt
```

`-rm -r` 会递归删除 HDFS 目录，使用前必须确认路径；HDFS 删除操作不能等同于普通本地目录移动到回收站。

### 5.3 再次运行 MapReduce 示例

用新的输出目录名，避免覆盖旧结果：

```bash
hadoop jar \
  "$HADOOP_HOME/share/hadoop/mapreduce/hadoop-mapreduce-examples-3.3.5.jar" \
  grep \
  /user/tonylizt/input \
  /user/tonylizt/output2 \
  'dfs[a-z.]+'

hdfs dfs -cat /user/tonylizt/output2/part-r-00000
```

### 5.4 每次结束实验

```bash
stop-dfs.sh
jps
```

停止后，三个 HDFS Java 进程应退出。停止进程**不会清空 HDFS 数据**，下一次只需 `start-dfs.sh`；无需再次格式化。

### 5.5 常用状态、诊断与日志

```bash
# HDFS 节点/容量/数据块情况
hdfs dfsadmin -report

# 进程是否还在
jps

# 输出 Hadoop 当前读取到的配置项
hdfs getconf -confKey fs.defaultFS
hdfs getconf -confKey dfs.replication
hdfs getconf -confKey dfs.namenode.name.dir

# 查看守护进程日志
ls -lt ~/var/hadoop/logs | head -20

# 浏览 Hadoop 临时目录（勿在服务运行时随意清理）
ls -la ~/var/hadoop/tmp
```

日志文件名通常包含 `namenode`、`datanode`、`secondarynamenode`。如果启动异常，优先查看对应服务的 `.log` 文件尾部，而不是立即重装或重新 format。

---

## 6. 已遇到的问题及处理记录

| 现象 | 原因与结论 | 处理方式 |
|---|---|---|
| `zsh: command not found: #` | zsh 未启用交互式注释，粘贴注释时被当作命令 | `setopt interactivecomments`；也可只复制实际命令 |
| `cd ~/opt`、`cd ~/var` 提示 `no such file or directory` | 这两个目录原本不存在 | 用 `mkdir -p` 新建 |
| 原有 Java 25 | Hadoop 3.3.5 建议采用 Java 11，而其他项目可能仍需 Java 25 | 保留 Java 25；在 `hadoop-env.sh` 指定 Java 11 |
| `ssh localhost` 显示 `Connection refused` | macOS 远程登录（sshd）尚未开启 | 系统设置开启“远程登录” |
| SSH 首次连接询问主机指纹 | 本机 SSH 服务器主机公钥尚未加入 `known_hosts` | 确认是 `localhost` 后接受，之后测试 BatchMode 免密 |
| `NativeCodeLoader: Unable to load native-hadoop library` | Hadoop 的部分原生库与 macOS ARM64 不匹配 | 此次实验可正常使用 Java 回退实现；不必为此重装 |
| `ProcfsBasedProcessTree currently is supported only on Linux` | 某项 Linux `/proc` 进程统计功能在 macOS 不可用 | 本次 MapReduce 仍成功完成，不是计算失败 |
| NameNode `-format` 最后输出 `SHUTDOWN_MSG` | 格式化程序完成后正常退出 | 不是报错，随后执行 `start-dfs.sh` |
| MapReduce 输出目录已存在 | Hadoop 不会直接覆盖已有输出目录 | 更换 `output2` 等新路径或先确认后清理旧输出 |
| Web UI 数据块数量与较早终端日志不一致 | 时间点/页面刷新/数据是否仍存在尚待确认 | 刷新 Web UI，使用 `hdfs dfs -ls -R` 和 `dfsadmin -report` 实时核对 |

### 安全提示

Web UI 上的 `Security is off` 表示此实验采用 Hadoop 的 SIMPLE 认证模式，不是 Kerberos 安全集群。**只适合可信的本地课程环境**；不要把 NameNode、HDFS RPC 或 SSH 服务暴露到不可信网络。macOS“远程登录”建议只授权当前用户。

---

## 7. 课程验收及建议保留的材料

本次《Hadoop安装和部署.pdf》的伪分布式内容，主要通过如下证据验收：

1. `hadoop version` 显示 `Hadoop 3.3.5`。
2. NameNode 成功格式化的日志（只保存截图，不再执行）。
3. `jps` 显示 NameNode、DataNode、SecondaryNameNode。
4. <http://localhost:9870> 显示 `Live Nodes = 1`、`Dead Nodes = 0`。
5. `hdfs dfs -ls /user/tonylizt/input` 展示上传的 XML 文件。
6. MapReduce Grep 日志显示 `map 100% reduce 100%`、`completed successfully`。
7. `hdfs dfs -cat /user/tonylizt/output/part-r-00000` 展示五行匹配结果。

其中第 3、4、6、7 项已在对话中提供了直接证据；第 5 项可以随时重新查询以留存截图。

**本课程当前不需要额外配置 YARN**：无需执行 `start-yarn.sh`，也无需要求 `jps` 出现 `ResourceManager` / `NodeManager`。将来如另有课程任务要求 YARN，再独立增加配置与验收即可。

---

## 8. 最重要的注意事项

- **不要重复格式化 NameNode**。以后仅需 `start-dfs.sh` / `stop-dfs.sh`。
- **不要为了 Hadoop 卸载 Java 25**。Java 11 通过 `hadoop-env.sh` 单独指定。
- **不要把 HDFS 路径当成本地文件路径**。使用 `hdfs dfs` 命令管理 HDFS 文件。
- **不要随意清理 `~/var/hadoop/hdfs/name` 和 `~/var/hadoop/hdfs/data`**。这些是持久化元数据和数据块。
- **不要一键重跑第 4 节所有命令**。那一节是从零复现手册，很多命令会覆盖配置。
- **先检查再启动**：`jps` 已有三个服务时，不重复执行启动操作。
- **课程实验优先验证 HDFS 和本地 MapReduce**。YARN 并非本次课件所要求的步骤。

## 9. 参考材料

- 教师课件：《Hadoop安装和部署.pdf》，第 2.3 节，特别是第 13—18 页的“Hadoop 伪分布式安装”。
- Apache Hadoop 3.3.5 官方单节点安装：<https://hadoop.apache.org/docs/r3.3.5/hadoop-project-dist/hadoop-common/SingleCluster.html>
- Apache Hadoop 3.3.5 官方归档：<https://archive.apache.org/dist/hadoop/common/hadoop-3.3.5/>
- Hadoop Java 支持说明：<https://cwiki.apache.org/confluence/spaces/HADOOP/pages/100827883/Hadoop+Java+Versions>

---

*本手册按照 2026-10-11 的真实部署终端记录、HDFS Web UI 截图和课件整理。命令中的本地绝对路径使用本机账号 `tonylizt`；在另一台 Mac 复现时，需要根据实际用户名及 Homebrew 安装位置修改。*
