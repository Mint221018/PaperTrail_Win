"""Convert the verified iteration-096 checkpoint to a local CPU inference bundle."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import torch
from transformers import AutoConfig, AutoModelForSequenceClassification, AutoTokenizer

from papertrail.paper_classifier import CHECKPOINT_SHA256, CLASSES, MAX_TOKENS, MODEL_VERSION


def export(base_model, checkpoint, output):
    """Export known local weights with dynamic batch and token dimensions."""
    with checkpoint.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != CHECKPOINT_SHA256:
            raise ValueError("权重文件与第096轮校验记录不一致")
    if output.exists():
        raise ValueError("导出目录已存在，请改用新的目录")
    torch.set_num_threads(2)
    tokenizer = AutoTokenizer.from_pretrained(base_model, local_files_only=True)
    config = AutoConfig.from_pretrained(base_model, num_labels=len(CLASSES), local_files_only=True)
    model = AutoModelForSequenceClassification.from_config(config, attn_implementation="eager").eval()
    state = torch.load(checkpoint, map_location="cpu", weights_only=True)
    model.load_state_dict(state, strict=True)
    del state
    model_inputs = ("input_ids", "attention_mask", "token_type_ids")
    example = tokenizer("PaperTrail", "Classification example.", return_tensors="pt")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".export-", dir=output.parent) as scratch:
        bundle = Path(scratch) / "bundle"
        bundle.mkdir()
        tokenizer.backend_tokenizer.save(str(bundle / "tokenizer.json"))
        with torch.inference_mode():
            torch.onnx.export(
                model, tuple(example[k] for k in model_inputs), str(bundle / "classifier.onnx"),
                input_names=list(model_inputs), output_names=["logits"], opset_version=17,
                dynamic_axes={**{k: {0: "batch", 1: "sequence"} for k in model_inputs}, "logits": {0: "batch"}},
                dynamo=False,
            )
        (bundle / "manifest.json").write_text(json.dumps({
            "model_version": MODEL_VERSION, "checkpoint_sha256": CHECKPOINT_SHA256,
            "classes": list(CLASSES), "max_tokens": MAX_TOKENS,
        }, indent=2) + "\n", encoding="utf-8")
        bundle.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_model", type=Path)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.base_model, args.checkpoint, args.output)
