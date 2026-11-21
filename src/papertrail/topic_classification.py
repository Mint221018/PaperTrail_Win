"""Run the fixed main-class model as a system-collection algorithm."""

from importlib.util import find_spec
import io
import os
from pathlib import Path
import sys

from .runtime import project_root
from .topic_semantic import encoded_shards

CLASSIFICATION_ALGORITHM = "scibert-107-main-classes-v1"
OTHER_DISCIPLINES_LABEL = "其他学科"
CLASS_LABELS = (
    "01 通用机器学习", "02 自然语言处理与语音", "03 计算机视觉与多媒体",
    "04 软件工程", "05 网络与计算系统", "06 安全与隐私",
    "07 数据与信息系统", "08 硬件与底层实现", "09 行业计算应用",
    "98 其他计算机方向", f"99 {OTHER_DISCIPLINES_LABEL}",
)


def classification_display_label(label):
    """Give archived default class 99 groups their current public label."""
    return CLASS_LABELS[-1] if label == "99 超出本轮范围" else label


def classifier_runtime():
    """Resolve the optional interpreter and local model or raise a setup error."""
    override = os.environ.get("PAPERTRAIL_TOPIC_ENCODER_PYTHON")
    executable = Path(override or sys.executable).expanduser()
    if not executable.is_absolute():
        executable = project_root() / executable
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("分类Python不可执行，请检查PAPERTRAIL_TOPIC_ENCODER_PYTHON")
    if not override and (
        sys.version_info < (3, 11)
        or any(find_spec(name) is None for name in ("torch", "transformers", "sklearn", "joblib"))
    ):
        raise ValueError("请使用Python 3.11或3.12并安装.[topic-classifier]依赖")
    model = Path(os.environ.get(
        "PAPERTRAIL_TOPIC_CLASSIFIER_MODEL", "data/models/papertrail-classification-107"
    )).expanduser()
    if not model.is_absolute():
        model = project_root() / model
    if not all((model / name).is_file() for name in (
        "scibert-tuned.pt", "auxiliary.joblib", "config.json", "vocab.txt",
    )):
        raise ValueError("分类模型文件不完整，请检查PAPERTRAIL_TOPIC_CLASSIFIER_MODEL")
    device = os.environ.get("PAPERTRAIL_TOPIC_CLASSIFIER_DEVICE", "cpu")
    if device not in ("cpu", "cuda", "mps"):
        raise ValueError("PAPERTRAIL_TOPIC_CLASSIFIER_DEVICE需为cpu、cuda或mps")
    return executable, model, device


def classifier_available():
    """Report whether the optional classifier is configured for the admin UI."""
    try:
        classifier_runtime()
        return True
    except ValueError:
        return False


def unpack_assignments(item):
    """Decode scores and assignments in each checked Parquet input shard."""
    import numpy as np
    from pyspark.ml.linalg import Vectors

    _, payload = item
    with np.load(io.BytesIO(payload), allow_pickle=False) as part:
        for paper_id, scores, index, distance in zip(
            part["paper_ids"], part["vectors"], part["topics"], part["distances"], strict=True
        ):
            yield str(paper_id), Vectors.dense(scores), int(index), float(distance)


def classifier_features(spark, rows, destination, partitions):
    """Use the offline encoder and return a Spark frame with fixed class assignments."""
    from pyspark.ml.linalg import VectorUDT
    from pyspark.sql import types as T

    shards = encoded_shards(
        spark, rows, destination, partitions, classifier_runtime(),
        "topic_classifier_encoder.py", "论文分类",
    )
    schema = T.StructType([
        T.StructField("paper_id", T.StringType(), False),
        T.StructField("features", VectorUDT(), False),
        T.StructField("topic_no", T.IntegerType(), False),
        T.StructField("distance", T.DoubleType(), False),
    ])
    return spark.createDataFrame(shards.flatMap(unpack_assignments), schema)