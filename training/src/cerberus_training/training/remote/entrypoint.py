"""SageMaker container entrypoint for Guardian custom ModelTrainer jobs.

Top-level imports are stdlib only so the pure helpers can be unit-tested
without torch, datasets, transformers, or huggingface_hub installed. Those
libraries are imported lazily inside runtime functions.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)
LLAMA_CPP_REPO_URL = "https://github.com/ggml-org/llama.cpp.git"
DEFAULT_DATASET_PATH = "/opt/ml/input/data/train/train.jsonl"
DEFAULT_CHECKPOINT_DIR = "/opt/ml/checkpoints"
DEFAULT_MODEL_DIR = "/opt/ml/model"
DEFAULT_QUANT = "Q4_K_M"
_COMMIT_FILE = Path(__file__).with_name("llama_cpp_commit.txt")
_CHECKPOINT_PATTERN = re.compile(r"^checkpoint-(\d+)$")


def _default_llama_cpp_commit() -> str:
    return _COMMIT_FILE.read_text(encoding="utf-8").strip()


def parse_bool(value: str) -> bool:
    """Parse a SageMaker string hyperparameter into a boolean."""
    normalized = value.strip().lower()
    if normalized in {"true", "1"}:
        return True
    if normalized in {"false", "0"}:
        return False
    raise ValueError(f"invalid boolean value: {value!r}")


def resolve_output_revision(raw_revision: str | None) -> str:
    """Resolve and validate the newly created HF branch name for job uploads."""
    cleaned = (raw_revision or "").strip().strip("/")
    if not cleaned:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        return f"runs/{stamp}-{secrets.token_hex(3)}"
    if any(char.isspace() for char in cleaned):
        raise ValueError(f"output_revision must not contain spaces: {raw_revision!r}")
    lowered = cleaned.lower()
    if lowered in {"main", "master", "head"} or lowered.startswith("refs/") or ".." in cleaned:
        raise ValueError(
            f"output_revision must name a new branch rather than {raw_revision!r}"
        )
    return cleaned


def _resolve_dataset_path(configured_path: str) -> str:
    candidate = Path(configured_path)
    if candidate.is_file():
        return str(candidate)
    if configured_path == DEFAULT_DATASET_PATH and candidate.parent.is_dir():
        jsonl_files = sorted(candidate.parent.glob("*.jsonl"))
        if len(jsonl_files) == 1:
            return str(jsonl_files[0])
    return configured_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse SageMaker hyperparameters and container paths."""
    parser = argparse.ArgumentParser(
        description="Guardian remote SageMaker training entrypoint"
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument("--model-id", "--model_id", dest="model_id", required=True)
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--dataset-path",
        "--dataset_path",
        dest="dataset_path",
        default=DEFAULT_DATASET_PATH,
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--output-repo", "--output_repo", dest="output_repo", required=True
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--output-revision",
        "--output_revision",
        dest="output_revision",
        default="",
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument("--epochs", type=int, default=1)
    # pyrefly: ignore[unused-call-result]
    parser.add_argument("--learning-rate", "--learning_rate", dest="learning_rate", type=float, default=2e-5)
    # pyrefly: ignore[unused-call-result]
    parser.add_argument("--batch-size", "--batch_size", dest="batch_size", type=int, default=4)
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--gradient-accumulation-steps",
        "--gradient_accumulation_steps",
        dest="gradient_accumulation_steps",
        type=int,
        default=1,
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--max-seq-length", "--max_seq_length", dest="max_seq_length", type=int, default=1536
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--completion-only",
        "--completion_only",
        dest="completion_only",
        default="true",
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--use-liger-kernel",
        "--use_liger_kernel",
        dest="use_liger_kernel",
        default="true",
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--gradient-checkpointing",
        "--gradient_checkpointing",
        dest="gradient_checkpointing",
        default="false",
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--save-steps", "--save_steps", dest="save_steps", type=int, default=1000
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--dataloader-num-workers",
        "--dataloader_num_workers",
        dest="dataloader_num_workers",
        type=int,
        default=2,
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--export-gguf", "--export_gguf", dest="export_gguf", default="false"
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument("--quant", default=DEFAULT_QUANT)
    # pyrefly: ignore[unused-call-result]
    parser.add_argument("--seed", type=int, default=2026)
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--checkpoint-dir",
        "--checkpoint_dir",
        dest="checkpoint_dir",
        default=DEFAULT_CHECKPOINT_DIR,
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--model-dir", "--model_dir", dest="model_dir", default=DEFAULT_MODEL_DIR
    )
    # pyrefly: ignore[unused-call-result]
    parser.add_argument(
        "--llama-cpp-commit",
        "--llama_cpp_commit",
        dest="llama_cpp_commit",
        default=_default_llama_cpp_commit(),
    )
    return parser.parse_args(argv)


