"""Offline encoder used by the fixed-category system collection worker."""

import argparse
from contextlib import nullcontext
from hashlib import file_digest
from itertools import islice
import json
from pathlib import Path

import joblib
import numpy as np
from scipy.sparse import csr_matrix, hstack

# Validate the version before loading the local serialized classifier.
WEIGHTS = {
    "scibert-tuned.pt": "a3e75ce5aeba8cefbd73ad1398fb575315c750e4baf7125b7e9642c0e5258616",
    "auxiliary.joblib": "3ef1f121db8b9e10670aa0159bb8618b121be824619055dffbab4fb977a69912",
    "config.json": "488e7dbd68e27a38337ecb16358810da6df4226ac3b8880a0fde44bfdc37ccf0",
    "vocab.txt": "f0a650346e51ede8996710f79ba65d83fdb8da05b159f17037b74ba4e3a36c6f",
}
CLASS_COUNT = 11


def centered(values):
    return values - values.mean(axis=1, keepdims=True)


def classify_logits(auxiliary, rows, logits):
    """Combine scores and return each row's fixed class index and blended scores."""
    if logits.shape != (len(rows), CLASS_COUNT) or not np.isfinite(logits).all():
        raise ValueError("主题分类得分无效")
    words = [f'{row["title"]} {row["title"]} {row["abstract"]}' for row in rows]
    titles = [row["title"] for row in rows]
    matrix = hstack([auxiliary["words"].transform(words), 0.4 * auxiliary["chars"].transform(titles)],
                    format="csr")
    lexical = centered(auxiliary["linear"].decision_function(matrix))
    alpha = auxiliary["alpha"]
    fused = ((1 - alpha) * centered(logits) / auxiliary["base_scale"]
             + alpha * lexical / auxiliary["branch_scale"])
    ranks = np.argsort(-fused, axis=1, kind="stable")[:, :2]
    choices = ranks[:, 0].copy()
    for (a, b), expert in auxiliary["experts"].items():
        pair = ((ranks[:, 0] == a) & (ranks[:, 1] == b)) | ((ranks[:, 0] == b) & (ranks[:, 1] == a))
        mask = pair & (np.abs(fused[:, a] - fused[:, b]) <= auxiliary["gate"])
        subset = np.flatnonzero(mask)
        if not len(subset):
            continue
        gap = ((logits[mask, a] - logits[mask, b]) / 2).reshape(-1, 1)
        features = hstack([csr_matrix(gap), matrix[mask]], format="csr")
        probabilities = expert.predict_proba(features)
        confident = probabilities.max(axis=1) >= auxiliary["confidence"]
        choices[subset[confident]] = expert.classes_[probabilities.argmax(axis=1)[confident]]
    return choices, fused


def logits_for(model, tokenizer, rows, device, batch_size):
    import torch

    packed = tokenizer([row["title"] for row in rows], [row["abstract"] for row in rows],
                       truncation=True, max_length=512, return_attention_mask=True)
    tokens = [{name: column[index] for name, column in packed.items()} for index in range(len(rows))]
    order = np.argsort([len(row["input_ids"]) for row in tokens])
    scores = np.empty((len(rows), CLASS_COUNT), dtype=np.float32)
    with torch.inference_mode():
        for start in range(0, len(order), batch_size):
            subset = order[start:start + batch_size]
            batch = tokenizer.pad([tokens[int(i)] for i in subset], pad_to_multiple_of=8,
                                  return_tensors="pt").to(device)
            dtype = (torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16) if device == "cuda" else None
            with torch.autocast("cuda", dtype=dtype) if dtype is not None else nullcontext():
                scores[subset] = model(**batch).logits.float().cpu().numpy()
    return scores


def encode(source, destination, model_folder, device):
    """Write bounded prediction shards from frozen JSON Lines input."""
    import torch
    from transformers import AutoConfig, AutoModelForSequenceClassification, AutoTokenizer

    for filename, expected in WEIGHTS.items():
        with (model_folder / filename).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"分类版本校验失败：{filename}")
    torch.set_num_threads(6 if device == "cpu" else 2)
    tokenizer = AutoTokenizer.from_pretrained(model_folder, local_files_only=True, trust_remote_code=False)
    config = AutoConfig.from_pretrained(model_folder, num_labels=CLASS_COUNT, local_files_only=True)
    model = AutoModelForSequenceClassification.from_config(config, attn_implementation="sdpa")
    model.load_state_dict(torch.load(model_folder / "scibert-tuned.pt", map_location="cpu", weights_only=True))
    model = model.to(device).eval()
    auxiliary = joblib.load(model_folder / "auxiliary.joblib")
    batch_size = 48 if device == "cuda" else 12
    destination.mkdir()
    with source.open(encoding="utf-8") as stream:
        records = map(json.loads, stream)
        shard = 0
        while rows := list(islice(records, 1000)):
            logits = logits_for(model, tokenizer, rows, device, batch_size)
            choices, fused = classify_logits(auxiliary, rows, logits)
            # The sortable member distance represents the chosen class score,
            # keeping Spark's existing preview and archive format.
            weighted = np.exp(fused - fused.max(axis=1, keepdims=True))
            distances = 1 - weighted[np.arange(len(rows)), choices] / weighted.sum(axis=1)
            np.savez(destination / f"part-{shard:06d}.npz", paper_ids=[r["paper_id"] for r in rows],
                     vectors=fused, topics=choices, distances=distances)
            shard += 1


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("destination", type=Path)
    cli.add_argument("snapshot", type=Path)
    cli.add_argument("device", choices=("cpu", "cuda", "mps"))
    args = cli.parse_args()
    encode(args.source, args.destination, args.snapshot, args.device)