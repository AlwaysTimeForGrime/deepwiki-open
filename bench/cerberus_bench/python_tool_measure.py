"""Process-state cold and warm measurements for the Python comparison.

Cold starts do not flush the operating system's filesystem cache. Memory values
are sampled lower bounds, not exact simultaneous peaks.
"""

from __future__ import annotations

import json
import os
import queue
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

INTERVAL_SECONDS = 0.01
try:
    import psutil
except ImportError:
    psutil = None


class _Sampler:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._sample, daemon=True)
        # pyrefly: ignore[implicit-any-attribute]
        self.maximum = None
        self.peaks: dict[int, int] = {}
        self.errors: set[str] = set()
        self.count = 0

    def start(self) -> None:
        self.thread.start()

    def _sample(self) -> None:
        while not self.stop_event.is_set():
            try:
                # pyrefly: ignore[missing-attribute]
                root = psutil.Process(self.pid)
                processes = [root, *root.children(recursive=True)]
                total = 0
                for process in processes:
                    try:
                        info = process.memory_info()
                        total += info.rss
                        peak = getattr(info, "peak_wset", None)
                        if peak is not None:
                            self.peaks[process.pid] = max(
                                self.peaks.get(process.pid, 0), peak
                            )
                    # pyrefly: ignore[missing-attribute]
                    except psutil.NoSuchProcess:
                        continue
                    # pyrefly: ignore[missing-attribute]
                    except (psutil.AccessDenied, OSError) as exc:
                        self.errors.add(f"pid {process.pid}: {exc}")
                self.maximum = max(self.maximum or 0, total)
                self.count += 1
            # pyrefly: ignore[missing-attribute]
            except psutil.NoSuchProcess:
                break
            # pyrefly: ignore[missing-attribute]
            except (psutil.AccessDenied, OSError) as exc:
                self.errors.add(str(exc))
            self.stop_event.wait(INTERVAL_SECONDS)

    def finish(self) -> dict[str, Any]:
        self.stop_event.set()
        self.thread.join()
        return {
            "status": "available" if self.count and not self.errors else "unavailable",
            "sampled_peak_tree_working_set_bytes": self.maximum,
            "process_peak_working_set_bytes": self.peaks,
            "sample_count": self.count,
            "interval_seconds": INTERVAL_SECONDS,
            "limitation": "10 ms sampled simultaneous working set is a lower bound; OS peaks are per process, not simultaneous",
            "errors": sorted(self.errors)
            or ([] if self.count else ["no process memory samples obtained"]),
        }


def _unavailable_memory(error: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "sampled_peak_tree_working_set_bytes": None,
        "process_peak_working_set_bytes": {},
        "sample_count": 0,
        "interval_seconds": INTERVAL_SECONDS,
        "limitation": "10 ms sampled simultaneous working set is a lower bound; OS peaks are per process, not simultaneous",
        "errors": [error],
    }