def require_vocab_match(tokenizer_length: int, config_vocab_size: int) -> None:
    """Reject a tokenizer whose vocabulary size disagrees with the model."""
    if tokenizer_length != config_vocab_size:
        raise ValueError(
            "tokenizer/model vocab mismatch: "
            f"tokenizer={tokenizer_length}, "
            f"model.config.vocab_size={config_vocab_size}"
        )


def _extract_token_ids(encoded: object) -> list[int]:
    """Normalize apply_chat_template output (list[int] or BatchEncoding) to list[int]."""
    raw_ids: object
    if isinstance(encoded, Mapping):
        # Transformers v5 returns BatchEncoding with "input_ids" by default.
        # pyrefly: ignore[explicit-any-use]
        raw_ids = encoded["input_ids"]
    else:
        raw_ids = getattr(encoded, "input_ids", encoded)
    if not isinstance(raw_ids, Iterable):
        raise TypeError(f"Expected iterable token ids, got {type(raw_ids).__name__}")
    # pyrefly: ignore[explicit-any-use]
    return [int(token) for token in raw_ids]


def encode_messages(
    # pyrefly: ignore[explicit-any]
    tokenizer: Any,
    # pyrefly: ignore[explicit-any]
    messages: list[dict[str, Any]],
    max_seq_length: int,
    *,
    completion_only: bool,
) -> dict[str, list[int]] | None:
    """Tokenize one chat example with optional completion-only loss masking."""
    full_ids = _extract_token_ids(
        # pyrefly: ignore[explicit-any-use]
        tokenizer.apply_chat_template(
            messages, tokenize=True, add_generation_prompt=False
        )
    )
    if not completion_only:
        if len(full_ids) > max_seq_length:
            return None
        return {
            "input_ids": full_ids,
            "attention_mask": [1] * len(full_ids),
            "labels": list(full_ids),
        }

    prompt_messages = [
        message for message in messages if message.get("role") != "assistant"
    ]
    prompt_ids = _extract_token_ids(
        # pyrefly: ignore[explicit-any-use]
        tokenizer.apply_chat_template(
            prompt_messages, tokenize=True, add_generation_prompt=True
        )
    )
    if full_ids[: len(prompt_ids)] != prompt_ids:
        raise ValueError(
            "completion-only prompt tokens are not a prefix of the full chat tokens"
        )
    if len(full_ids) > max_seq_length:
        return None
    labels = [-100] * len(prompt_ids) + full_ids[len(prompt_ids) :]
    return {
        "input_ids": full_ids,
        "attention_mask": [1] * len(full_ids),
        "labels": labels,
    }


def encode_batch(
    # pyrefly: ignore[explicit-any]
    batch: Mapping[str, list[Any]],
    # pyrefly: ignore[explicit-any]
    tokenizer: Any,
    max_seq_length: int,
    *,
    completion_only: bool,
) -> dict[str, list[list[int]]]:
    """Tokenize one batch of chat examples for Arrow Dataset.map streaming."""
    input_ids_out: list[list[int]] = []
    attention_mask_out: list[list[int]] = []
    labels_out: list[list[int]] = []
    # pyrefly: ignore[explicit-any-use]
    for messages in batch.get("messages", ()):
        # pyrefly: ignore[implicit-bool]
        if not messages:
            continue
        example = encode_messages(
            tokenizer,
            # pyrefly: ignore[unknown-argument-type]
            messages,
            max_seq_length,
            completion_only=completion_only,
        )
        if example is None:
            continue
        input_ids_out.append(example["input_ids"])
        attention_mask_out.append(example["attention_mask"])
        labels_out.append(example["labels"])
    return {
        "input_ids": input_ids_out,
        "attention_mask": attention_mask_out,
        "labels": labels_out,
    }


