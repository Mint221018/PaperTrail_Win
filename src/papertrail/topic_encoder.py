"""Offline SPECTER subprocess for a bounded stream of frozen paper metadata."""

import argparse
import json
from pathlib import Path


def encode(source, destination, snapshot, device):
    """Write identity-aligned shards. Only validated, nonzero vectors are emitted."""
    import numpy as np
    import torch
    from sentence_transformers import SentenceTransformer

    torch.set_num_threads(2)
    if device == "mps":
        if not torch.backends.mps.is_available():
            raise ValueError("本机不支持MPS语义编码，请将PAPERTRAIL_TOPIC_DEVICE设为cpu")
        torch.mps.set_per_process_memory_fraction(.12)
    model = SentenceTransformer(
        str(snapshot), device=device, local_files_only=True, trust_remote_code=False,
        model_kwargs={"use_safetensors": True},
    )
    model.max_seq_length = 512
    destination.mkdir()

    def write_shard(rows, number):
        # Small blocks keep accelerator and tokenizer allocations bounded.
        vectors = []
        for offset in range(0, len(rows), 64):
            block = rows[offset:offset + 64]
            texts = [r["title"] + " [SEP] " + r["abstract"] for r in block]
            vectors.append(model.encode(
                texts, batch_size=4, normalize_embeddings=True, show_progress_bar=False,
            ).astype(np.float32))
            if device == "mps":
                torch.mps.empty_cache()
        matrix = np.concatenate(vectors)
        if (matrix.shape != (len(rows), 768) or not np.isfinite(matrix).all()
                or np.any(np.linalg.norm(matrix, axis=1) < .5)):
            raise ValueError("SPECTER返回了无效向量")
        np.savez(destination / f"part-{number:06}.npz",
                 paper_ids=[r["paper_id"] for r in rows], vectors=matrix)

    rows, number = [], 0
    with source.open(encoding="utf-8") as stream:
        for line in stream:
            rows.append(json.loads(line))
            if len(rows) == 1000:
                write_shard(rows, number)
                rows, number = [], number + 1
    if rows:
        write_shard(rows, number)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("device", choices=("cpu", "mps"))
    args = parser.parse_args()
    encode(args.source, args.destination, args.snapshot, args.device)
