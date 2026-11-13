# 第065轮 · SPECTER主题聚类接入原系统

2026-11-11。管理员在「管理工作台 → 主题分析」生成任务时，语义编码配置可用就默认选中「SPECTER语义聚类」。仍可在同一选单选择基础词项或词项与短语。直接调用API的历史默认值保持基础词项。既有分析任务按冻结的算法版本执行。

## 选择依据

统一使用12,000篇训练、12,000篇测试和24个主题。SPECTER归组11,885篇，基础词项11,812篇，短语版11,806篇。24个新锚点中有21个对三种方法均可判定，SPECTER同方向命中10条，其余两种各9条。三个方法都没有直接同任务命中。这是单种子的模型辅助评阅。新算法按原管理员流程预览、核对和发布。

源主题约束及后续细分的历史实验使用191至537组。本轮采用原系统可直接展示的平面模式，保持2至30的任务分组范围。详细对照和历史边界见 [Lab第013轮](../../../../PaperTrail-Lab/docs/iterations/013/README.md)。

## 实现与配置

1. 原工作器从数据库冻结身份和论文文本，写入HDFS。
2. SPECTER分支保留工单计数，排除由题名与摘要共同确认的工单。编码进程从固定版本缓存读取模型，离线处理题名和有效摘要，以最多1,000篇写一个特征分片。
3. 分片写入本次HDFS尝试目录，Spark执行余弦KMeans和年度汇总。每组由区分度较好的词项生成名称及关键词，代表论文仍按中心距离排序。
4. 原结果导入事务核对冻结身份、成员数和年度数据。管理员在原预览页核对并发布后，普通用户从既有系统论文集入口读取。

本机已在不入Git的 `.env` 中配置现有Lab编码环境与缓存。重启服务后载入新代码和配置。单独迁移主项目时，可在项目环境安装依赖：

```bash
.venv/bin/python -m pip install -e '.[semantic]'
```

语义编码要求缓存 `sentence-transformers/allenai-specter` 的修订 `2c68eeca61259b2dd70c3f2628219f925df7031a`。如需预置模型，在有网络的准备环境中执行：

```bash
.venv/bin/python - <<'PY'
from sentence_transformers import SentenceTransformer
SentenceTransformer(
    "sentence-transformers/allenai-specter",
    revision="2c68eeca61259b2dd70c3f2628219f925df7031a",
    cache_folder="data/models/hub",
    device="cpu",
    trust_remote_code=False,
    model_kwargs={"use_safetensors": True},
)
PY
```

缓存路径可用 `PAPERTRAIL_TOPIC_MODEL_CACHE` 指定。配置路径相对项目根目录解析。可用 `PAPERTRAIL_TOPIC_ENCODER_PYTHON` 指向单独准备的Python环境，默认设备为CPU，Apple设备可配置MPS。后台语义任务只读取本地缓存。

## 验收

- 真实300条书目完成独立HDFS和Spark3.5.8流程。含中文和空格的临时项目目录下，任务经正常创建、冻结、上传、语义编码、归组、年度统计、SQLite导入进入待发布。2条工单排除，298篇归入6组。
- 隔离库内通过管理员发布，普通用户能读取已发布成员。测试退出后临时HDFS及数据库均已回收。
- 27项Python主题、资源和月度回归及12项前端回归通过。新增前端检查确认表单实际提交语义算法。
- 首次MPS验收发现PyTorch低水位默认值超过实验配置的高水位。显式设为0.08和0.12后，完整链路通过。
- 本轮实际运行本机单节点HDFS和Spark。语义编码随论文数量增加，12,000篇对照复用了缓存。在线链路验收规模为300篇。

固定数据选型摘要及集成验收见 [evidence](evidence/)。可用以下命令复跑隔离集成验收，脚本仅格式化本次创建的临时空NameNode：

```bash
source scripts/env.sh
.venv/bin/python docs/iterations/065/smoke.py \
  ../PaperTrail-Lab/data/round-010/records.jsonl \
  docs/iterations/065/evidence/integration.json
```
