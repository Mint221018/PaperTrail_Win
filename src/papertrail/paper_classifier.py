"""使用本地SciBERT模型为已入库论文预测一个主类。"""

import json
import logging
import os
from pathlib import Path
from threading import BoundedSemaphore

from .runtime import project_root
from .topic_classification import OTHER_DISCIPLINES_LABEL

MODEL_VERSION = "scibert-096"
CHECKPOINT_SHA256 = "21440dc08b785ce43adc5a475c6a08420c0eba85694566998c51f629a482d08d"
CLASSES = {
    "01": "通用机器学习",
    "02": "自然语言处理与语音",
    "03": "计算机视觉与多媒体",
    "04": "软件工程",
    "05": "网络与计算系统",
    "06": "安全与隐私",
    "07": "数据与信息系统",
    "08": "硬件与底层实现",
    "09": "行业计算应用",
    "98": "其他计算机方向",
    "99": OTHER_DISCIPLINES_LABEL,
}
MAX_TOKENS = 512


class ClassifierUnavailable(RuntimeError):
    """模型、运行环境或推理资源暂不可用。"""


class PaperClassifier:
    """按需加载本地模型，限制并发推理以保护检索服务。"""

    def __init__(self):
        self._slot = BoundedSemaphore(1)
        self._runtime = None

    def _load(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        path = Path(os.environ.get("PAPERTRAIL_CLASSIFIER_PATH") or "data/models/scibert-096").expanduser()
        if not path.is_absolute():
            path = project_root() / path
        info = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        if (info.get("model_version"), info.get("checkpoint_sha256"), info.get("classes"), info.get("max_tokens")) != (
            MODEL_VERSION, CHECKPOINT_SHA256, list(CLASSES), MAX_TOKENS
        ):
            raise ValueError("分类模型清单与当前版本不符")
        tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=MAX_TOKENS)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        session = ort.InferenceSession(str(path / "classifier.onnx"), options, providers=["CPUExecutionProvider"])
        return tokenizer, session

    def predict(self, title, abstract):
        """处理已入库的题名与摘要，返回模型版本和预测类别。"""
        if not title or not abstract or not title.strip() or not abstract.strip():
            raise ValueError("题名或摘要缺失，暂无法分类")
        if not self._slot.acquire(blocking=False):
            raise ClassifierUnavailable("分类模型正在处理其他论文，请稍后重试")
        try:
            import numpy as np

            if self._runtime is None:
                self._runtime = self._load()
            tokenizer, session = self._runtime
            tokens = tokenizer.encode(title, abstract)
            scores, = session.run(["logits"], {
                "input_ids": np.array([tokens.ids], dtype=np.int64),
                "attention_mask": np.array([tokens.attention_mask], dtype=np.int64),
                "token_type_ids": np.array([tokens.type_ids], dtype=np.int64),
            })
            if scores.shape != (1, len(CLASSES)) or not np.isfinite(scores).all():
                raise RuntimeError("分类模型输出不符合预期")
            code = tuple(CLASSES)[int(scores[0].argmax())]
            return {"code": code, "label": CLASSES[code], "model_version": MODEL_VERSION}
        except (ImportError, FileNotFoundError) as error:
            raise ClassifierUnavailable("本地尚未安装 SciBERT 分类依赖或模型") from error
        except Exception as error:
            logging.getLogger(__name__).exception("SciBERT 分类失败")
            raise ClassifierUnavailable("分类模型暂不可用，请检查本地模型配置") from error
        finally:
            self._slot.release()
