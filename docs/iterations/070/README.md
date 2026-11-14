# 第070轮 · PaperTrail技术报告

2026年11月13日

[技术报告PDF](papertrail-technical-report.pdf) · [LaTeX源文件](main.tex)

面向课程评审与项目读者，整理当前的数据采集、HDFS与Spark处理、检索、主题聚类、热点、引用图和论文集版本管理。报告逐项给出输入、实现、实验参数、基线和限制，并为主要结果标出主项目或PaperTrail-Lab的实验入口。

覆盖提交 f2cddd9 及工作区第068、069轮实现。数据规模来自本地只读快照。各实验结果保留原有口径，区分正式运行、隔离验证和离线候选。此次为文档迭代。

## 编译

macOS从本目录运行以下命令，使用系统宋体。XeLaTeX或Tectonic都可编译，首次编译需要可用的CTeX宏包。临时字体复制与编译文件位于临时目录，源文件与交付PDF可以独立归档。

```bash
report_build=$(mktemp -d)
mkdir -p "$report_build/.build-fonts"
cp main.tex "$report_build/main.tex"
cp /System/Library/Fonts/Supplemental/Songti.ttc "$report_build/.build-fonts/Songti.ttc"
(cd "$report_build" && xelatex -halt-on-error main.tex && xelatex -halt-on-error main.tex)
open "$report_build/main.pdf"
```

如果使用Tectonic，将上面的两次XeLaTeX替换为一次 `tectonic -X compile main.tex`。确认后可删除该临时目录。
