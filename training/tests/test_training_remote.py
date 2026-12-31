"""Offline tests for the remote SageMaker training payload."""

from __future__ import annotations

import importlib.resources
import logging
import subprocess
import sys
import types
from pathlib import Path
from typing import Self

import pytest

from cerberus_training.training import model_trainer as model_trainer_module
from cerberus_training.training.remote import entrypoint as entrypoint_module
from cerberus_training.training.remote.entrypoint import (
    encode_batch,
    encode_messages,
    ensure_llama_control_tokens,
    find_latest_checkpoint,
    main,
    parse_args,
    parse_bool,
    require_vocab_match,
    resolve_output_revision,
)

EXPECTED_REQUIREMENTS = (
    "transformers==5.3.0\n"
    "datasets==4.5.0\n"
    "accelerate==1.13.0\n"
    "huggingface-hub==1.10.0\n"
    "safetensors==0.7.0\n"
    "gguf==0.19.0\n"
    "liger-kernel==0.8.7\n"
)
EXPECTED_COMMIT = "2af3213395dbb57d926a39caea6b22fbde484e5c"
REMOTE_DIR = Path(entrypoint_module.__file__).parent

MESSAGES = [
    {"role": "system", "content": "1 2"},
    {"role": "user", "content": "3 4"},
    {"role": "assistant", "content": "5 6"},
]

HEADER_TOKENS = {"system": 106, "user": 104, "assistant": 109}


