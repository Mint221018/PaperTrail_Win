# 第075轮 · OpenSearch试用、联想与中文同义术语

2026年11月15日

## 目标与验收

验证60万篇论文下的可选OpenSearch后端，提供可直接使用的输入联想、中文同义术语及命中分面。验收包含现有查询功能、实际HTTP性能、索引新增/更正/删除与离线回退。是否默认启用由深分页和人工相关性对照共同决定。

## 结果

PaperTrail可选用本机OpenSearch 3.9.0查询公共论文。SQLite仍管理书目、审核、权限和私人资料。新索引只存公共题名、清洗后摘要、作者、场所、年度、主题、CCF和有效被引值。用SQLite论文ID回读书目和热点标签，原来的全库分类导航、筛选、排序、DOI及页码跳转保留。HDFS和Spark数据处理链路沿用。

在选题首页和论文检索页输入题名，或在更多筛选里输入发表场所，停顿约220毫秒后提供最多6项联想。选择联想只填入输入框，提交按钮仍由用户触发。未启用OpenSearch时使用SQLite联想。匹配结果可按年份、主题和CCF查看数量并缩小搜索；每类展示最多10项，和原全库分类分开。OpenSearch高亮使用现有文本片段渲染。

中文术语同时匹配原词、受控同义写法及英文全称或缩写，兼容常见繁体写法。连续概念按现有全部/任一规则处理；引号短语、作者、DOI及直接输入英文缩写保留原约束。页面帮助区可查看实际增加的术语。

## 启用与回退

先打开Docker Desktop，然后从项目根目录运行：

~~~bash
bash scripts/opensearch-local.sh start
export PAPERTRAIL_OPENSEARCH_URL=http://127.0.0.1:19200
bash scripts/dev.sh opensearch-rebuild --database data/app/papertrail.db
bash scripts/dev.sh serve --database data/app/papertrail.db --port 8769
~~~

如果本机 .env 已设置该变量，以 .env 为准。需要跨次启动保留时可在本机 .env 配置。Docker容器及命名卷在关闭后保留，使用 stop 命令关闭节点，后续 start 重新启动。仅在本机回环使用此启动配置。SQLite为默认后端，索引故障、同步积压或无法返回完整响应时整次查询回退SQLite。精确DOI、纯标点及超过搜索窗口的直跳走SQLite。进入超深页后继续翻页会沿用SQLite。连续超深游标翻页暂未接入。

全量重建扫描固定SQLite读事务，分批写独立索引，刷新、核对数量后原子切换OpenSearch别名；SQLite保存具体代次指针，旧版本读取与新版本写入不会混用。书目或审核修订在同一事务登记待办，按ID进行幂等更新及删除，刷新后只确认相同修订号；同步期间新写入继续保留。故障期间可用SQLite操作，节点恢复后重试。

## 性能与质量

用第074轮604,047篇冻结输入克隆，运行实际HTTP接口和原协议，每个负载每类20次，两个并发配置共480次。M5 Pro 24GB，Docker限2核/4GiB，JVM堆1.5GiB。索引构建171.36秒，节点报告2.4 GB，测后观察内存2.758 GiB。指标含完整HTTP响应，测试未运行正式采集和后台Spark。

| 负载 | SQLite单请求P95 | 试用版单请求P95 | SQLite 5并发P95 | 试用版5并发P95 |
| --- | ---: | ---: | ---: | ---: |
| 高频词 model | 1,357ms | 88ms | 5,229ms | 259ms |
| model＋CCF B类 | 203ms | 78ms | 589ms | 256ms |
| 中文物联网入侵检测 | 110ms | 88ms | 342ms | 250ms |
| 短语＋关键词 | 82ms | 77ms | 244ms | 259ms |
| model，偏移12,000（SQLite路径） | 843ms | 1,647ms | 5,317ms | 7,705ms |

480次全部成功，12类命中数均匹配；浏览、被引排序、DOI和深页等结果序列匹配。BM25相关性排序存在差异，尚未完成nDCG与P@10盲评。深页在混合负载下变慢，少量极快查询也出现大于15%的退化，当前保留试用开关。证据保存为[evidence/opensearch-http.json](evidence/opensearch-http.json)。

浏览器验证了点击年份分面后命中数从3,570变为3,078，题名和场所联想能读取候选，提交繁体关键词能展示同义词依据。真实OpenSearch小库验证新增、改场所、删除和节点不可用的SQLite回退。测试使用冻结库克隆和临时容器。生产数据库、运行配置和服务未切换。后端506项测试中500项通过，6项Spark集成测试跳过；前端141项通过。

## 仍需验证

保留试用开关。下一次对照用相同输入测OpenSearch深分页，并对近义查询、短语和领域缩写做盲评，再决定是否切换默认后端。

- [OpenSearch输入联想](https://docs.opensearch.org/latest/search-plugins/searching-data/autocomplete/)
- [索引别名](https://docs.opensearch.org/latest/im-plugin/index-alias/)
- [第074轮基线与复跑脚本](../074/README.md)
