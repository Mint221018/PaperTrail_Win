# 概要设计入口

当前为V1.14，按导言、系统部署设计、架构设计、模块设计、数据设计、界面设计组织。正式正文只有一份：[宋体PDF](papertrail-overview.pdf)，对应[TeX源文件](main.tex)。[可编辑draw.io源文件](papertrail-overview.drawio)含十三页图，images/为正文使用的导出图。

## 构建

在项目根目录运行：

```bash
bash docs/design/overview/build.sh
```

需要Tectonic或XeLaTeX及宋体。优先使用PATH中的Tectonic；不在PATH时设置PAPERTRAIL_TECTONIC为本机编译器路径。首次Tectonic编译可能联网下载TeX宏包，下载失败时保留源文件与上次正式PDF。

macOS脚本从系统宋体准备忽略目录.build-fonts/中的构建副本；字体不随仓库分发。其他环境可使用已安装的SimSun或Songti SC；没有宋体时编译失败，不静默换成其他字体。业务运行不依赖TeX或draw.io。

build/为可清理编译中间文件；成功后更新papertrail-overview.pdf。TeX只引用文档内的相对图片路径，可随目录迁移。Codex内置TeX编辑器可打开此目录，主文件为main.tex。

## 维护

正文、图源和PDF同步更新。现有与计划能力必须区分；新增算法写明数据范围和验证依据。每轮在docs/iterations/中记录变更和核验，不再复制一份设计正文。

图和正文采用黑白色调；当前不使用强调色。版本、计划状态和关系使用文字与UML符号表达。参考Word仅用于内容结构，不作为排版或业务模板。

第047轮增加引用图申请收录的对象协作、审核权限、标准发布与回收边界。单篇真实HDFS/Spark及隔离网页验证见本轮记录。


第058轮增加独立命名展示版本，设计增量与实际实现见[命名模块和数据规则](../../iterations/058/README.md)。NamingService、NamingRepository、NamingWorker、DeepSeekClient分别承担用例、存储、调度和外部接口；成员分析仍由原HDFS/Spark模块负责。当前正式TeX/PDF未重排，本增量已记入当前需求决策与实施记录，后续统一同步。

语义主题生成复用冻结输入、HDFS归档、Spark成员与年度汇总、SQLite投影和发布指针。SPECTER在本地子进程离线编码，Spark分区读取身份与向量分片。配置和真实验收见[第065轮](../../iterations/065/README.md)。

主题模型的自动分组在已生成的向量中固定抽取最多1,200篇，使用Spark比较余弦轮廓系数，完整输入只训练选定的组数。冻结参数和报告同时记录选择模式及依据，发布仍由管理员确认。详见[第066轮](../../iterations/066/README.md)。

第067轮将新自动分析切换为带上下限的1%抽样，并按任务冻结规则版本。DeepSeek命名按组内规模分层取样，独立限制题名与摘要的数量和请求用量。详见[第067轮](../../iterations/067/README.md)。