def _build_train_dataset(
    # pyrefly: ignore[explicit-any]
    dataset_cls: Any,
    # pyrefly: ignore[explicit-any]
    raw_rows: Any,
    # pyrefly: ignore[explicit-any]
    tokenizer: Any,
    max_seq_length: int,
    *,
    completion_only: bool,
# pyrefly: ignore[explicit-any]
) -> tuple[Any, int, int, int]:
    """Tokenize *raw_rows* using Arrow disk-backed mapping when available."""
    if hasattr(raw_rows, "map") and hasattr(raw_rows, "column_names"):
        # pyrefly: ignore[explicit-any-use]
        total_rows = len(raw_rows)
        # Spawn workers only on larger datasets so small smoke runs skip pool setup.
        num_proc: int | None = None
        if total_rows >= 2000:
            cpu_workers = min(4, os.cpu_count() or 1)
            if cpu_workers > 1:
                os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
                num_proc = cpu_workers
        # pyrefly: ignore[explicit-any-use]
        train_dataset = raw_rows.map(
            encode_batch,
            batched=True,
            batch_size=1000,
            writer_batch_size=1000,
            # pyrefly: ignore[explicit-any-use]
            remove_columns=list(raw_rows.column_names),
            num_proc=num_proc,
            fn_kwargs={
                "tokenizer": tokenizer,
                "max_seq_length": max_seq_length,
                "completion_only": completion_only,
            },
            desc="Tokenizing training dataset",
        )
        # pyrefly: ignore[explicit-any-use]
        kept_rows = len(train_dataset)
        return train_dataset, total_rows, kept_rows, total_rows - kept_rows

    # pyrefly: ignore[explicit-any-use]
    rows_list = list(raw_rows)
    total_rows = len(rows_list)
    encoded = encode_batch(
        {
            "messages": [
                row.get("messages") if isinstance(row, Mapping) else None
                for row in rows_list
            ]
        },
        tokenizer=tokenizer,
        max_seq_length=max_seq_length,
        completion_only=completion_only,
    )
    built_rows = [
        {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
            "labels": labels,
        }
        for input_ids, attention_mask, labels in zip(
            encoded["input_ids"],
            encoded["attention_mask"],
            encoded["labels"],
            strict=True,
        )
    ]
    # pyrefly: ignore[explicit-any-use]
    train_dataset = dataset_cls.from_list(built_rows)
    kept_rows = len(built_rows)
    return train_dataset, total_rows, kept_rows, total_rows - kept_rows


def find_latest_checkpoint(directory: Path) -> Path | None:
    """Return the highest-step ``checkpoint-<N>`` directory, if any."""
    if not directory.is_dir():
        return None
    best_step: int | None = None
    best_path: Path | None = None
    for entry in directory.iterdir():
        if not entry.is_dir():
            continue
        match = _CHECKPOINT_PATTERN.match(entry.name)
        if match is None:
            continue
        step = int(match.group(1))
        if best_step is None or step > best_step:
            best_step = step
            best_path = entry
    return best_path


# pyrefly: ignore[explicit-any]
def ensure_llama_control_tokens(tokenizer: Any) -> None:
    """Expose a legacy ``</s>`` token as a special token for llama.cpp."""
    # pyrefly: ignore[explicit-any-use]
    vocab = tokenizer.get_vocab()
    if "</s>" not in vocab:
        return
    # pyrefly: ignore[explicit-any-use]
    if "</s>" in tokenizer.all_special_tokens:
        return
    # pyrefly: ignore[explicit-any-use, implicit-bool]
    additional = list(getattr(tokenizer, "additional_special_tokens", None) or [])
    if "</s>" not in additional:
        additional.append("</s>")
    # pyrefly: ignore[explicit-any-use]
    tokenizer.add_special_tokens({"additional_special_tokens": additional})