class _Memory:
    def __init__(self, pid: int, tooling_python: str | Path | None) -> None:
        # pyrefly: ignore[implicit-any-attribute]
        self.sampler = None
        # pyrefly: ignore[implicit-any-attribute]
        self.helper = None
        # pyrefly: ignore[implicit-any-attribute]
        self.error = None
        if psutil is not None:
            self.sampler = _Sampler(pid)
            self.sampler.start()
        elif tooling_python:
            try:
                env = os.environ.copy()
                env.pop("PYTHONPATH", None)
                env["PYTHONNOUSERSITE"] = "1"
                self.helper = subprocess.Popen(
                    [
                        str(tooling_python),
                        str(Path(__file__).resolve()),
                        "--sampler",
                        str(pid),
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                )
                # pyrefly: ignore[missing-attribute]
                ready = self.helper.stdout.readline()
                if ready.strip() != "ready":
                    _, err = self.helper.communicate(timeout=5)
                    self.error = f"memory sampler helper failed: {err or ready}"
                    # pyrefly: ignore[implicit-any-attribute]
                    self.helper = None
            except (OSError, subprocess.SubprocessError) as exc:
                self.error = f"memory sampler helper failed: {exc}"
                if self.helper:
                    self.helper.kill()
                    self.helper.communicate()
                    # pyrefly: ignore[implicit-any-attribute]
                    self.helper = None
        else:
            self.error = "psutil unavailable and no tooling interpreter supplied"

    def finish(self) -> dict[str, Any]:
        if self.sampler:
            return self.sampler.finish()
        if self.helper:
            try:
                # pyrefly: ignore[missing-attribute]
                self.helper.stdin.write("stop\n")
                # pyrefly: ignore[missing-attribute]
                self.helper.stdin.flush()
                # pyrefly: ignore[missing-attribute]
                line = self.helper.stdout.readline()
                # pyrefly: ignore[missing-attribute]
                err = self.helper.stderr.read()
                self.helper.wait(timeout=5)
                if self.helper.returncode:
                    return _unavailable_memory(f"memory sampler helper failed: {err}")
                return json.loads(line)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                self.helper.kill()
                self.helper.communicate()
                return _unavailable_memory(f"memory sampler helper failed: {exc}")
        return _unavailable_memory(self.error or "memory sampler unavailable")


def _environment(env: dict[str, str] | None) -> dict[str, str]:
    result = dict(os.environ if env is None else env)
    result.pop("PYTHONPATH", None)
    result["PYTHONNOUSERSITE"] = "1"
    return result


def _summary(samples: list[dict[str, Any]]) -> dict[str, Any]:
    elapsed = [s["elapsed_seconds"] for s in samples if s.get("status") == "available"]
    return {
        "status": "available" if len(elapsed) == len(samples) else "incomplete",
        "samples": samples,
        "median_elapsed_seconds": statistics.median(elapsed) if elapsed else None,
    }


def _cold(
    argv: list[str],
    cwd: Path,
    env: dict[str, str],
    tooling_python: str | Path | None,
    timeout: float,
    input_text: str | None = None,
) -> dict[str, Any]:
    start = time.perf_counter()
    try:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError as exc:
        return {
            "status": "unavailable",
            "elapsed_seconds": time.perf_counter() - start,
            "stdout": "",
            "stderr": "",
            "returncode": None,
            "error": str(exc),
            "memory": _unavailable_memory(str(exc)),
        }
    memory = _Memory(process.pid, tooling_python)
    try:
        stdout, stderr = process.communicate(input=input_text, timeout=timeout)
        error = None
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate()
        error = f"timed out after {timeout} seconds"
    elapsed = time.perf_counter() - start
    measured = memory.finish()
    if process.returncode and not error:
        error = f"exit code {process.returncode}"
    return {
        "status": "error" if error else "available",
        "elapsed_seconds": elapsed,
        "stdout": stdout,
        "stderr": stderr,
        "returncode": process.returncode,
        "error": error,
        "memory": measured,
    }


def measure_command(
    argv: list[str],
    cwd: str | Path,
    *,
    env: dict[str, str] | None = None,
    tooling_python: str | Path | None = None,
    timeout: float = 60,
    samples: int = 5,
) -> dict[str, Any]:
    """Measure fresh CLI processes; warm is unsupported without a persistent API."""
    if samples < 1:
        raise ValueError("samples must be positive")
    environment = _environment(env)
    cold = [
        _cold(argv, Path(cwd), environment, tooling_python, timeout)
        for _ in range(samples)
    ]
    return {
        "command": list(argv),
        "cwd": str(cwd),
        "cold": _summary(cold),
        "warm": {
            "status": "unsupported",
            "reason": "no persistent query API",
            "samples": [],
            "median_elapsed_seconds": None,
        },
        "cold_definition": "fresh process and in-process state; filesystem cache not flushed",
    }


# pyrefly: ignore[implicit-any-type-argument]
def _reader(stream: Any, destination: queue.Queue) -> None:
    try:
        for line in stream:
            destination.put(line)
    finally:
        destination.put(None)


def _application_error(response: Any) -> str | None:
    if isinstance(response, dict):
        detail = response.get("error")
        if detail:
            return str(detail)
        if response.get("ok") is False or response.get("success") is False:
            return str(response.get("message") or "application reported failure")
        status = response.get("status")
        if isinstance(status, str) and status.lower() not in {
            "ok",
            "success",
            "available",
            "complete",
            "completed",
        }:
            return f"application status {status}"
        for value in response.values():
            error = _application_error(value)
            if error:
                return error
    elif isinstance(response, list):
        for value in response:
            error = _application_error(value)
            if error:
                return error
    return None


def measure_jsonl(
    argv: list[str],
    cwd: str | Path,
    request: Any,
    *,
    env: dict[str, str] | None = None,
    tooling_python: str | Path | None = None,
    timeout: float = 60,
    samples: int = 5,
) -> dict[str, Any]:
    """Measure fresh JSONL clients and repeated requests in one primed client.

    A request sequence is sent in full to each cold client and to the warm
    client's unmeasured priming phase; the last request is measured repeatedly.
    """
    if samples < 1:
        raise ValueError("samples must be positive")
    requests = list(request) if isinstance(request, (list, tuple)) else [request]
    if not requests:
        raise ValueError("at least one request is required")
    environment = _environment(env)
    cold_input = "".join(
        json.dumps(item, ensure_ascii=False) + "\n" for item in requests
    )
    cold = [
        _cold(argv, Path(cwd), environment, tooling_python, timeout, cold_input)
        for _ in range(samples)
    ]
    for sample in cold:
        if sample["status"] == "available":
            try:
                lines = sample["stdout"].splitlines()
                if len(lines) != len(requests):
                    raise ValueError(f"expected {len(requests)} JSONL responses")
                sample["responses"] = [json.loads(line) for line in lines]
                sample["response"] = sample["responses"][-1]
                failures = [
                    _application_error(response) for response in sample["responses"]
                ]
                failure = next((item for item in failures if item), None)
                if failure:
                    sample.update(status="error", error=failure)
            except ValueError as exc:
                sample.update(status="error", error=f"invalid JSONL response: {exc}")
    warm: list[dict[str, Any]] = []
    prime_responses: list[dict[str, Any]] = []
    stderr_lines: list[str] = []
    process = None
    stderr_thread = None
    try:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        # pyrefly: ignore[implicit-any-type-argument]
        responses: queue.Queue = queue.Queue()
        threading.Thread(
            target=_reader, args=(process.stdout, responses), daemon=True
        ).start()
        stderr_thread = threading.Thread(
            # pyrefly: ignore[bad-argument-type]
            target=lambda: stderr_lines.extend(process.stderr), daemon=True
        )
        stderr_thread.start()

        def exchange(item: Any, measured: bool) -> dict[str, Any]:
            memory = _Memory(process.pid, tooling_python) if measured else None
            start = time.perf_counter()
            raw = ""
            response = None
            error = None
            try:
                # pyrefly: ignore[missing-attribute]
                process.stdin.write(json.dumps(item, ensure_ascii=False) + "\n")
                # pyrefly: ignore[missing-attribute]
                process.stdin.flush()
                raw = responses.get(timeout=timeout)
                if raw is None:
                    raise EOFError("client closed stdout before responding")
                response = json.loads(raw)
                application_error = _application_error(response)
                if application_error:
                    error = application_error
            except (OSError, ValueError, EOFError, queue.Empty) as exc:
                error = (
                    f"invalid JSONL response: {exc}"
                    if isinstance(exc, ValueError)
                    else (
                        f"timed out after {timeout} seconds"
                        if isinstance(exc, queue.Empty)
                        else f"{type(exc).__name__}: {exc}"
                    )
                )
            elapsed = time.perf_counter() - start
            return {
                "status": "error" if error else "available",
                "elapsed_seconds": elapsed,
                "stdout": raw or "",
                "response": response,
                "error": error,
                "memory": memory.finish() if memory else None,
            }

        for item in requests:
            prime_responses.append(exchange(item, False))
            if prime_responses[-1]["status"] != "available":
                break
        prime = {
            "status": "available"
            if len(prime_responses) == len(requests)
            and all(response["status"] == "available" for response in prime_responses)
            else "error",
            "samples": prime_responses,
            "response": prime_responses[-1]["response"] if prime_responses else None,
            "error": prime_responses[-1]["error"]
            if prime_responses and prime_responses[-1]["status"] != "available"
            else None,
        }
        if prime["status"] == "available":
            for _ in range(samples):
                sample = exchange(requests[-1], True)
                warm.append(sample)
                if sample["status"] != "available":
                    break
    except OSError as exc:
        # pyrefly: ignore[implicit-any-empty-container]
        prime = {"status": "unavailable", "error": str(exc), "samples": []}
    finally:
        if process:
            if process.stdin:
                try:
                    process.stdin.close()
                except OSError:
                    pass
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            if stderr_thread:
                stderr_thread.join(timeout=1)
    warm_summary = (
        _summary(warm)
        if len(warm) == samples
        else {
            "status": "incomplete",
            "samples": warm,
            "median_elapsed_seconds": statistics.median(
                [s["elapsed_seconds"] for s in warm if s["status"] == "available"]
            )
            if any(s["status"] == "available" for s in warm)
            else None,
        }
    )
    warm_summary.update(
        prime=prime,
        stderr="".join(stderr_lines),
        returncode=process.returncode if process else None,
    )
    return {
        "command": list(argv),
        "cwd": str(cwd),
        "cold": _summary(cold),
        "warm": warm_summary,
        "cold_definition": "fresh process and in-process state; filesystem cache not flushed",
    }


def _sampler_main() -> None:
    if psutil is None:
        raise RuntimeError("psutil unavailable in tooling interpreter")
    sampler = _Sampler(int(sys.argv[2]))
    sampler.start()
    print("ready", flush=True)
    sys.stdin.readline()
    print(json.dumps(sampler.finish()), flush=True)


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--sampler":
    _sampler_main()
