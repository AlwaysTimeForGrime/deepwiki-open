from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

pytest.importorskip("winreg", reason="repo_doctor is Windows-specific")

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "repo_doctor.py"
SPEC = importlib.util.spec_from_file_location("repo_doctor_under_test", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
repo_doctor = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = repo_doctor
SPEC.loader.exec_module(repo_doctor)


def result(name: str, status: str) -> object:
    return repo_doctor.CheckResult(name, status, "actual", "expected", "detail")


def test_git_status_latency_reports_three_sample_median(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter([0.0, 0.010, 0.020, 0.040, 0.050, 0.150])
    calls: list[list[str]] = []
    monkeypatch.setattr(repo_doctor.time, "perf_counter", lambda: next(ticks))
    monkeypatch.setattr(
        repo_doctor,
        "run_cmd",
        lambda args, timeout: calls.append(args) or (0, ""),
    )

    check = repo_doctor.check_git_status_latency(Path("repo"), warn_ms=50.0)

    assert check.status == "PASS"
    assert check.actual == "median 20.0 ms; samples [10.0, 20.0, 100.0]"
    assert len(calls) == 3


def test_git_status_latency_warns_when_a_sample_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticks = iter([0.0, 0.010])
    monkeypatch.setattr(repo_doctor.time, "perf_counter", lambda: next(ticks))
    monkeypatch.setattr(repo_doctor, "run_cmd", lambda *_args, **_kwargs: (128, "fatal"))

    check = repo_doctor.check_git_status_latency(Path("repo"))

    assert check.status == "WARN"
    assert "sample 1: rc=128" in check.actual


def test_policy_registry_unknown_is_not_a_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(repo_doctor, "read_reg_dword", lambda *_args: None)

    check = repo_doctor.check_policy_ntfs_overrides()

    assert check.status == "INFO"
    assert check.actual == "missing or unreadable"


def test_warnings_only_filters_info_and_main_runs_git_check(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(repo_doctor.sys, "argv", ["repo_doctor.py", "--warnings-only"])
    monkeypatch.setattr(repo_doctor, "check_long_paths", lambda: result("long", "INFO"))
    monkeypatch.setattr(repo_doctor, "check_last_access", lambda: result("access", "PASS"))
    monkeypatch.setattr(repo_doctor, "check_symlink_eval", lambda: result("symlink", "PASS"))
    defender_called: list[bool] = []
    monkeypatch.setattr(
        repo_doctor,
        "check_defender_status",
        lambda: defender_called.append(True) or result("defender", "INFO"),
    )
    monkeypatch.setattr(repo_doctor, "check_env_vars", lambda: [result("env", "INFO")])
    monkeypatch.setattr(
        repo_doctor, "check_git_minimum_version", lambda: result("git.version", "INFO")
    )
    monkeypatch.setattr(
        repo_doctor, "check_worktree_storage", lambda _root: result("storage", "INFO")
    )
    monkeypatch.setattr(
        repo_doctor, "check_git_feature_state", lambda _root: result("features", "INFO")
    )
    monkeypatch.setattr(
        repo_doctor,
        "check_origin_probe",
        lambda *_args, **_kwargs: result("origin", "INFO"),
    )
    monkeypatch.setattr(
        repo_doctor, "check_subprocess_hygiene", lambda: result("process", "INFO")
    )
    monkeypatch.setattr(repo_doctor, "check_tool_resolution", list)
    monkeypatch.setattr(repo_doctor, "check_git_configs", lambda _root: [])
    monkeypatch.setattr(repo_doctor, "check_tools", lambda _tools: [])
    monkeypatch.setattr(repo_doctor, "check_windows_sku", lambda: result("sku", "PASS"))
    monkeypatch.setattr(repo_doctor, "check_policy_ntfs_overrides", lambda: result("policy", "INFO"))
    monkeypatch.setattr(repo_doctor, "check_symlink_priv", lambda: result("priv", "WARN"))
    git_roots: list[Path] = []
    monkeypatch.setattr(
        repo_doctor,
        "check_git_status_latency",
        lambda root: git_roots.append(root) or result("git", "PASS"),
    )

    assert repo_doctor.main() == 1
    output = capsys.readouterr().out
    assert "[INFO]" not in output
    assert "[WARN]" in output
    assert git_roots == [Path.cwd()]
    assert defender_called == [True]


def test_run_cmd_reports_other_os_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny_execution(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(repo_doctor.subprocess, "run", deny_execution)

    rc, detail = repo_doctor.run_cmd(["blocked"])

    assert rc == 126
    assert "denied" in detail


def test_git_config_diagnostic_reports_effective_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    values = {
        "core.longpaths": "true",
        "core.fscache": "true",
        "core.fsmonitor": "true",
        "diff.algorithm": "histogram",
    }
    queried: list[str] = []

    def get_config(args: list[str], timeout: float = 3.0) -> tuple[int, str]:
        assert args[4:6] == ["--show-scope", "--get"]
        key = args[-1]
        queried.append(key)
        return 0, f"global\t{values[key]}"

    monkeypatch.setattr(repo_doctor, "run_cmd", get_config)

    checks = repo_doctor.check_git_configs(Path("repo"))
    by_name = {check.name: check for check in checks}

    assert queried == list(values)
    assert by_name["git.core.longpaths"].actual == "true"
    assert "global scope" in by_name["git.core.longpaths"].detail


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("git version 2.55.0.windows.1", "meets_minimum=True"),
        ("git version 2.54.9.windows.1", "meets_minimum=False"),
        ("unexpected version text", "unknown"),
    ],
)
def test_git_minimum_version_is_informational(
    monkeypatch: pytest.MonkeyPatch, output: str, expected: str
) -> None:
    monkeypatch.setattr(repo_doctor, "run_cmd", lambda *_args, **_kwargs: (0, output))

    check = repo_doctor.check_git_minimum_version()

    assert check.status == "INFO"
    assert expected in check.actual


def test_tool_resolution_reports_versions_and_shadow_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    selected = r"C:\tools\git.exe"
    monkeypatch.setattr(
        repo_doctor.shutil,
        "which",
        lambda name: selected if name == "git" else None,
    )

    def run(args: list[str], **_kwargs: object) -> tuple[int, str]:
        if args[0] == "where.exe" and args[1] == "git":
            return 0, selected + "\r\n" + r"C:\old\git.exe"
        if args[0] == selected:
            return 0, "git version 2.55.0.windows.1"
        return 1, ""

    monkeypatch.setattr(repo_doctor, "run_cmd", run)

    checks = repo_doctor.check_tool_resolution()
    git = next(check for check in checks if check.name == "tool_resolution.git")

    assert all(check.status == "INFO" for check in checks)
    assert "version=git version 2.55.0.windows.1" in git.actual
    assert r"C:\old\git.exe" in git.actual


def test_worktree_storage_reports_context_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(
        repo_doctor, "get_volume_details", lambda _root: ("fixed", "NTFS")
    )
    monkeypatch.setattr(
        repo_doctor.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=10 * 1024**3),
    )
    monkeypatch.setattr(repo_doctor, "is_cloud_synced_path", lambda _path: False)

    check = repo_doctor.check_worktree_storage(Path("repo"))

    assert check.status == "INFO"
    assert "filesystem=NTFS" in check.actual
    assert "free=10.0 GiB" in check.actual
    assert "cloud_sync=False" in check.actual


@pytest.mark.parametrize(
    ("daemon_rc", "expected_daemon"),
    [(0, "running"), (1, "not running")],
)
def test_git_feature_state_reports_daemon_without_starting(
    monkeypatch: pytest.MonkeyPatch, daemon_rc: int, expected_daemon: str
) -> None:
    calls: list[list[str]] = []

    def run(args: list[str], **_kwargs: object) -> tuple[int, str]:
        calls.append(args)
        if args[-1] == "status":
            return daemon_rc, ""
        return 0, f"local\t{args[-1] == 'core.fsmonitor'}"

    monkeypatch.setattr(repo_doctor, "run_cmd", run)

    check = repo_doctor.check_git_feature_state(Path("repo"))

    assert check.status == "INFO"
    assert f"fsmonitor_daemon={expected_daemon}" in check.actual
    assert "core.untrackedCache=False" in check.actual
    assert calls[-1][-2:] == ["fsmonitor--daemon", "status"]


def test_origin_probe_is_opt_in_and_noninteractive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[list[str], dict[str, object]]] = []

    def run(args: list[str], **kwargs: object) -> tuple[int, str]:
        calls.append((args, kwargs))
        return 0, "a1\trefs/heads/main\nb2\trefs/heads/dev\n"

    monkeypatch.setattr(repo_doctor, "run_cmd", run)

    skipped = repo_doctor.check_origin_probe(Path("repo"), enabled=False)
    completed = repo_doctor.check_origin_probe(Path("repo"), enabled=True)

    assert skipped.status == "INFO"
    assert skipped.actual == "not run"
    assert completed.status == "INFO"
    assert "heads=2" in completed.actual
    assert calls[0][0][-2:] == ["--heads", "origin"]
    assert calls[0][1]["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert calls[0][1]["env"]["GCM_INTERACTIVE"] == "never"


def test_subprocess_hygiene_never_prints_command_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GIT_PAGER", "pager --token secret-value")
    monkeypatch.setenv("EDITOR", "editor --token another-secret")

    check = repo_doctor.check_subprocess_hygiene()

    assert check.status == "INFO"
    assert "pager=set" in check.actual
    assert "editor=set" in check.actual
    assert "secret-value" not in check.actual
    assert "another-secret" not in check.actual


@pytest.mark.parametrize(
    ("state", "expected_scan"),
    [
        (
            {
                "AMServiceEnabled": True,
                "AntivirusEnabled": True,
                "RealTimeProtectionEnabled": True,
                "OnAccessProtectionEnabled": True,
                "AMRunningMode": "Normal",
            },
            "enabled",
        ),
        (
            {
                "AMServiceEnabled": False,
                "AntivirusEnabled": False,
                "RealTimeProtectionEnabled": False,
                "OnAccessProtectionEnabled": False,
                "AMRunningMode": "Normal",
            },
            "disabled",
        ),
        (
            {
                "AMServiceEnabled": True,
                "AntivirusEnabled": True,
                "RealTimeProtectionEnabled": True,
                "OnAccessProtectionEnabled": False,
                "AMRunningMode": "Normal",
            },
            "disabled",
        ),
        (
            {
                "AMServiceEnabled": True,
                "AntivirusEnabled": False,
                "RealTimeProtectionEnabled": False,
                "OnAccessProtectionEnabled": False,
                "AMRunningMode": "Passive",
            },
            "disabled",
        ),
    ],
)
def test_defender_status_reports_effective_scanning_as_info(
    monkeypatch: pytest.MonkeyPatch,
    state: dict[str, object],
    expected_scan: str,
) -> None:
    import json

    monkeypatch.setattr(
        repo_doctor, "run_cmd", lambda *_args, **_kwargs: (0, json.dumps(state))
    )

    check = repo_doctor.check_defender_status()

    assert check.status == "INFO"
    assert f"EffectiveRealTimeScanning={expected_scan}" in check.actual



def test_defender_status_is_read_only_and_handles_missing_cmdlet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(
        repo_doctor,
        "run_cmd",
        lambda args, **_kwargs: calls.append(args) or (127, "not found"),
    )

    check = repo_doctor.check_defender_status()

    assert check.status == "INFO"
    assert "Get-MpComputerStatus" in calls[0][-1]
    assert "OnAccessProtectionEnabled" in calls[0][-1]
    assert "Set-MpPreference" not in calls[0][-1]
    assert "-NonInteractive" in calls[0]
