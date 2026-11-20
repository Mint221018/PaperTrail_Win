"""SPECTER features for the production HDFS/Spark topic worker."""

from importlib.util import find_spec
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .io import spark_path
from .runtime import project_root
from .topic_materials import is_project_work_order

SEMANTIC_ALGORITHM = "specter-kmeans-cosine-v1"
MODEL_ID = "sentence-transformers/allenai-specter"
MODEL_REVISION = "2c68eeca61259b2dd70c3f2628219f925df7031a"


def semantic_runtime():
    """Return the configured executable and cached model, or a setup error."""
    override = os.environ.get("PAPERTRAIL_TOPIC_ENCODER_PYTHON")
    executable = Path(override or sys.executable).expanduser()
    if not executable.is_absolute():
        executable = project_root() / executable
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError("语义编码Python不可执行，请检查PAPERTRAIL_TOPIC_ENCODER_PYTHON")
    if not override and (find_spec("sentence_transformers") is None or find_spec("torch") is None):
        raise ValueError("请安装语义分析依赖：.venv/bin/python -m pip install -e '.[semantic]'")
    cache = Path(os.environ.get("PAPERTRAIL_TOPIC_MODEL_CACHE", "data/models/hub")).expanduser()
    if not cache.is_absolute():
        cache = project_root() / cache
    snapshot = cache / "models--sentence-transformers--allenai-specter" / "snapshots" / MODEL_REVISION
    if not all((snapshot / name).is_file() for name in (
        "config.json", "modules.json", "model.safetensors", "tokenizer.json", "1_Pooling/config.json",
    )):
        raise ValueError("未找到指定版本SPECTER缓存，请检查PAPERTRAIL_TOPIC_MODEL_CACHE")
    device = os.environ.get("PAPERTRAIL_TOPIC_DEVICE", "cpu")
    if device not in ("cpu", "mps"):
        raise ValueError("PAPERTRAIL_TOPIC_DEVICE需为cpu或mps")
    return executable, snapshot, device


def semantic_available():
    try:
        semantic_runtime()
        return True
    except ValueError:
        return False


def semantic_rows(raw):
    """Retain raw counts separately and mark corroborated work orders for exclusion."""
    from pyspark.sql import functions as F, types as T

    is_order = F.udf(is_project_work_order, T.BooleanType())
    rows = raw.withColumn("work_order", is_order("title", "abstract"))
    excluded = rows.where("work_order").count()
    valid = rows.where(~F.col("work_order") & (
        F.length(F.trim(F.concat_ws(" ", "title", "abstract"))) > 0
    )).drop("work_order")
    return valid, excluded


def _unpack_vectors(item):
    """Spark executors read only NumPy shards, without an encoder or network access."""
    import numpy as np
    from pyspark.ml.linalg import Vectors

    _, payload = item
    with np.load(io.BytesIO(payload), allow_pickle=False) as shard:
        for identity, vector in zip(shard["paper_ids"], shard["vectors"], strict=True):
            yield str(identity), Vectors.dense(vector)


def encoded_shards(spark, rows, destination, partitions, runtime, encoder, name):
    """Stream frozen rows to an offline encoder, archiving its shards via Hadoop."""
    executable, snapshot, device = runtime
    with TemporaryDirectory(prefix="papertrail-encoder-") as tmp:
        folder = Path(tmp)
        source, shards = folder / "input.jsonl", folder / "encoded"
        with source.open("w", encoding="utf-8") as stream:
            for row in rows.select("paper_id", "title", "abstract").toLocalIterator():
                stream.write(json.dumps(dict(
                    paper_id=row.paper_id, title=row.title or "", abstract=row.abstract or "",
                ), ensure_ascii=False) + "\n")
        command = [str(executable), str(Path(__file__).with_name(encoder)),
                   str(source), str(shards), str(snapshot), device]
        result = subprocess.run(command, env={
            **os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
            "TOKENIZERS_PARALLELISM": "false", "OMP_NUM_THREADS": "2",
            "PYTORCH_MPS_HIGH_WATERMARK_RATIO": ".12",
            "PYTORCH_MPS_LOW_WATERMARK_RATIO": ".08",
        })
        if result.returncode:
            raise ValueError(f"{name}编码失败，请检查模型、语义依赖和任务日志")
        # The attempt path is unique. Hadoop copies the local shards without
        # requiring the Python driver and Spark executors to share a local disk.
        jpath = spark._jvm.org.apache.hadoop.fs.Path
        target = jpath(spark_path(destination))
        fs = target.getFileSystem(spark._jsc.hadoopConfiguration())
        if fs.exists(target):
            raise ValueError("语义向量输出目录已存在，请重试生成新尝试")
        fs.mkdirs(target.getParent())
        fs.copyFromLocalFile(False, False, jpath(shards.as_uri()), target)
    return spark.sparkContext.binaryFiles(
        spark_path(destination) + "/part-*.npz", minPartitions=partitions,
    )


def semantic_features(spark, rows, destination, partitions):
    """Load SPECTER vector shards as a Spark data frame."""
    from pyspark.ml.linalg import VectorUDT
    from pyspark.sql import types as T

    shards = encoded_shards(spark, rows, destination, partitions, semantic_runtime(),
                            "topic_encoder.py", "SPECTER")
    schema = T.StructType([
        T.StructField("paper_id", T.StringType(), False),
        T.StructField("features", VectorUDT(), False),
    ])
    return spark.createDataFrame(shards.flatMap(_unpack_vectors), schema)


def semantic_keywords(raw, predicted, representatives):
    """Summarize each semantic group with bounded, readable text labels."""
    from pyspark.sql import Window, functions as F
    from .topic_features import lexical_words

    words, _ = lexical_words(raw)
    terms = (words.select("paper_id", F.explode(F.array_distinct("words")).alias("term"))
             .where(F.length("term") <= 60)
             .join(predicted.select("paper_id", "topic_no"), "paper_id")
             .groupBy("topic_no", "term").count())
    breadth = terms.groupBy("term").agg(F.count("*").alias("groups"))
    ranked = terms.join(breadth, "term").withColumn(
        "rank", F.row_number().over(Window.partitionBy("topic_no").orderBy(
            (F.col("count") / F.col("groups")).desc(), "term",
        )),
    )
    keywords = {topic: [] for topic in representatives}
    for row in ranked.where("rank<=8").orderBy("topic_no", "rank").collect():
        keywords[row.topic_no].append(row.term)
    missing = [topic for topic, words in keywords.items() if not words]
    if missing:
        ids = [representatives[topic][0] for topic in missing]
        titles = {row.paper_id: row.title for row in raw.where(F.col("paper_id").isin(ids))
                  .select("paper_id", "title").collect()}
        for topic in missing:
            title = titles.get(representatives[topic][0]) or ""
            keywords[topic] = [title.strip()[:60] or f"主题 {topic + 1}"]
    return keywords
