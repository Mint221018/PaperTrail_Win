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
