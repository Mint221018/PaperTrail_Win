# 第056轮：全量主题分析特征写出内存溢出

## 目标、原因与结果（2026-11-09）

用户任务19935e62b59642609df4aa63758dfdb2为2026年全范围478378篇、6组。原spark.log明确记录java.lang.OutOfMemoryError: Java heap space；Python栈定位到topic_model.py的features.write.parquet。程序已完成训练及前面的成员输出，失败在特征归档阶段；随后ConnectionRefusedError来自JVM退出后的清理，并非最初的HDFS连接失败。

默认启动配置为local[2]、driver 2GB。原实现同时缓存features和包含features的predicted，写Parquet时另需缓冲；AQE还可能把小分区合并。小样本验收无法保证此缓存及输出策略适合47.8万篇。日志直接证明堆溢出，具体占用比例和AQE是否实际触发本次溢出未经heap dump分析，不作断言。

已修复资源路径并通过小规模真实验证。原任务仍为failed，没有替用户运行全量；只把错误原因改为可理解的内存不足，固定输入、原日志及旧公开版均保留。

## 改动

- 稀疏特征使用DISK_ONLY持久化；成员排名缓存只留身份、分组、距离和顺序，不再复制整份特征。轮廓系数计算时按身份重新关联特征，分组规则、输入与种子保持原定义。
- 主题作业关闭AQE分区合并；按每约5000篇规划输出分区，至少4、最多128。本任务规划96个。这不是单分区行数硬上限；Hash分布可能不均。
- 特征写出重分区，Parquet行组16MiB、页1MiB，降低单写任务缓冲峰值。临时缓存需要本地磁盘空间，属于用磁盘I/O换内存峰值的取舍。
- 仅分析子进程：5万篇及以上、原默认1/2GB堆时改为4GB，既有更大堆保留。支持PAPERTRAIL_ANALYSIS_DRIVER_MEMORY显式覆盖；网页进程、抓取和其他Spark任务不一并提额。local[2]等既有参数保留。没有根据机器总内存无限放大堆。
- 成功报告记录实际driver memory、分区数、缓存与行组配置。JVM失效后的清理不再覆盖原始异常。
- 已知内存故障从日志尾部有界识别，网页只显示固定安全文案，不回显原始日志URL或凭据；失败不触发自动大任务重试。

## 验证

主题与资源回归18项通过（原主题15＋资源3），覆盖大输入4GB、小输入2GB、显式覆盖与父环境不被修改、分区边界、OOM安全提示。

从同一失败任务的冻结输入中仅取300条，真实HDFS→Spark运行，2GB驱动，4个分区：297篇有效归组、6组，约16.46秒（不含上传）。features、members、CountVectorizer、IDF、KMeans、年度统计均实际写入HDFS；成功报告见evidence/spark-check.json。输入规模小，不将它声称为478378篇已验证通过。没有使用模拟结果冒充Spark验收。

隔离本地目录与本轮唯一HDFS验证目录在finally删除，原任务的部分产物和原日志不删除。故障诊断见evidence/diagnosis.json，测试记录见evidence/tests.log。

## 用户下一步

8768服务已加载修复。刷新管理工作台→系统论文集，找到“2026本库研究主题”，点击“重试固定输入”。复用原固定478378篇和已校验HDFS输入，新attempt输出目录不会覆盖旧产物；模型训练仍需重新执行，尚未实现从已训练模型阶段断点恢复。

无需重新抓论文或新建任务；无需改成抽样。全量验证由用户启动。若仍溢出，保留新的spark.log再定位具体阶段，不能仅靠继续增大内存宣布解决。

可选显式内存命令（默认大任务已为4g，通常无需改）：

```bash
PAPERTRAIL_ANALYSIS_DRIVER_MEMORY=4g bash scripts/dev.sh serve --database data/app/papertrail.db --port 8768
```

启动前应先停止原服务，不能在同端口并行启动第二实例。本轮未提交Git或推送。
