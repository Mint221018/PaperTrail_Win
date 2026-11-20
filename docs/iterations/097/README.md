# 097 论文详情页 SciBERT 分类

论文详情页的「运行 SciBERT 分类」以入库的题名和摘要为输入，展示第096轮模型预测的11个主类之一。使用已生效的书目修订。预测只用于当前查看，原论文记录和已有主题保持原样。

## 安装和启动

在项目运行环境中安装可选依赖。

```bash
python -m pip install -r requirements-classifier.txt
```

本地模型目录默认为 `data/models/scibert-096/`，包含 `classifier.onnx`、`tokenizer.json` 和 `manifest.json`。可以通过 `PAPERTRAIL_CLASSIFIER_PATH` 指定目录。权重和论文数据留在本地。

使用第096轮的原始 SciBERT 初始化目录和已核对的微调权重导出模型。在具备 PyTorch、Transformers 和 ONNX 的 Python 3.11 或更高版本环境内，从仓库根目录执行以下命令。

```bash
PYTHONPATH=src python scripts/export_scibert.py <SciBERT初始化目录> <best_weights.pt路径> data/models/scibert-096
```

按原方式启动 PaperTrail，检索一篇有摘要的论文并打开详情页。没有摘要时，页面会提示无法分类。未配置本地模型时，详情页提示分类暂不可用。

## 验证范围

前端测试通过 148 项，HTTP 服务测试通过 6 项，覆盖了分类服务正常返回、模型不可用、论文不存在和缺少摘要的情况。第096轮模型在既有的 3,169 篇回归集上分对 2,756 篇，正确率为 86.97%。10 万篇独立样本已生成预测，正式验收计分仍需参考标签。