# pyrefly: ignore[explicit-any]
def _run_command(command: list[Any], *, cwd: Path | None = None) -> None:
    # pyrefly: ignore[explicit-any-use]
    rendered = [str(part) for part in command]
    LOGGER.info("Running command: %s", " ".join(rendered))
    # pyrefly: ignore[unused-call-result]
    subprocess.run(
        rendered,
        cwd=str(cwd) if cwd is not None else None,
        check=True,
    )


def _clone_llama_cpp(destination: Path, commit: str) -> Path:
    _run_command(["git", "clone", LLAMA_CPP_REPO_URL, destination])
    _run_command(["git", "-C", destination, "checkout", commit])
    return destination


def _convert_to_f16_gguf(
    repo_dir: Path, model_dir: Path, output_path: Path
) -> Path:
    _run_command(
        [
            sys.executable,
            repo_dir / "convert_hf_to_gguf.py",
            model_dir,
            "--outfile",
            output_path,
            "--outtype",
            "f16",
        ],
        cwd=repo_dir,
    )
    return output_path


def _llama_quantize_candidates(repo_dir: Path) -> list[Path]:
    build_bin = repo_dir / "build" / "bin"
    return [
        build_bin / "llama-quantize",
        build_bin / "Release" / "llama-quantize",
        build_bin / "llama-quantize.exe",
        build_bin / "Release" / "llama-quantize.exe",
    ]


def _resolve_llama_quantize(repo_dir: Path) -> Path:
    for candidate in _llama_quantize_candidates(repo_dir):
        if candidate.is_file():
            return candidate
    system_binary = shutil.which("llama-quantize")
    if system_binary is not None:
        return Path(system_binary)
    build_dir = repo_dir / "build"
    # pyrefly: ignore[implicit-bool]
    jobs = str(os.cpu_count() or 2)
    _run_command(
        [
            "cmake",
            "-S",
            repo_dir,
            "-B",
            build_dir,
            "-DCMAKE_BUILD_TYPE=Release",
            "-DLLAMA_CURL=OFF",
            "-DGGML_NATIVE=OFF",
        ]
    )
    _run_command(
        [
            "cmake",
            "--build",
            build_dir,
            "--target",
            "llama-quantize",
            "--config",
            "Release",
            "-j",
            jobs,
        ]
    )
    for candidate in _llama_quantize_candidates(repo_dir):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        f"llama-quantize binary not found after building in {build_dir}"
    )


def _export_gguf(
    model_dir: Path,
    output_repo: str,
    quant: str,
    llama_cpp_commit: str,
    hf_token: str | None,
    output_revision: str | None = None,
) -> None:
    from huggingface_hub import HfApi

    branch = resolve_output_revision(output_revision)
    output_name = f"guardian-{quant}.gguf"
    with tempfile.TemporaryDirectory(prefix="guardian-gguf-") as temp_root:
        work_dir = Path(temp_root)
        repo_dir = _clone_llama_cpp(work_dir / "llama.cpp", llama_cpp_commit)
        f16_path = work_dir / "model-f16.gguf"
        # pyrefly: ignore[unused-call-result]
        _convert_to_f16_gguf(repo_dir, model_dir, f16_path)
        quantize_binary = _resolve_llama_quantize(repo_dir)
        quant_path = work_dir / output_name
        _run_command(
            [quantize_binary, f16_path, quant_path, quant], cwd=repo_dir
        )
        LOGGER.info("Quantized GGUF artifact %s", output_name)
        api = HfApi(token=hf_token)
        # pyrefly: ignore[unused-call-result]
        api.upload_file(
            path_or_fileobj=str(quant_path),
            path_in_repo=output_name,
            repo_id=output_repo,
            repo_type="model",
            revision=branch,
        )
    LOGGER.info(
        "Uploaded GGUF artifact %s to %s (branch %s)",
        output_name,
        output_repo,
        branch,
    )


