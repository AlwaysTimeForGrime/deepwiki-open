"""Manage a local llama-server process for Guardian evaluation."""

from __future__ import annotations

import contextlib
import json
import logging
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Generator, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TextIO
from urllib.parse import urlparse

import httpx

from cerberus_training.prompt import load_response_schema

LOGGER = logging.getLogger(__name__)


class ServerArgs(Protocol):
    """Settings consumed by the managed server helper."""

    base_url: str
    no_start_server: bool
    llama_server: str
    model_repo: str
    max_context: int
    temperature: float
    sampling_seed: int
    top_k: int
    top_p: float
    repeat_penalty: float
    ngl: str | None
    threads: int | None
    server_startup_timeout: float
    workers: int


@dataclass(frozen=True)
class ServerEndpoint:
    """Parsed host and port for a llama-server base URL."""

    scheme: str
    host: str
    port: int

    @property
    def root(self) -> str:
        """Return the server root URL without a trailing slash."""
        return f"{self.scheme}://{self.host}:{self.port}"


def parse_endpoint(base_url: str) -> ServerEndpoint:
    """Parse *base_url* into a server endpoint."""
    parsed = urlparse(base_url)
    # pyrefly: ignore[implicit-bool]
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"invalid base URL: {base_url}")
    # pyrefly: ignore[implicit-bool]
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return ServerEndpoint(parsed.scheme, parsed.hostname, port)


def is_local(host: str) -> bool:
    """Return True when *host* refers to the local machine."""
    return host in ("127.0.0.1", "localhost", "::1")


def is_server_ready(base_url: str, timeout: float = 1.0) -> bool:
    """Return True when llama-server's health endpoint reports ready."""
    try:
        response = httpx.get(
            f"{base_url.rstrip('/')}/health",
            timeout=timeout,
            trust_env=False,
        )
    except httpx.HTTPError:
        return False
    if response.status_code != 200:
        return False
    try:
        # pyrefly: ignore[explicit-any-use]
        status = response.json().get("status")
    except ValueError:
        return False
    # pyrefly: ignore[explicit-any-use]
    return status in ("ok", "no slot available")


def build_server_args(
    *,
    model_repo: str,
    host: str,
    port: int,
    max_context: int,
    temperature: float,
    sampling_seed: int,
    workers: int = 1,
    top_k: int = 1,
    top_p: float = 1.0,
    repeat_penalty: float = 1.0,
    ngl: str | None = None,
    threads: int | None = None,
) -> list[str]:
    """Build llama-server CLI arguments for the Guardian model."""
    schema = json.dumps(load_response_schema(), separators=(",", ":"))
    args = [
        "-hf",
        model_repo,
        "--host",
        host,
        "--port",
        str(port),
        "-c",
        str(max_context),
        "-np",
        str(max(workers, 1)),
        "--temp",
        str(temperature),
        "--seed",
        str(sampling_seed),
        "--repeat-penalty",
        str(repeat_penalty),
        "--top-k",
        str(top_k),
        "--top-p",
        str(top_p),
        "--json-schema",
        schema,
    ]
    if ngl is not None:
        # pyrefly: ignore[unnecessary-type-conversion]
        args.extend(["-ngl", str(ngl)])
    if threads is not None:
        args.extend(["-t", str(threads)])
    return args


def resolve_llama_server(command: str) -> str:
    """Resolve the llama-server executable from PATH or an explicit path."""
    resolved = shutil.which(command)
    if resolved is None:
        raise FileNotFoundError(
            f"Could not find '{command}'. Add your llama.cpp directory to PATH "
            "or pass --llama-server."
        )
    return resolved


def pump_stream(
    stream: Iterable[str],
    log_file: TextIO | None,
    on_line: Callable[[str], None] | None = None,
    forwarding: threading.Event | None = None,
) -> None:
    """Copy server output lines to the log and optionally forward them."""
    for line in stream:
        if log_file is not None:
            # pyrefly: ignore[unused-call-result]
            log_file.write(line)
            log_file.flush()
        if on_line is not None and (forwarding is None or forwarding.is_set()):
            try:
                on_line(line.rstrip("\r\n"))
            except Exception:  # noqa: BLE001  # pylint: disable=broad-exception-caught
                pass


@contextlib.contextmanager
def ensure_llama_server(
    args: ServerArgs,
    output_dir: Path | None = None,
    on_line: Callable[[str], None] | None = None,
) -> Generator[None]:
    """Reuse a running server or start a local llama-server from HF."""
    base_url = args.base_url.rstrip("/")
    endpoint = parse_endpoint(base_url)
    if is_server_ready(base_url):
        LOGGER.info("Using running llama-server at %s", base_url)
        yield
        return

    if not is_local(endpoint.host):
        raise ConnectionError(
            f"No llama-server is reachable at {base_url}; start llama-server "
            "on the remote host and pass its --base-url"
        )

    if args.no_start_server:
        raise ConnectionError(
            f"No llama-server is reachable at {base_url} (--no-start-server was set)"
        )

    executable = resolve_llama_server(args.llama_server)
    server_args = build_server_args(
        model_repo=args.model_repo,
        host=endpoint.host,
        port=endpoint.port,
        max_context=args.max_context,
        temperature=args.temperature,
        sampling_seed=args.sampling_seed,
        workers=args.workers,
        top_k=args.top_k,
        top_p=args.top_p,
        repeat_penalty=args.repeat_penalty,
        ngl=args.ngl,
        threads=args.threads,
    )

    log_path: Path | None = None
    log_file: TextIO | None = None
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        log_path = output_dir / "llama-server.log"
        log_file = log_path.open("w", encoding="utf-8", newline="\n")

    LOGGER.info(
        "Starting llama-server from %s at %s (model download/startup output follows)",
        args.model_repo,
        base_url,
    )
    process = subprocess.Popen(
        [executable, *server_args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    forwarding = threading.Event()
    forwarding.set()

    def run_pump() -> None:
        try:
            if process.stdout is not None:
                pump_stream(process.stdout, log_file, on_line, forwarding)
        finally:
            if log_file is not None:
                log_file.close()

    pump_thread = threading.Thread(target=run_pump, daemon=True)
    pump_thread.start()

    started = time.monotonic()
    deadline = started + args.server_startup_timeout
    last_report = started
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                forwarding.clear()
                pump_thread.join(timeout=2)
                detail = f"; see {log_path}" if log_path is not None else ""
                raise RuntimeError(
                    f"llama-server exited with code {process.returncode}{detail}"
                )
            if is_server_ready(base_url, timeout=0.5):
                forwarding.clear()
                LOGGER.info(
                    "llama-server is ready at %s (%.1fs)",
                    base_url,
                    time.monotonic() - started,
                )
                break
            now = time.monotonic()
            if now - last_report >= 5:
                LOGGER.info(
                    "Waiting for llama-server at %s (%.0fs elapsed)",
                    base_url,
                    now - started,
                )
                last_report = now
            time.sleep(0.5)
        else:
            forwarding.clear()
            pump_thread.join(timeout=2)
            detail = f"; see {log_path}" if log_path is not None else ""
            raise TimeoutError(
                f"llama-server did not become ready at {base_url} "
                f"after {args.server_startup_timeout:.0f}s{detail}"
            )
        yield
    finally:
        forwarding.clear()
        if process.poll() is None:
            process.terminate()
            try:
                # pyrefly: ignore[unused-call-result]
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                # pyrefly: ignore[unused-call-result]
                process.wait(timeout=5)
        pump_thread.join(timeout=2)
