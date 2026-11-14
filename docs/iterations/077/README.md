# 第077轮 · OpenSearch随工作台启动

## 目标与操作

日常仅执行常规后端命令。

~~~bash
bash scripts/dev.sh serve --database data/app/papertrail.db --port 8769
~~~

默认地址为`http://127.0.0.1:19200`。后台工作线程先确认本机OpenSearch；未运行时启动Docker中的`papertrail-search`，已安装的Docker Desktop可在Mac上自动唤起。Docker未安装、镜像待下载或索引未就绪期间，网页可用SQLite。停止工作台会终止当前准备操作，Docker容器和索引卷可供下次启动复用。需要临时释放节点资源，可在停止工作台后执行`bash scripts/opensearch-local.sh stop`。

## 索引管理

- 启动时与后台定期核对数据库登记的索引。当前代索引存在且版本相符时复用，缺失或版本不符时从SQLite固定快照重建。索引存在性按OpenSearch的HTTP状态处理，连接错误不触发误重建。 [索引存在性接口](https://docs.opensearch.org/latest/api-reference/index-apis/exists/)
- 后台构建时照常搜索，成功后启用新索引。新增、更正和删除通过已有持久待办增量应用。增量写入要求写入别名存在，防止索引丢失后误创建一个只有新数据的不完整索引。 [批量写入接口](https://docs.opensearch.org/latest/api-reference/document-apis/bulk/)
- 在`.env`配置`PAPERTRAIL_OPENSEARCH_ENABLED=0`可以只用SQLite。不需要固定本机URL。显式设置非默认本机地址时，节点由管理员自行启动，后端负责索引。手动`opensearch-rebuild`仍可用于主动重建。

## 验证

用临时数据库和实际OpenSearch 3.9.0验证：未配置环境变量时，首个SQLite响应约0.32秒，后端随后启动容器并构建索引；停止容器后重启后端，确认复用原索引；删除测试索引后自动重建，新增和删除均增量生效。后端512项测试中506项通过、6项Spark集成测试跳过，前端143项通过。正式数据库和现有网页进程未操作，测试使用的容器、卷和数据库已清理。Docker镜像使用本机缓存。