def main(argv: list[str] | None = None) -> None:
    """Run remote training, save artifacts, upload to HF, and optionally export GGUF."""
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # pyrefly: ignore[explicit-any-use]
    completion_only = parse_bool(args.completion_only)
    # pyrefly: ignore[explicit-any-use]
    export_gguf = parse_bool(args.export_gguf)
    # Opt-in seams for local-container smoke tests; default behavior is unchanged.
    local_cpu = parse_bool(os.environ.get("GUARDIAN_TRAIN_CPU", "false"))
    skip_hf_upload = parse_bool(os.environ.get("GUARDIAN_SKIP_HF_UPLOAD", "false"))
    # pyrefly: ignore[explicit-any-use]
    use_liger_kernel = parse_bool(args.use_liger_kernel) and not local_cpu
    # pyrefly: ignore[explicit-any-use]
    gradient_checkpointing = parse_bool(args.gradient_checkpointing) and not local_cpu
    # pyrefly: ignore[explicit-any-use]
    dataloader_num_workers = 0 if local_cpu else args.dataloader_num_workers
    optim = "adamw_torch" if local_cpu else "adamw_torch_fused"
    # pyrefly: ignore[explicit-any-use]
    output_revision = resolve_output_revision(args.output_revision)

    import torch
    # pyrefly: ignore[implicit-reexport]
    from datasets import Dataset, load_dataset
    from huggingface_hub import HfApi
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        DataCollatorForSeq2Seq,
        Trainer,
        TrainingArguments,
    )

    # pyrefly: ignore[implicit-bool]
    hf_token = os.environ.get("HF_TOKEN") or None
    # pyrefly: ignore[explicit-any-use]
    tokenizer = AutoTokenizer.from_pretrained(args.model_id, token=hf_token)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    dataset_path = _resolve_dataset_path(
        # pyrefly: ignore[explicit-any-use]
        args.dataset_path
    )
    raw_rows = load_dataset(
        "json", data_files=dataset_path, split="train"
    )
    # pyrefly: ignore[partially-unknown-type]
    train_dataset, total_rows, kept_rows, dropped_rows = _build_train_dataset(
        Dataset,
        raw_rows,
        tokenizer,
        # pyrefly: ignore[explicit-any-use]
        args.max_seq_length,
        completion_only=completion_only,
    )
    if kept_rows == 0:
        raise ValueError(
            # pyrefly: ignore[explicit-any-use]
            "no training examples fit within "
            f"max_seq_length={args.max_seq_length}"
        )
    LOGGER.info(
        "Loaded %d rows from %s; kept %d examples; dropped %d "
        "overlong/empty examples (max_seq_length=%d)",
        total_rows,
        dataset_path,
        kept_rows,
        dropped_rows,
        # pyrefly: ignore[explicit-any-use]
        args.max_seq_length,
    )

    model = AutoModelForCausalLM.from_pretrained(
        # pyrefly: ignore[explicit-any-use]
        args.model_id,
        torch_dtype=torch.float32 if local_cpu else torch.bfloat16,
        token=hf_token,
    )
    require_vocab_match(len(tokenizer), model.config.vocab_size)
    if getattr(model.config, "pad_token_id", None) is None:
        model.config.pad_token_id = tokenizer.pad_token_id

    # pyrefly: ignore[explicit-any-use]
    checkpoint_dir = Path(args.checkpoint_dir)
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    # pyrefly: ignore[explicit-any-use]
    model_dir = Path(args.model_dir)
    model_dir.mkdir(parents=True, exist_ok=True)

    training_args = TrainingArguments(
        output_dir=str(checkpoint_dir),
        # pyrefly: ignore[explicit-any-use]
        num_train_epochs=args.epochs,
        # pyrefly: ignore[explicit-any-use]
        per_device_train_batch_size=args.batch_size,
        # pyrefly: ignore[explicit-any-use]
        gradient_accumulation_steps=args.gradient_accumulation_steps,
        # pyrefly: ignore[explicit-any-use]
        learning_rate=args.learning_rate,
        bf16=not local_cpu,
        logging_steps=10,
        save_strategy="steps",
        # pyrefly: ignore[explicit-any-use]
        save_steps=args.save_steps,
        save_total_limit=2,
        train_sampling_strategy="group_by_length",
        report_to=[],
        remove_unused_columns=False,
        use_liger_kernel=use_liger_kernel,
        gradient_checkpointing=gradient_checkpointing,
        dataloader_num_workers=dataloader_num_workers,
        optim=optim,
        # pyrefly: ignore[explicit-any-use]
        seed=args.seed,
    )
    LOGGER.info(
        "Training configuration: batch_size=%s grad_accum=%s max_seq_length=%s "
        "bf16=%s use_liger_kernel=%s gradient_checkpointing=%s save_steps=%s "
        "dataloader_num_workers=%s optim=%s",
        # pyrefly: ignore[explicit-any-use]
        args.batch_size,
        # pyrefly: ignore[explicit-any-use]
        args.gradient_accumulation_steps,
        # pyrefly: ignore[explicit-any-use]
        args.max_seq_length,
        not local_cpu,
        use_liger_kernel,
        gradient_checkpointing,
        # pyrefly: ignore[explicit-any-use]
        args.save_steps,
        dataloader_num_workers,
        optim,
    )
    data_collator = DataCollatorForSeq2Seq(
        tokenizer=tokenizer,
        padding=True,
        label_pad_token_id=-100,
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=train_dataset,
        data_collator=data_collator,
    )
    resume_checkpoint = find_latest_checkpoint(checkpoint_dir)
    result = trainer.train(
        resume_from_checkpoint=(
            str(resume_checkpoint) if resume_checkpoint is not None else None
        )
    )
    metrics = getattr(result, "metrics", None)
    LOGGER.info(
        "Training complete: resume_from_checkpoint=%s metrics=%s",
        resume_checkpoint.name if resume_checkpoint is not None else None,
        metrics,
    )

    trainer.save_model(str(model_dir))
    ensure_llama_control_tokens(tokenizer)
    tokenizer.save_pretrained(str(model_dir))

    if skip_hf_upload:
        LOGGER.info(
            "Skipping Hugging Face upload (GUARDIAN_SKIP_HF_UPLOAD=true)"
        )
    else:
        api = HfApi(token=hf_token)
        # pyrefly: ignore[unused-call-result]
        api.create_repo(
            # pyrefly: ignore[explicit-any-use]
            repo_id=args.output_repo, repo_type="model", exist_ok=True
        )
        # pyrefly: ignore[unused-call-result]
        api.create_branch(
            # pyrefly: ignore[explicit-any-use]
            repo_id=args.output_repo,
            branch=output_revision,
            repo_type="model",
            exist_ok=False,
        )
        # pyrefly: ignore[unused-call-result]
        api.upload_folder(
            folder_path=str(model_dir),
            # pyrefly: ignore[explicit-any-use]
            repo_id=args.output_repo,
            repo_type="model",
            revision=output_revision,
            delete_patterns=["*.gguf"],
        )
        LOGGER.info(
            "Uploaded safetensors model artifacts to Hugging Face repo %s (branch %s)",
            # pyrefly: ignore[explicit-any-use]
            args.output_repo,
            output_revision,
        )

    if export_gguf:
        _export_gguf(
            model_dir,
            # pyrefly: ignore[explicit-any-use]
            args.output_repo,
            # pyrefly: ignore[explicit-any-use]
            args.quant,
            # pyrefly: ignore[explicit-any-use]
            args.llama_cpp_commit,
            hf_token,
            output_revision=output_revision,
        )
        LOGGER.info(
            "GGUF export complete: %s@%s:guardian-%s.gguf",
            # pyrefly: ignore[explicit-any-use]
            args.output_repo,
            output_revision,
            # pyrefly: ignore[explicit-any-use]
            args.quant,
        )


if __name__ == "__main__":
    main()