class FakeChatTokenizer:
    """Deterministic chat template whose generation prompt prefixes the full chat."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def apply_chat_template(
        self,
        messages: list[dict[str, str]],
        tokenize: bool = False,
        add_generation_prompt: bool = False,
        **_kwargs: object,
    ) -> list[int]:
        assert tokenize is True
        self.calls.append(
            {
                "messages": [dict(message) for message in messages],
                "add_generation_prompt": add_generation_prompt,
            }
        )
        ids: list[int] = []
        for message in messages:
            ids.append(HEADER_TOKENS[message["role"]])
            ids.extend(int(part) for part in message["content"].split())
        if add_generation_prompt:
            ids.append(HEADER_TOKENS["assistant"])
        return ids


class MismatchTokenizer(FakeChatTokenizer):
    def apply_chat_template(
        self,
        messages: list[dict[str, str]],
        tokenize: bool = False,
        add_generation_prompt: bool = False,
        **_kwargs: object,
    ) -> list[int]:
        if add_generation_prompt:
            return [1, 2, 999]
        return [1, 2, 3, 4]


class FakeControlTokenizer:
    def __init__(
        self,
        vocab: dict[str, int],
        specials: list[str] | None = None,
    ) -> None:
        self.vocab = dict(vocab)
        self.all_special_tokens = list(specials or [])
        self.additional_special_tokens: list[str] = []
        self.added: list[dict[str, list[str]]] = []

    def get_vocab(self) -> dict[str, int]:
        return dict(self.vocab)

    def add_special_tokens(self, payload: dict[str, list[str]]) -> None:
        self.added.append(payload)
        for token in payload.get("additional_special_tokens", []):
            if token not in self.all_special_tokens:
                self.all_special_tokens.append(token)
            if token not in self.additional_special_tokens:
                self.additional_special_tokens.append(token)


class ContainerTokenizer:
    """Tokenizer fake used by main() integration tests."""

    def __init__(self, events: list[str]) -> None:
        self.events = events
        self._pad_token: str | None = None
        self.pad_token_id: int | None = None
        self.eos_token = "</s>"
        self.eos_token_id = 2
        self.vocab = {"</s>": 2, "<unk>": 3}
        self.all_special_tokens: list[str] = []
        self.additional_special_tokens: list[str] = []
        self.template_calls: list[tuple[list[dict[str, str]], bool]] = []
        self.added_special_tokens: list[dict[str, list[str]]] = []
        self.saved_dirs: list[str] = []

    @property
    def pad_token(self) -> str | None:
        return self._pad_token

    @pad_token.setter
    def pad_token(self, value: str | None) -> None:
        self._pad_token = value
        self.pad_token_id = self.eos_token_id if value == self.eos_token else None

    def __len__(self) -> int:
        return len(self.vocab)

    def get_vocab(self) -> dict[str, int]:
        return dict(self.vocab)

    def add_special_tokens(self, payload: dict[str, list[str]]) -> None:
        self.added_special_tokens.append(payload)
        self.events.append("add_special_tokens")
        for token in payload.get("additional_special_tokens", []):
            if token not in self.all_special_tokens:
                self.all_special_tokens.append(token)
            if token not in self.additional_special_tokens:
                self.additional_special_tokens.append(token)

    def save_pretrained(self, path: str) -> None:
        self.saved_dirs.append(str(path))
        self.events.append("tokenizer_save")

    def apply_chat_template(
        self,
        messages: list[dict[str, str]],
        tokenize: bool = False,
        add_generation_prompt: bool = False,
        **_kwargs: object,
    ) -> list[int]:
        assert tokenize is True
        self.template_calls.append(
            ([dict(message) for message in messages], add_generation_prompt)
        )
        ids: list[int] = []
        for message in messages:
            ids.append(HEADER_TOKENS[message["role"]])
            ids.extend(int(part) for part in message["content"].split())
        if add_generation_prompt:
            ids.append(HEADER_TOKENS["assistant"])
        return ids


def install_fake_ml_modules(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, object]],
) -> dict[str, object]:
    events: list[dict[str, object]] = []
    event_names: list[str] = []
    state: dict[str, object] = {
        "events": events,
        "event_names": event_names,
        "tokenizer": ContainerTokenizer(event_names),
        "model_calls": [],
        "training_args": [],
        "collators": [],
        "trainers": [],
        "load_dataset_calls": [],
        "hf_api_inits": [],
    }

    class FakeModelConfig:
        vocab_size = 2

    class FakeModel:
        config = FakeModelConfig()

    state["model"] = FakeModel()

    tokenizer = state["tokenizer"]

    class FakeAutoTokenizer:
        @classmethod
        def from_pretrained(cls, *args: object, **kwargs: object) -> object:
            events.append(
                {"event": "tokenizer_load", "args": args, "kwargs": kwargs}
            )
            return tokenizer

    class FakeAutoModel:
        @classmethod
        def from_pretrained(cls, *args: object, **kwargs: object) -> object:
            state["model_calls"].append({"args": args, "kwargs": kwargs})
            return state["model"]

    class FakeTrainingArguments:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs
            state["training_args"].append(kwargs)

    class FakeCollator:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs
            state["collators"].append(kwargs)

    class FakeResult:
        metrics = {"train_loss": 0.25, "train_runtime": 12.5}

    class FakeTrainer:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs
            state["trainers"].append(kwargs)
            events.append({"event": "trainer_init", "kwargs": kwargs})

        def train(self, **kwargs: object) -> FakeResult:
            events.append({"event": "trainer_train", "kwargs": kwargs})
            return FakeResult()

        def save_model(self, path: str) -> None:
            events.append({"event": "trainer_save_model", "path": path})
            event_names.append("trainer_save_model")

    class FakeHfApi:
        def __init__(self, token: str | None = None) -> None:
            self.token = token
            state["hf_api_inits"].append(token)
            events.append({"event": "hf_api_init", "token": token})

        def create_repo(self, **kwargs: object) -> None:
            events.append({"event": "create_repo", "kwargs": kwargs})
            event_names.append("create_repo")

        def create_branch(self, **kwargs: object) -> None:
            events.append({"event": "create_branch", "kwargs": kwargs})
            event_names.append("create_branch")

        def upload_folder(self, **kwargs: object) -> None:
            events.append({"event": "upload_folder", "kwargs": kwargs})
            event_names.append("upload_folder")

        def upload_file(self, **kwargs: object) -> None:
            events.append({"event": "upload_file", "kwargs": kwargs})
            event_names.append("upload_file")

    class FakeBuiltDataset:
        def __init__(self, built_rows: list[dict[str, object]]) -> None:
            self.rows = built_rows

        @classmethod
        def from_list(cls, built_rows: list[dict[str, object]]) -> Self:
            dataset = cls(list(built_rows))
            state["train_dataset"] = dataset
            events.append({"event": "from_list", "rows": dataset.rows})
            return dataset

    def fake_load_dataset(*args: object, **kwargs: object) -> list[dict[str, object]]:
        state["load_dataset_calls"].append({"args": args, "kwargs": kwargs})
        events.append({"event": "load_dataset", "args": args, "kwargs": kwargs})
        return rows

    fake_torch = types.ModuleType("torch")
    fake_torch.bfloat16 = "BF16"  # type: ignore[attr-defined]
    fake_torch.float32 = "FP32"  # type: ignore[attr-defined]
    fake_datasets = types.ModuleType("datasets")
    fake_datasets.load_dataset = fake_load_dataset  # type: ignore[attr-defined]
    fake_datasets.Dataset = FakeBuiltDataset  # type: ignore[attr-defined]
    fake_transformers = types.ModuleType("transformers")
    fake_transformers.AutoTokenizer = FakeAutoTokenizer  # type: ignore[attr-defined]
    fake_transformers.AutoModelForCausalLM = FakeAutoModel  # type: ignore[attr-defined]
    fake_transformers.TrainingArguments = FakeTrainingArguments  # type: ignore[attr-defined]
    fake_transformers.DataCollatorForSeq2Seq = FakeCollator  # type: ignore[attr-defined]
    fake_transformers.Trainer = FakeTrainer  # type: ignore[attr-defined]
    fake_hub = types.ModuleType("huggingface_hub")
    fake_hub.HfApi = FakeHfApi  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "datasets", fake_datasets)
    monkeypatch.setitem(sys.modules, "transformers", fake_transformers)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)
    return state


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("true", True),
        ("TRUE", True),
        ("1", True),
        ("false", False),
        ("FALSE", False),
        ("0", False),
    ],
)
def test_parse_bool_accepts_known_values(value: str, expected: bool) -> None:
    assert parse_bool(value) is expected


@pytest.mark.parametrize("value", ["yes", "no", "2", "", "maybe"])
def test_parse_bool_rejects_unknown_values(value: str) -> None:
    with pytest.raises(ValueError):
        parse_bool(value)


def test_parse_args_defaults() -> None:
    args = parse_args(["--model-id", "org/base", "--output-repo", "org/out"])
    assert args.model_id == "org/base"
    assert args.output_repo == "org/out"
    assert args.output_revision == ""
    assert args.dataset_path == "/opt/ml/input/data/train/train.jsonl"
    assert args.epochs == 1
    assert args.learning_rate == 2e-5
    assert args.batch_size == 4
    assert args.gradient_accumulation_steps == 1
    assert args.max_seq_length == 1536
    assert args.completion_only == "true"
    assert args.use_liger_kernel == "true"
    assert args.gradient_checkpointing == "false"
    assert args.save_steps == 1000
    assert args.dataloader_num_workers == 2
    assert args.export_gguf == "false"
    assert args.quant == "Q4_K_M"
    assert args.seed == 2026
    assert args.checkpoint_dir == "/opt/ml/checkpoints"
    assert args.model_dir == "/opt/ml/model"
    assert args.llama_cpp_commit == EXPECTED_COMMIT


def test_parse_args_custom_values_and_underscore_aliases() -> None:
    args = parse_args(
        [
            "--model_id",
            "org/base",
            "--output_repo",
            "org/out",
            "--output_revision",
            "runs/custom-exp",
            "--dataset_path",
            "/tmp/train.jsonl",
            "--epochs",
            "3",
            "--learning_rate",
            "0.0003",
            "--batch_size",
            "8",
            "--gradient_accumulation_steps",
            "2",
            "--max_seq_length",
            "2048",
            "--completion_only",
            "false",
            "--use_liger_kernel",
            "false",
            "--gradient_checkpointing",
            "true",
            "--save_steps",
            "250",
            "--dataloader_num_workers",
            "4",
            "--export_gguf",
            "true",
            "--quant",
            "Q8_0",
            "--seed",
            "7",
            "--checkpoint_dir",
            "/tmp/checkpoints",
            "--model_dir",
            "/tmp/model",
            "--llama_cpp_commit",
            "a" * 40,
        ]
    )
    assert args.model_id == "org/base"
    assert args.output_repo == "org/out"
    assert args.output_revision == "runs/custom-exp"
    assert args.dataset_path == "/tmp/train.jsonl"
    assert args.epochs == 3
    assert args.learning_rate == 0.0003
    assert args.batch_size == 8
    assert args.gradient_accumulation_steps == 2
    assert args.max_seq_length == 2048
    assert args.completion_only == "false"
    assert args.use_liger_kernel == "false"
    assert args.gradient_checkpointing == "true"
    assert args.save_steps == 250
    assert args.dataloader_num_workers == 4
    assert args.export_gguf == "true"
    assert args.quant == "Q8_0"
    assert args.seed == 7
    assert args.checkpoint_dir == "/tmp/checkpoints"
    assert args.model_dir == "/tmp/model"
    assert args.llama_cpp_commit == "a" * 40


@pytest.mark.parametrize(
    "argv",
    [
        ["--output-repo", "org/out"],
        ["--model-id", "org/base"],
    ],
)
def test_parse_args_requires_model_id_and_output_repo(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(argv)


def test_require_vocab_match_accepts_equal_sizes() -> None:
    assert require_vocab_match(151936, 151936) is None


def test_require_vocab_match_rejects_mismatch_with_both_numbers() -> None:
    with pytest.raises(ValueError) as excinfo:
        require_vocab_match(151936, 151665)
    assert str(excinfo.value) == (
        "tokenizer/model vocab mismatch: tokenizer=151936, "
        "model.config.vocab_size=151665"
    )


def test_encode_messages_completion_only_masks_prompt_tokens() -> None:
    tokenizer = FakeChatTokenizer()
    encoded = encode_messages(tokenizer, MESSAGES, 64, completion_only=True)
    assert encoded == {
        "input_ids": [106, 1, 2, 104, 3, 4, 109, 5, 6],
        "attention_mask": [1, 1, 1, 1, 1, 1, 1, 1, 1],
        "labels": [-100, -100, -100, -100, -100, -100, -100, 5, 6],
    }
    assert tokenizer.calls == [
        {"messages": MESSAGES, "add_generation_prompt": False},
        {"messages": MESSAGES[:2], "add_generation_prompt": True},
    ]


def test_encode_messages_accepts_transformers_v5_batch_encoding() -> None:
    class BatchEncodingTokenizer(FakeChatTokenizer):
        def apply_chat_template(
            self,
            messages: list[dict[str, str]],
            tokenize: bool = False,
            add_generation_prompt: bool = False,
            **_kwargs: object,
        ) -> dict[str, list[int]]:  # type: ignore[override]
            ids = super().apply_chat_template(
                messages,
                tokenize=tokenize,
                add_generation_prompt=add_generation_prompt,
            )
            return {"input_ids": ids, "attention_mask": [1] * len(ids)}

    encoded = encode_messages(
        BatchEncodingTokenizer(), MESSAGES, 64, completion_only=True
    )
    assert encoded == {
        "input_ids": [106, 1, 2, 104, 3, 4, 109, 5, 6],
        "attention_mask": [1, 1, 1, 1, 1, 1, 1, 1, 1],
        "labels": [-100, -100, -100, -100, -100, -100, -100, 5, 6],
    }


def test_encode_messages_returns_none_when_overlong() -> None:
    assert (
        encode_messages(FakeChatTokenizer(), MESSAGES, 8, completion_only=True) is None
    )
    assert (
        encode_messages(FakeChatTokenizer(), MESSAGES, 9, completion_only=True)
        is not None
    )
    assert (
        encode_messages(FakeChatTokenizer(), MESSAGES, 8, completion_only=False)
        is None
    )


def test_encode_messages_rejects_non_prefix_prompt() -> None:
    with pytest.raises(ValueError):
        encode_messages(MismatchTokenizer(), MESSAGES, 64, completion_only=True)


def test_encode_messages_non_completion_only_keeps_all_labels() -> None:
    tokenizer = FakeChatTokenizer()
    encoded = encode_messages(tokenizer, MESSAGES, 9, completion_only=False)
    assert encoded is not None
    assert encoded["input_ids"] == [106, 1, 2, 104, 3, 4, 109, 5, 6]
    assert encoded["attention_mask"] == [1] * 9
    assert encoded["labels"] == encoded["input_ids"]
    assert tokenizer.calls == [
        {"messages": MESSAGES, "add_generation_prompt": False}
    ]


def test_find_latest_checkpoint_uses_highest_numeric_step(tmp_path) -> None:
    for name in ("checkpoint-2", "checkpoint-9", "checkpoint-10", "checkpoint-tmp"):
        (tmp_path / name).mkdir()
    (tmp_path / "checkpoint-99").write_text("not a directory", encoding="utf-8")
    (tmp_path / "other").mkdir()

    assert find_latest_checkpoint(tmp_path) == tmp_path / "checkpoint-10"
    assert find_latest_checkpoint(tmp_path / "missing") is None
    empty = tmp_path / "empty"
    empty.mkdir()
    assert find_latest_checkpoint(empty) is None


def test_ensure_llama_control_tokens_marks_legacy_eos_once() -> None:
    tokenizer = FakeControlTokenizer({"</s>": 2, "<unk>": 3})
    ensure_llama_control_tokens(tokenizer)
    ensure_llama_control_tokens(tokenizer)
    assert tokenizer.added == [{"additional_special_tokens": ["</s>"]}]
    assert "</s>" in tokenizer.all_special_tokens


def test_ensure_llama_control_tokens_skips_when_already_special_or_missing() -> None:
    already_special = FakeControlTokenizer({"</s>": 2}, specials=["</s>"])
    ensure_llama_control_tokens(already_special)
    assert already_special.added == []

    absent = FakeControlTokenizer({"<unk>": 3})
    ensure_llama_control_tokens(absent)
    assert absent.added == []


def test_requirements_pins_are_exact() -> None:
    requirements = (REMOTE_DIR / "requirements.txt").read_text(encoding="utf-8")
    assert requirements == EXPECTED_REQUIREMENTS
    assert requirements.splitlines() == [
        "transformers==5.3.0",
        "datasets==4.5.0",
        "accelerate==1.13.0",
        "huggingface-hub==1.10.0",
        "safetensors==0.7.0",
        "gguf==0.19.0",
        "liger-kernel==0.8.7",
    ]


def test_llama_cpp_commit_pin_is_exact() -> None:
    commit = (REMOTE_DIR / "llama_cpp_commit.txt").read_text(
        encoding="utf-8"
    ).strip()
    assert commit == EXPECTED_COMMIT
    assert len(commit) == 40


def test_remote_source_dir_contains_payload_files() -> None:
    source = model_trainer_module.remote_source_dir()
    assert source == REMOTE_DIR
    for name in (
        "__init__.py",
        "entrypoint.py",
        "requirements.txt",
        "llama_cpp_commit.txt",
    ):
        assert (source / name).is_file(), name


def test_package_resources_expose_requirements_file() -> None:
    files = importlib.resources.files("cerberus_training.training.remote")
    assert files.joinpath("requirements.txt").is_file()
    assert files.joinpath("entrypoint.py").is_file()


def test_importing_entrypoint_does_not_import_heavy_ml_libraries() -> None:
    script = (
        "import sys\n"
        "import cerberus_training.training.remote.entrypoint\n"
        "bad = [name for name in ('torch', 'datasets', 'transformers', "
        "'huggingface_hub', 'accelerate') if name in sys.modules]\n"
        "assert not bad, bad\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_clone_llama_cpp_checks_out_pinned_commit(monkeypatch, tmp_path) -> None:
    commands: list[list[str]] = []

    def fake_run(command: list[object], cwd: Path | None = None) -> None:
        commands.append([str(part) for part in command])
        assert cwd is None

    monkeypatch.setattr(entrypoint_module, "_run_command", fake_run)
    destination = tmp_path / "llama.cpp"
    result = entrypoint_module._clone_llama_cpp(destination, EXPECTED_COMMIT)
    assert result == destination
    assert len(commands) == 2
    assert commands[0][:2] == ["git", "clone"]
    assert commands[0][2] == entrypoint_module.LLAMA_CPP_REPO_URL
    assert commands[0][3] == str(destination)
    assert commands[1] == [
        "git",
        "-C",
        str(destination),
        "checkout",
        EXPECTED_COMMIT,
    ]


def test_convert_to_f16_gguf_invokes_script_with_f16_outtype(monkeypatch, tmp_path) -> None:
    commands: list[tuple[list[str], Path | None]] = []

    def fake_run(command: list[object], cwd: Path | None = None) -> None:
        commands.append(([str(part) for part in command], cwd))

    monkeypatch.setattr(entrypoint_module, "_run_command", fake_run)
    repo_dir = tmp_path / "llama.cpp"
    model_dir = tmp_path / "model"
    output_path = tmp_path / "model-f16.gguf"

    result = entrypoint_module._convert_to_f16_gguf(
        repo_dir, model_dir, output_path
    )
    assert result == output_path
    assert len(commands) == 1
    command, cwd = commands[0]
    assert command[0] == sys.executable
    assert command[1] == str(repo_dir / "convert_hf_to_gguf.py")
    assert command[2] == str(model_dir)
    assert command[command.index("--outfile") + 1] == str(output_path)
    assert command[command.index("--outtype") + 1] == "f16"
    assert cwd == repo_dir


def test_resolve_llama_quantize_reuses_existing_repo_binary(monkeypatch, tmp_path) -> None:
    repo_dir = tmp_path / "llama.cpp"
    binary = repo_dir / "build" / "bin" / "llama-quantize"
    binary.parent.mkdir(parents=True)
    binary.write_text("binary", encoding="utf-8")

    def forbidden_run(command: list[object], cwd: Path | None = None) -> None:
        raise AssertionError(f"unexpected build command: {command}")

    monkeypatch.setattr(entrypoint_module, "_run_command", forbidden_run)
    assert entrypoint_module._resolve_llama_quantize(repo_dir) == binary


def test_resolve_llama_quantize_builds_cmake_target_when_missing(
    monkeypatch, tmp_path
) -> None:
    repo_dir = tmp_path / "llama.cpp"
    repo_dir.mkdir()
    commands: list[list[str]] = []

    def fake_run(command: list[object], cwd: Path | None = None) -> None:
        rendered = [str(part) for part in command]
        commands.append(rendered)
        assert cwd is None
        if rendered[:2] == ["cmake", "--build"]:
            binary = repo_dir / "build" / "bin" / "llama-quantize"
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_text("built", encoding="utf-8")

    monkeypatch.setattr(entrypoint_module, "_run_command", fake_run)
    monkeypatch.setattr(entrypoint_module.shutil, "which", lambda name: None)

    result = entrypoint_module._resolve_llama_quantize(repo_dir)
    assert result == repo_dir / "build" / "bin" / "llama-quantize"
    assert len(commands) == 2
    assert commands[0][0] == "cmake"
    assert "-S" in commands[0] and "-B" in commands[0]
    assert commands[1][0:3] == ["cmake", "--build", str(repo_dir / "build")]
    assert "--target" in commands[1]
    assert commands[1][commands[1].index("--target") + 1] == "llama-quantize"


def test_export_gguf_converts_quantizes_and_uploads_named_artifact(
    monkeypatch, tmp_path, caplog
) -> None:
    model_dir = tmp_path / "model"
    model_dir.mkdir()
    events: list[tuple[object, ...]] = []
    upload_calls: list[dict[str, object]] = []
    api_tokens: list[str | None] = []
    token = "hf_secret_token_remote"

    class FakeHfApi:
        def __init__(self, token: str | None = None) -> None:
            api_tokens.append(token)

        def upload_file(self, **kwargs: object) -> None:
            upload_calls.append(kwargs)
            events.append(("upload_file", kwargs["path_in_repo"]))
            assert Path(str(kwargs["path_or_fileobj"])).is_file()

    fake_hub = types.ModuleType("huggingface_hub")
    fake_hub.HfApi = FakeHfApi  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)

    def fake_clone(destination: Path, commit: str) -> Path:
        events.append(("clone", commit, destination))
        destination.mkdir(parents=True, exist_ok=True)
        return destination

    def fake_convert(repo_dir: Path, active_model_dir: Path, output_path: Path) -> Path:
        events.append(("convert", repo_dir, active_model_dir, output_path))
        output_path.write_bytes(b"f16")
        return output_path

    def fake_resolve(repo_dir: Path) -> Path:
        events.append(("resolve", str(repo_dir)))
        return Path("/opt/llama.cpp/build/bin/llama-quantize")

    def fake_run(command: list[object], cwd: Path | None = None) -> None:
        rendered = [str(part) for part in command]
        events.append(("quantize", rendered, cwd))
        Path(rendered[2]).write_bytes(b"quantized")

    monkeypatch.setattr(entrypoint_module, "_clone_llama_cpp", fake_clone)
    monkeypatch.setattr(entrypoint_module, "_convert_to_f16_gguf", fake_convert)
    monkeypatch.setattr(entrypoint_module, "_resolve_llama_quantize", fake_resolve)
    monkeypatch.setattr(entrypoint_module, "_run_command", fake_run)

    with caplog.at_level(logging.INFO):
        entrypoint_module._export_gguf(
            model_dir,
            "org/guardian-gguf",
            "Q4_K_M",
            EXPECTED_COMMIT,
            token,
            output_revision="runs/gguf-branch",
        )

    assert [event[0] for event in events] == [
        "clone",
        "convert",
        "resolve",
        "quantize",
        "upload_file",
    ]
    assert events[0][1] == EXPECTED_COMMIT
    clone_dir = events[0][2]
    assert clone_dir.name == "llama.cpp"
    assert events[1][0:3] == ("convert", clone_dir, model_dir)
    f16_path = events[1][3]
    assert f16_path.name.endswith(".gguf")
    assert events[2] == ("resolve", str(clone_dir))
    quantize_event = events[3]
    quantize_command = quantize_event[1]
    assert quantize_command[0] == str(
        Path("/opt/llama.cpp/build/bin/llama-quantize")
    )
    assert quantize_command[1] == str(f16_path)
    assert quantize_command[2].endswith("guardian-Q4_K_M.gguf")
    assert quantize_command[3] == "Q4_K_M"
    assert quantize_event[2] == clone_dir
    assert api_tokens == [token]
    assert upload_calls == [
        {
            "path_or_fileobj": upload_calls[0]["path_or_fileobj"],
            "path_in_repo": "guardian-Q4_K_M.gguf",
            "repo_id": "org/guardian-gguf",
            "repo_type": "model",
            "revision": "runs/gguf-branch",
        }
    ]
    assert upload_calls[0]["path_or_fileobj"].endswith("guardian-Q4_K_M.gguf")
    assert token not in caplog.text


def test_main_trains_saves_uploads_before_gguf_export(
    monkeypatch, tmp_path, caplog
) -> None:
    rows: list[dict[str, object]] = [
        {"messages": MESSAGES},
        {
            "messages": [
                {"role": "system", "content": "1 2"},
                {"role": "user", "content": "3 4"},
                {
                    "role": "assistant",
                    "content": "5 6 7 8 9 10 11 12 13 14",
                },
            ]
        },
    ]
    state = install_fake_ml_modules(monkeypatch, rows)
    token = "hf_live_secret_token_123"
    monkeypatch.setenv("HF_TOKEN", token)
    export_calls: list[tuple[object, ...]] = []

    def fake_export_gguf(
        model_dir: Path,
        output_repo: str,
        quant: str,
        commit: str,
        hf_token: str | None,
        output_revision: str | None = None,
    ) -> None:
        export_calls.append(
            (model_dir, output_repo, quant, commit, hf_token, output_revision)
        )
        state["event_names"].append("export_gguf")

    monkeypatch.setattr(entrypoint_module, "_export_gguf", fake_export_gguf)

    dataset_path = tmp_path / "train.jsonl"
    dataset_path.write_text("{}\n", encoding="utf-8")
    checkpoint_dir = tmp_path / "checkpoints"
    (checkpoint_dir / "checkpoint-20").mkdir(parents=True)
    (checkpoint_dir / "checkpoint-100").mkdir()
    model_dir = tmp_path / "model"

    with caplog.at_level(logging.INFO):
        main(
            [
                "--model-id",
                "org/base-model",
                "--output-repo",
                "org/output-repo",
                "--output-revision",
                "runs/test-branch",
                "--dataset-path",
                str(dataset_path),
                "--checkpoint-dir",
                str(checkpoint_dir),
                "--model-dir",
                str(model_dir),
                "--epochs",
                "2",
                "--learning-rate",
                "0.0003",
                "--batch-size",
                "8",
                "--max-seq-length",
                "10",
                "--seed",
                "7",
                "--export-gguf",
                "true",
                "--quant",
                "Q4_K_M",
            ]
        )

    tokenizer = state["tokenizer"]
    events = state["events"]
    event_names = state["event_names"]
    assert isinstance(tokenizer, ContainerTokenizer)

    assert state["load_dataset_calls"] == [
        {
            "args": ("json",),
            "kwargs": {"data_files": str(dataset_path), "split": "train"},
        }
    ]
    built_rows = state["train_dataset"].rows  # type: ignore[union-attr]
    assert built_rows == [
        {
            "input_ids": [106, 1, 2, 104, 3, 4, 109, 5, 6],
            "attention_mask": [1] * 9,
            "labels": [-100] * 7 + [5, 6],
        }
    ]
    assert tokenizer.pad_token == "</s>"
    assert state["model_calls"] == [
        {
            "args": ("org/base-model",),
            "kwargs": {"torch_dtype": "BF16", "token": token},
        }
    ]
    assert state["training_args"] == [
        {
            "output_dir": str(checkpoint_dir),
            "num_train_epochs": 2,
            "per_device_train_batch_size": 8,
            "gradient_accumulation_steps": 1,
            "learning_rate": 0.0003,
            "bf16": True,
            "logging_steps": 10,
            "save_strategy": "steps",
            "save_steps": 1000,
            "save_total_limit": 2,
            "train_sampling_strategy": "group_by_length",
            "report_to": [],
            "remove_unused_columns": False,
            "use_liger_kernel": True,
            "gradient_checkpointing": False,
            "dataloader_num_workers": 2,
            "optim": "adamw_torch_fused",
            "seed": 7,
        }
    ]
    assert state["collators"] == [
        {
            "tokenizer": tokenizer,
            "padding": True,
            "label_pad_token_id": -100,
        }
    ]
    trainer_kwargs = state["trainers"][0]
    assert trainer_kwargs["args"].kwargs == state["training_args"][0]
    assert trainer_kwargs["train_dataset"] is state["train_dataset"]
    assert trainer_kwargs["data_collator"].kwargs == state["collators"][0]
    assert "eval_dataset" not in trainer_kwargs
    assert "validation_dataset" not in trainer_kwargs

    train_events = [
        event["kwargs"]
        for event in events
        if event["event"] == "trainer_train"
    ]
    assert train_events == [
        {"resume_from_checkpoint": str(checkpoint_dir / "checkpoint-100")}
    ]
    save_events = [
        event for event in events if event["event"] == "trainer_save_model"
    ]
    assert save_events == [
        {"event": "trainer_save_model", "path": str(model_dir)}
    ]
    assert tokenizer.added_special_tokens == [
        {"additional_special_tokens": ["</s>"]}
    ]
    assert tokenizer.saved_dirs == [str(model_dir)]
    assert model_dir.is_dir()

    assert state["hf_api_inits"] == [token]
    create_repo_events = [
        event["kwargs"] for event in events if event["event"] == "create_repo"
    ]
    assert create_repo_events == [
        {"repo_id": "org/output-repo", "repo_type": "model", "exist_ok": True}
    ]
    create_branch_events = [
        event["kwargs"] for event in events if event["event"] == "create_branch"
    ]
    assert create_branch_events == [
        {
            "repo_id": "org/output-repo",
            "branch": "runs/test-branch",
            "repo_type": "model",
            "exist_ok": False,
        }
    ]
    upload_events = [
        event["kwargs"] for event in events if event["event"] == "upload_folder"
    ]
    assert upload_events == [
        {
            "folder_path": str(model_dir),
            "repo_id": "org/output-repo",
            "repo_type": "model",
            "revision": "runs/test-branch",
            "delete_patterns": ["*.gguf"],
        }
    ]
    assert export_calls == [
        (
            model_dir,
            "org/output-repo",
            "Q4_K_M",
            EXPECTED_COMMIT,
            token,
            "runs/test-branch",
        )
    ]
    assert (
        event_names.index("trainer_save_model")
        < event_names.index("add_special_tokens")
        < event_names.index("tokenizer_save")
        < event_names.index("create_repo")
        < event_names.index("create_branch")
        < event_names.index("upload_folder")
        < event_names.index("export_gguf")
    )
    assert "2" in caplog.text and "1" in caplog.text
    assert "dropped 1" in caplog.text.lower()
    assert "train_loss" in caplog.text
    assert token not in caplog.text


def test_main_completion_only_false_skips_gguf_and_resume_without_checkpoint(
    monkeypatch, tmp_path
) -> None:
    rows = [{"messages": MESSAGES}]
    state = install_fake_ml_modules(monkeypatch, rows)
    monkeypatch.delenv("HF_TOKEN", raising=False)

    def forbidden_export(*args: object, **kwargs: object) -> None:
        raise AssertionError("GGUF export must not run when disabled")

    monkeypatch.setattr(entrypoint_module, "_export_gguf", forbidden_export)
    dataset_path = tmp_path / "train.jsonl"
    dataset_path.write_text("{}\n", encoding="utf-8")
    checkpoint_dir = tmp_path / "checkpoints"
    model_dir = tmp_path / "model"

    main(
        [
            "--model-id",
            "org/base-model",
            "--output-repo",
            "org/output-repo",
            "--dataset-path",
            str(dataset_path),
            "--checkpoint-dir",
            str(checkpoint_dir),
            "--model-dir",
            str(model_dir),
            "--completion-only",
            "false",
        ]
    )

    tokenizer = state["tokenizer"]
    assert isinstance(tokenizer, ContainerTokenizer)
    built_rows = state["train_dataset"].rows  # type: ignore[union-attr]
    assert built_rows[0]["labels"] == built_rows[0]["input_ids"]
    assert all(
        add_generation_prompt is False
        for _, add_generation_prompt in tokenizer.template_calls
    )
    assert state["hf_api_inits"] == [None]
    train_events = [
        event["kwargs"]
        for event in state["events"]
        if event["event"] == "trainer_train"
    ]
    assert train_events == [{"resume_from_checkpoint": None}]
    assert not any(
        event["event"] == "upload_file" for event in state["events"]
    )
    branch_events = [
        event["kwargs"] for event in state["events"] if event["event"] == "create_branch"
    ]
    assert len(branch_events) == 1
    auto_branch = str(branch_events[0]["branch"])
    assert auto_branch.startswith("runs/")
    assert branch_events[0]["exist_ok"] is False
    upload_events = [
        event["kwargs"] for event in state["events"] if event["event"] == "upload_folder"
    ]
    assert len(upload_events) == 1
    assert upload_events[0]["revision"] == auto_branch


def test_resolve_output_revision_requires_new_non_default_branch() -> None:
    auto = resolve_output_revision(None)
    assert auto.startswith("runs/")
    assert resolve_output_revision("/runs/exp-1/") == "runs/exp-1"
    for invalid in ("main", "MASTER", "head", "refs/heads/foo", "a/../b", "a b"):
        with pytest.raises(ValueError, match="output_revision"):
            resolve_output_revision(invalid)


def test_resolve_dataset_path_falls_back_to_single_jsonl_in_channel_dir(
    monkeypatch, tmp_path
) -> None:
    channel_dir = tmp_path / "train"
    channel_dir.mkdir()
    custom_file = channel_dir / "custom_250k.jsonl"
    custom_file.write_text('{"messages": []}\n', encoding="utf-8")
    monkeypatch.setattr(entrypoint_module, "DEFAULT_DATASET_PATH", str(channel_dir / "train.jsonl"))
    assert entrypoint_module._resolve_dataset_path(entrypoint_module.DEFAULT_DATASET_PATH) == str(custom_file)


def test_main_local_cpu_disables_liger_and_gradient_checkpointing(
    monkeypatch, tmp_path
) -> None:
    rows = [{"messages": MESSAGES}]
    state = install_fake_ml_modules(monkeypatch, rows)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.setenv("GUARDIAN_TRAIN_CPU", "true")
    monkeypatch.setenv("GUARDIAN_SKIP_HF_UPLOAD", "true")
    dataset_path = tmp_path / "train.jsonl"
    dataset_path.write_text("{}\n", encoding="utf-8")

    main(
        [
            "--model-id",
            "org/base-model",
            "--output-repo",
            "org/output-repo",
            "--dataset-path",
            str(dataset_path),
            "--checkpoint-dir",
            str(tmp_path / "checkpoints"),
            "--model-dir",
            str(tmp_path / "model"),
            "--use-liger-kernel",
            "true",
            "--gradient-checkpointing",
            "true",
        ]
    )

    training_args = state["training_args"][0]
    assert training_args["bf16"] is False
    assert training_args["use_liger_kernel"] is False
    assert training_args["gradient_checkpointing"] is False
    assert training_args["dataloader_num_workers"] == 0
    assert training_args["optim"] == "adamw_torch"


def test_encode_batch_filters_empty_and_overlong_rows() -> None:
    tokenizer = FakeChatTokenizer()
    batch = {
        "messages": [
            MESSAGES,
            [],
            None,
            [
                {"role": "system", "content": "1 2"},
                {"role": "user", "content": "3 4"},
                {"role": "assistant", "content": "5 6 7 8 9 10 11 12 13 14"},
            ],
        ]
    }
    encoded = encode_batch(
        batch,
        tokenizer=tokenizer,
        max_seq_length=10,
        completion_only=True,
    )
    assert encoded == {
        "input_ids": [[106, 1, 2, 104, 3, 4, 109, 5, 6]],
        "attention_mask": [[1] * 9],
        "labels": [[-100] * 7 + [5, 6]],
    }


def test_main_uses_arrow_map_without_from_list_for_dataset_objects(
    monkeypatch, tmp_path, caplog
) -> None:
    class FakeArrowDataset:
        def __init__(
            self,
            rows: list[dict[str, object]],
            columns: list[str] | None = None,
        ) -> None:
            self._rows = list(rows)
            self.column_names = (
                list(columns)
                if columns is not None
                else (list(rows[0].keys()) if rows else ["messages"])
            )
            self.map_calls: list[dict[str, object]] = []

        def __len__(self) -> int:
            return len(self._rows)

        def map(self, fn, **kwargs: object) -> Self:
            self.map_calls.append({"fn": fn, "kwargs": kwargs})
            fn_kwargs = dict(kwargs.get("fn_kwargs") or {})
            batch_input = {
                col: [row.get(col) for row in self._rows]
                for col in self.column_names
            }
            mapped = fn(batch_input, **fn_kwargs)
            keys = list(mapped.keys())
            out_rows = [
                {key: mapped[key][idx] for key in keys}
                for idx in range(len(mapped[keys[0]])) if keys
            ] if keys else []
            return FakeArrowDataset(out_rows, columns=keys)

    overlong_row = {
        "messages": [
            {"role": "system", "content": "1 2"},
            {"role": "user", "content": "3 4"},
            {"role": "assistant", "content": "5 6 7 8 9 10 11 12 13 14"},
        ]
    }
    raw_rows = [{"messages": MESSAGES}] * 1999 + [overlong_row]
    arrow_raw = FakeArrowDataset(raw_rows)
    state = install_fake_ml_modules(monkeypatch, raw_rows)

    def fake_arrow_load_dataset(*args: object, **kwargs: object) -> FakeArrowDataset:
        state["load_dataset_calls"].append({"args": args, "kwargs": kwargs})
        return arrow_raw

    def forbid_from_list(cls, rows: object) -> object:
        raise AssertionError("Arrow datasets must stream via .map, not Dataset.from_list")

    monkeypatch.setattr(sys.modules["datasets"], "load_dataset", fake_arrow_load_dataset)
    monkeypatch.setattr(
        sys.modules["datasets"].Dataset,
        "from_list",
        classmethod(forbid_from_list),
    )
    monkeypatch.setattr(entrypoint_module.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(entrypoint_module, "_export_gguf", lambda *a, **k: None)

    dataset_path = tmp_path / "train.jsonl"
    dataset_path.write_text("{}\n", encoding="utf-8")

    with caplog.at_level(logging.INFO):
        main(
            [
                "--model-id",
                "org/base-model",
                "--output-repo",
                "org/output-repo",
                "--output-revision",
                "runs/test-branch",
                "--dataset-path",
                str(dataset_path),
                "--checkpoint-dir",
                str(tmp_path / "checkpoints"),
                "--model-dir",
                str(tmp_path / "model"),
                "--max-seq-length",
                "10",
            ]
        )

    assert len(arrow_raw.map_calls) == 1
    map_kwargs = arrow_raw.map_calls[0]["kwargs"]
    assert map_kwargs["batched"] is True
    assert map_kwargs["batch_size"] == 1000
    assert map_kwargs["writer_batch_size"] == 1000
    assert map_kwargs["remove_columns"] == ["messages"]
    assert map_kwargs["num_proc"] == 4
    trainer_dataset = state["trainers"][0]["train_dataset"]
    assert len(trainer_dataset) == 1999
    assert "dropped 1" in caplog.text.lower()


def test_main_arrow_map_raises_when_all_rows_filtered(
    monkeypatch, tmp_path
) -> None:
    class FakeLenArrowDataset:
        column_names = ["messages"]

        def __init__(self, count: int) -> None:
            self._count = count

        def __len__(self) -> int:
            return self._count

        def map(self, fn, **kwargs: object) -> Self:
            del fn, kwargs
            return FakeLenArrowDataset(0)

    state = install_fake_ml_modules(monkeypatch, [])
    monkeypatch.setattr(
        sys.modules["datasets"],
        "load_dataset",
        lambda *a, **k: FakeLenArrowDataset(1),
    )
    dataset_path = tmp_path / "train.jsonl"
    dataset_path.write_text("{}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="no training examples fit within max_seq_length=10"):
        main(
            [
                "--model-id",
                "org/base-model",
                "--output-repo",
                "org/output-repo",
                "--output-revision",
                "runs/test-branch",
                "--dataset-path",
                str(dataset_path),
                "--checkpoint-dir",
                str(tmp_path / "checkpoints"),
                "--model-dir",
                str(tmp_path / "model"),
                "--max-seq-length",
                "10",
            ]
        )
    assert state["trainers"] == []
