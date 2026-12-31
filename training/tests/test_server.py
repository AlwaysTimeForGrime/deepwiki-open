"""Tests for local/remote llama-server lifecycle helpers."""

import io
import threading

import httpx
import pytest

from cerberus_training.server import (
    build_server_args,
    ensure_llama_server,
    is_local,
    is_server_ready,
    parse_endpoint,
    pump_stream,
)
from cerberus_training.settings import GuardianSettings


def test_parse_endpoint() -> None:
    """URL parsing extracts host and port."""
    endpoint = parse_endpoint("http://127.0.0.1:8080/v1")
    assert endpoint.host == "127.0.0.1"
    assert endpoint.port == 8080
    assert endpoint.root == "http://127.0.0.1:8080"
    assert parse_endpoint("https://example.test/v1").port == 443


def test_is_local() -> None:
    """Local hostnames are recognized."""
    assert is_local("127.0.0.1")
    assert is_local("localhost")
    assert not is_local("192.168.1.5")


def test_build_server_args() -> None:
    """Server arguments include HF repo, host/port, and JSON schema."""
    args = build_server_args(
        model_repo="Janat96/guardian-qwen-latin-q4_0.gguf:Q4_0",
        host="127.0.0.1",
        port=8080,
        max_context=2048,
        temperature=0.5,
        sampling_seed=42,
    )
    assert args[:4] == ["-hf", "Janat96/guardian-qwen-latin-q4_0.gguf:Q4_0", "--host", "127.0.0.1"]
    assert args[args.index("-np") + 1] == "1"
    assert args[args.index("--top-k") + 1] == "1"
    assert args[args.index("--top-p") + 1] == "1.0"
    assert args[args.index("--repeat-penalty") + 1] == "1.0"
    assert "-ngl" not in args
    assert "-t" not in args
    assert "--json-schema" in args
    schema = args[args.index("--json-schema") + 1]
    assert "decision" in schema


def test_build_server_args_uses_worker_slots() -> None:
    """Parallel workers require matching llama-server slots."""
    args = build_server_args(
        model_repo="example/model",
        host="127.0.0.1",
        port=8080,
        max_context=2048,
        temperature=0.5,
        sampling_seed=42,
        workers=4,
    )
    assert args[args.index("-np") + 1] == "4"


def test_build_server_args_model_configuration() -> None:
    """Sampling and runtime model options are forwarded to llama-server."""
    args = build_server_args(
        model_repo="example/model",
        host="127.0.0.1",
        port=8080,
        max_context=4096,
        temperature=0.2,
        sampling_seed=7,
        top_k=20,
        top_p=0.8,
        repeat_penalty=1.1,
        ngl="0",
        threads=8,
    )
    assert args[args.index("--top-k") + 1] == "20"
    assert args[args.index("--top-p") + 1] == "0.8"
    assert args[args.index("--repeat-penalty") + 1] == "1.1"
    assert args[args.index("-ngl") + 1] == "0"
    assert args[args.index("-t") + 1] == "8"


def test_is_server_ready_handles_connection_error(monkeypatch) -> None:
    """A refused connection means not ready."""
    def refuse(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr("cerberus_training.server.httpx.get", refuse)
    assert not is_server_ready("http://127.0.0.1:8080")


def test_is_server_ready_reads_health(monkeypatch) -> None:
    """A healthy response means ready."""
    class Response:
        status_code = 200

        def json(self) -> dict[str, str]:
            return {"status": "ok"}

    monkeypatch.setattr("cerberus_training.server.httpx.get", lambda *a, **k: Response())
    assert is_server_ready("http://127.0.0.1:8080")


def test_remote_endpoint_never_starts_process(monkeypatch, tmp_path) -> None:
    """Remote URLs fail clearly without spawning llama-server or creating logs."""
    monkeypatch.setattr("cerberus_training.server.is_server_ready", lambda *a, **k: False)
    started: list[object] = []
    monkeypatch.setattr("cerberus_training.server.subprocess.Popen", lambda *a, **k: started.append(1))
    settings = GuardianSettings(
        base_url="http://192.168.1.50:8080",
        output=tmp_path,
        _env_file=None,
    )
    with pytest.raises(ConnectionError, match="remote host"):
        with ensure_llama_server(settings, tmp_path):
            pass
    assert started == []
    assert not (tmp_path / "llama-server.log").exists()


def test_pump_stream_logs_and_forwards_only_while_forwarding() -> None:
    """Pump copies all lines to the log and forwards only while enabled."""
    log = io.StringIO()
    forwarded: list[str] = []
    forwarding = threading.Event()
    forwarding.set()
    pump_stream(io.StringIO("first\nsecond\n"), log, forwarded.append, forwarding)
    assert log.getvalue() == "first\nsecond\n"
    assert forwarded == ["first", "second"]

    forwarding.clear()
    log2 = io.StringIO()
    forwarded2: list[str] = []
    pump_stream(io.StringIO("third\n"), log2, forwarded2.append, forwarding)
    assert log2.getvalue() == "third\n"
    assert forwarded2 == []


def test_pump_stream_swallows_callback_errors() -> None:
    """A failing console callback does not stop the pump."""
    log = io.StringIO()

    def broken(_line: str) -> None:
        raise RuntimeError("console error")

    pump_stream(io.StringIO("one\ntwo\n"), log, broken)
    assert log.getvalue() == "one\ntwo\n"


def test_local_startup_failure_includes_log_path(monkeypatch, tmp_path) -> None:
    """An immediate server exit reports the local log path."""
    class FakeProcess:
        returncode = 1
        stdout = io.StringIO("")

        def poll(self) -> int:
            return 1

        def wait(self, timeout=None) -> int:
            return 1

        def terminate(self) -> None:
            pass

        def kill(self) -> None:
            pass

    monkeypatch.setattr("cerberus_training.server.is_server_ready", lambda *a, **k: False)
    monkeypatch.setattr("cerberus_training.server.resolve_llama_server", lambda command: command)
    monkeypatch.setattr("cerberus_training.server.subprocess.Popen", lambda *a, **k: FakeProcess())
    settings = GuardianSettings(
        base_url="http://127.0.0.1:8080",
        output=tmp_path,
        _env_file=None,
    )
    with pytest.raises(RuntimeError) as exc_info:
        with ensure_llama_server(settings, tmp_path):
            pass
    assert str(tmp_path / "llama-server.log") in str(exc_info.value)
