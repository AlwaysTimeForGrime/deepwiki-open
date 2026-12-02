from __future__ import annotations

import ctypes
import json
import locale
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import winreg
from dataclasses import asdict, dataclass
from pathlib import Path


def read_reg_str(hive: int, subkey: str, value_name: str) -> str | None:
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            return str(val)
    except (FileNotFoundError, OSError, TypeError, ValueError):
        return None


def check_windows_sku() -> CheckResult:
    edition = (
        read_reg_str(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion",
            "EditionID",
        )
        or "unknown"
    )
    allowed = {"Professional", "Enterprise", "Education"}
    # Also allow Enterprise/Education variants or Server if encountered
    is_supported = (
        any(edition.startswith(prefix) for prefix in allowed) or "Server" in edition
    )
    return CheckResult(
        name="os.windows_sku",
        status="PASS" if is_supported else "WARN",
        actual=edition,
        expected="Professional | Enterprise | Education",
        detail="Baseline assumes Pro, Enterprise, or Education Windows 10+ SKU.",
    )


def check_policy_ntfs_overrides() -> CheckResult:
    policy_long_paths = read_reg_dword(
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Policies\Microsoft\Windows\FileSystems",
        "LongPathsEnabled",
    )
    if policy_long_paths is None:
        return CheckResult(
            name="policy.ntfs_long_paths",
            status="INFO",
            actual="missing or unreadable",
            expected="no policy override or value 1",
            detail=(
                "The registry helper cannot distinguish an absent value from a "
                "read failure; policy state is unknown."
            ),
        )
    status = "PASS" if policy_long_paths == 1 else "WARN"
    return CheckResult(
        name="policy.ntfs_long_paths",
        status=status,
        actual=str(policy_long_paths),
        expected="1",
        detail="Group Policy sets LongPathsEnabled; overrides local FileSystem key.",
    )


def check_symlink_priv() -> CheckResult:
    dev_mode = read_reg_dword(
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock",
        "AllowDevelopmentWithoutDevLicense",
    )
    if dev_mode == 1:
        return CheckResult(
            name="auth.symlink_capability",
            status="PASS",
            actual="Developer Mode enabled (AllowDevelopmentWithoutDevLicense=1)",
            expected="Developer Mode=1 or SeCreateSymbolicLinkPrivilege Enabled",
            detail="Unprivileged symlinks are allowed via Developer Mode even when whoami /priv shows Disabled.",
        )

    rc, out = run_cmd(["whoami", "/priv"])
    enabled = rc == 0 and bool(
        re.search(r"SeCreateSymbolicLinkPrivilege\s+.*\bEnabled\b", out, re.IGNORECASE)
    )
    return CheckResult(
        name="auth.symlink_capability",
        status="PASS" if enabled else "WARN",
        actual="SeCreateSymbolicLinkPrivilege Enabled"
        if enabled
        else f"dev_mode={dev_mode}, priv_enabled={enabled}",
        expected="Developer Mode=1 or SeCreateSymbolicLinkPrivilege Enabled",
        detail="Enable Developer Mode or SeCreateSymbolicLinkPrivilege for unprivileged symlink creation.",
    )


def check_git_status_latency(
    repo_root: Path, warn_ms: float = 150.0, samples: int = 3
) -> CheckResult:
    elapsed_samples: list[float] = []
    for sample_number in range(1, samples + 1):
        t0 = time.perf_counter()
        rc, _ = run_cmd(
            ["git", "-C", str(repo_root), "status", "--porcelain"], timeout=10.0
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if rc != 0:
            return CheckResult(
                name="perf.git_status_ms",
                status="WARN",
                actual=f"sample {sample_number}: rc={rc} ({elapsed_ms:.1f} ms)",
                expected=f"all samples succeed; median <= {warn_ms:.0f} ms",
                detail="git status --porcelain failed.",
            )
        elapsed_samples.append(elapsed_ms)

    median_ms = statistics.median(elapsed_samples)
    values = ", ".join(f"{sample:.1f}" for sample in elapsed_samples)
    return CheckResult(
        name="perf.git_status_ms",
        status="PASS" if median_ms <= warn_ms else "WARN",
        actual=f"median {median_ms:.1f} ms; samples [{values}]",
        expected=f"median <= {warn_ms:.0f} ms",
        detail=f"Median of {samples} git status --porcelain runs; catches AV/ETW/hook/indexer overhead.",
    )


@dataclass
class CheckResult:
    name: str
    status: str  # "PASS" | "WARN" | "INFO"
    actual: str
    expected: str
    detail: str


def read_reg_dword(hive: int, subkey: str, value_name: str) -> int | None:
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            return int(val)
    except (FileNotFoundError, OSError, TypeError, ValueError):
        return None


def run_cmd(
    args: list[str],
    timeout: float = 3.0,
    env: dict[str, str] | None = None,
) -> tuple[int, str]:
    try:
        command_env = None
        if env is not None:
            command_env = os.environ.copy()
            command_env.update(env)
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=command_env,
        )

        out = (proc.stdout or proc.stderr or "").strip()
        return proc.returncode, out
    except FileNotFoundError:
        return 127, "not found"
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s"
    except OSError as exc:
        return 126, f"could not execute command: {exc}"


def check_long_paths() -> CheckResult:
    val = read_reg_dword(
        winreg.HKEY_LOCAL_MACHINE,
        r"SYSTEM\CurrentControlSet\Control\FileSystem",
        "LongPathsEnabled",
    )
    ok = val == 1
    return CheckResult(
        name="ntfs.long_paths_enabled",
        status="PASS" if ok else "WARN",
        actual=str(val) if val is not None else "unset",
        expected="1",
        detail="Prevents MAX_PATH (260 char) failures in deep monorepos, worktrees, and site-packages.",
    )


def check_last_access() -> CheckResult:
    val = read_reg_dword(
        winreg.HKEY_LOCAL_MACHINE,
        r"SYSTEM\CurrentControlSet\Control\FileSystem",
        "NtfsDisableLastAccessUpdate",
    )
    if val is None:
        return CheckResult(
            name="ntfs.last_access_update",
            status="INFO",
            actual="unset",
            expected="0x80000001 (disabled)",
            detail="Registry value absent; check via `fsutil behavior query disableLastAccess`.",
        )

    hex_str = f"0x{val:08x}"
    # Modern bitfield: 0x80000000 base; bit 0 (0x1) = disabled, bit 1 (0x2) = system-managed enabled
    disabled_flag = bool(val & 0x1)
    system_managed = bool(val & 0x2)
    status = "PASS" if disabled_flag else "WARN"
    return CheckResult(
        name="ntfs.last_access_update",
        status=status,
        actual=f"{val} ({hex_str})",
        expected="bit 0 set (e.g. 0x80000001 = 2147483649)",
        detail=(
            "Last-access updates suppressed on reads."
            if disabled_flag
            else f"Last-access updates active (system_managed={system_managed}); adds write churn during scans."
        ),
    )


def check_symlink_eval() -> CheckResult:
    rc, out = run_cmd(["fsutil", "behavior", "query", "symlinkEvaluation"])
    if rc != 0:
        return CheckResult(
            name="ntfs.symlink_evaluation",
            status="INFO",
            actual=out,
            expected="L2L:1, L2R:1, R2L:0, R2R:0",
            detail="Could not query symlinkEvaluation via fsutil.",
        )

    patterns = {
        "L2L": r"Local to local symbolic links are (enabled|disabled)",
        "L2R": r"Local to remote symbolic links are (enabled|disabled)",
        "R2L": r"Remote to local symbolic links are (enabled|disabled)",
        "R2R": r"Remote to remote symbolic links are (enabled|disabled)",
    }
    state: dict[str, str] = {}
    for key, pat in patterns.items():
        m = re.search(pat, out, re.IGNORECASE)
        if m:
            state[key] = "1" if m.group(1).lower() == "enabled" else "0"

    if len(state) != 4:
        return CheckResult(
            name="ntfs.symlink_evaluation",
            status="INFO",
            actual=" / ".join(
                line.strip() for line in out.splitlines() if line.strip()
            ),
            expected="L2L:1, L2R:1, R2L:0, R2R:0",
            detail="Unrecognized fsutil symlinkEvaluation output format.",
        )

    actual_str = ", ".join(f"{k}:{v}" for k, v in state.items())
    ok = state == {"L2L": "1", "L2R": "1", "R2L": "0", "R2R": "0"}
    return CheckResult(
        name="ntfs.symlink_evaluation",
        status="PASS" if ok else "WARN",
        actual=actual_str,
        expected="L2L:1, L2R:1, R2L:0, R2R:0",
        detail="Local and remote symlink evaluation state.",
    )


def check_defender_status() -> CheckResult:
    command = (
        "$ErrorActionPreference = 'Stop'; "
        "$status = Get-MpComputerStatus; "
        "$status | Select-Object AMServiceEnabled, AntivirusEnabled, "
        "RealTimeProtectionEnabled, OnAccessProtectionEnabled, AMRunningMode | ConvertTo-Json -Compress"
    )
    rc, out = run_cmd(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            command,
        ],
        timeout=10.0,
    )
    expected = (
        "effective real-time and on-access scanning enabled; "
        "Defender in Normal mode"
    )
    if rc != 0:
        return CheckResult(
            name="security.defender",
            status="INFO",
            actual=f"EffectiveRealTimeScanning=unknown; {out or f'rc={rc}'}",
            expected=expected,
            detail="Could not query Get-MpComputerStatus; no settings were changed.",
        )

    try:
        state = json.loads(out.lstrip("\ufeff"))
    except json.JSONDecodeError:
        return CheckResult(
            name="security.defender",
            status="INFO",
            actual=f"EffectiveRealTimeScanning=unknown; {out or 'empty output'}",
            expected=expected,
            detail="Get-MpComputerStatus returned unrecognized output; no settings were changed.",
        )

    boolean_fields = (
        "AMServiceEnabled",
        "AntivirusEnabled",
        "RealTimeProtectionEnabled",
        "OnAccessProtectionEnabled",
    )
    if not isinstance(state, dict) or any(
        not isinstance(state.get(field), bool) for field in boolean_fields
    ):
        return CheckResult(
            name="security.defender",
            status="INFO",
            actual=f"EffectiveRealTimeScanning=unknown; {json.dumps(state, sort_keys=True)}",
            expected=expected,
            detail="Defender status output did not include the expected boolean fields.",
        )

    mode = state.get("AMRunningMode")
    effective_scan = all(state[field] for field in boolean_fields)
    scan_state = "enabled" if effective_scan else "disabled"
    actual = f"EffectiveRealTimeScanning={scan_state}; "
    actual += "; ".join(f"{field}={state[field]}" for field in boolean_fields)
    actual += f"; AMRunningMode={mode or '<unknown>'}"
    if not isinstance(mode, str) or not mode:
        detail = "Defender running mode was unavailable; configuration is informational."
    elif mode.casefold() in {"passive", "sxs passive mode", "edr block mode"}:
        detail = "Defender is not in Normal mode; configuration is informational."
    elif effective_scan:
        detail = "Effective real-time and on-access scanning is enabled; informational only."
    else:
        detail = "Effective real-time and on-access scanning is disabled; informational only."

    status = "INFO"

    return CheckResult(
        name="security.defender",
        status=status,
        actual=actual,
        expected=expected,
        detail=detail,
    )

def check_env_vars() -> list[CheckResult]:
    specs = [
        (
            "PYTHONUTF8",
            "1",
            "WARN",
            "Prevents cp1252 decode errors on non-ASCII source/AST output.",
        ),
        (
            "GIT_TERMINAL_PROMPT",
            "0",
            "WARN",
            "Prevents interactive credential prompts from hanging agent subprocesses.",
        ),
        (
            "GCM_INTERACTIVE",
            "never",
            "INFO",
            "Keeps Git Credential Manager non-interactive.",
        ),
    ]
    results: list[CheckResult] = []
    for var, expected, warn_status, detail in specs:
        actual = os.environ.get(var, "<unset>")
        ok = actual == expected
        results.append(
            CheckResult(
                name=f"env.{var}",
                status="PASS" if ok else warn_status,
                actual=actual,
                expected=expected,
                detail=detail,
            )
        )
    return results


def check_git_configs(repo_root: Path) -> list[CheckResult]:
    settings = [
        ("core.longpaths", "true", "WARN"),
        ("core.fscache", "true", "INFO"),
        ("core.fsmonitor", "true", "INFO"),
        ("diff.algorithm", "histogram", "INFO"),
    ]
    results: list[CheckResult] = []
    for key, expected, warn_status in settings:
        rc, out = run_cmd(
            [
                "git",
                "-C",
                str(repo_root),
                "config",
                "--show-scope",
                "--get",
                key,
            ]
        )
        if rc == 0:
            scope, separator, actual = out.partition("\t")
            if not separator:
                scope, actual = "<unknown>", out
            status = "PASS" if actual.lower() == expected.lower() else warn_status
            detail = f"Effective configured value from {scope} scope in {repo_root}."
        elif rc == 1 and not out:
            scope, actual, status = "<none>", "<unset>", warn_status
            detail = f"No explicit value for {key}; Git's default applies."
        else:
            scope = "<unknown>"
            actual = f"rc={rc}: {out or '<no output>'}"
            status = "WARN"
            detail = f"Could not read effective Git config for {key}."
        results.append(
            CheckResult(
                name=f"git.{key}",
                status=status,
                actual=actual,
                expected=expected,
                detail=detail,
            )
        )
    return results


def check_tools(tools: list[str]) -> list[CheckResult]:
    results: list[CheckResult] = []
    for name in tools:
        path = shutil.which(name)
        results.append(
            CheckResult(
                name=f"cli.{name}",
                status="PASS" if path else "INFO",
                actual=path or "missing",
                expected="on PATH",
                detail="Agent-relevant CLI tool lookup.",
            )
        )
    return results


def check_git_minimum_version() -> CheckResult:
    rc, output = run_cmd(["git", "--version"])
    match = re.search(r"\b(\d+)\.(\d+)(?:\.(\d+))?", output)
    if rc != 0 or match is None:
        actual = f"unknown ({output or f'rc={rc}'})"
        detail = "Could not determine whether the Git minimum is met."
    else:
        version = tuple(int(part or 0) for part in match.groups())
        meets_minimum = version >= (2, 55, 0)
        actual = f"{match.group(0)}; meets_minimum={meets_minimum}"
        detail = (
            "Git 2.55 minimum met."
            if meets_minimum
            else "Git is older than 2.55; informational only."
        )
    return CheckResult(
        name="git.minimum_version",
        status="INFO",
        actual=actual,
        expected="Git >= 2.55",
        detail=detail,
    )


def check_tool_resolution() -> list[CheckResult]:
    version_args = {
        "git": ["--version"],
        "python": ["--version"],
        "powershell.exe": [
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$PSVersionTable.PSVersion.ToString()",
        ],
        "pwsh": ["--version"],
        "uv": ["--version"],
        "node": ["--version"],
        "rg": ["--version"],
    }
    results: list[CheckResult] = []
    for name, args in version_args.items():
        selected = shutil.which(name)
        rc, where_output = run_cmd(["where.exe", name])
        matches = where_output.splitlines() if rc == 0 else []
        shadowed = [
            path
            for path in matches
            if selected and os.path.normcase(path) != os.path.normcase(selected)
        ]
        if not selected:
            version = "unavailable"
        elif "\\windowsapps\\" in os.path.normcase(selected):
            version = "not queried (Windows app execution alias)"
        else:
            version_rc, version_output = run_cmd([selected, *args])
            version = (
                version_output.splitlines()[0]
                if version_rc == 0 and version_output
                else "unknown"
            )
        actual = (
            f"selected={selected or 'missing'}; version={version}; "
            f"shadowed={'; '.join(shadowed) if shadowed else 'none'}"
        )
        results.append(
            CheckResult(
                name=f"tool_resolution.{name}",
                status="INFO",
                actual=actual,
                expected="selected executable and version reported",
                detail="PATH resolution only; no install or configuration changes.",
            )
        )
    return results


def get_volume_details(root: str) -> tuple[str, str]:
    drive_types = {
        0: "unknown",
        1: "no-root",
        2: "removable",
        3: "fixed",
        4: "remote",
        5: "optical",
        6: "ramdisk",
    }
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_drive_type = kernel32.GetDriveTypeW
    get_drive_type.argtypes = [ctypes.c_wchar_p]
    get_drive_type.restype = ctypes.c_uint
    drive_type = drive_types.get(get_drive_type(root), "unknown")

    filesystem_buffer = ctypes.create_unicode_buffer(64)
    get_volume_info = kernel32.GetVolumeInformationW
    get_volume_info.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_uint,
        ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint),
        ctypes.POINTER(ctypes.c_uint),
        ctypes.c_wchar_p,
        ctypes.c_uint,
    ]
    get_volume_info.restype = ctypes.c_int
    succeeded = get_volume_info(
        root, None, 0, None, None, None, filesystem_buffer, len(filesystem_buffer)
    )
    filesystem = filesystem_buffer.value if succeeded else "unknown"
    return drive_type, filesystem


def is_cloud_synced_path(path: Path) -> bool:
    candidate = os.path.normcase(str(path.resolve()))
    for variable in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        sync_root = os.environ.get(variable)
        if not sync_root:
            continue
        root = os.path.normcase(os.path.abspath(sync_root))
        try:
            if os.path.commonpath((candidate, root)) == root:
                return True
        except ValueError:
            continue
    return False


def check_worktree_storage(repo_root: Path) -> CheckResult:
    try:
        resolved = repo_root.resolve()
        drive_type, filesystem = get_volume_details(resolved.anchor)
        free_gib = shutil.disk_usage(resolved).free / (1024**3)
        cloud_sync = is_cloud_synced_path(resolved)
        actual = (
            f"drive_type={drive_type}; filesystem={filesystem}; "
            f"free={free_gib:.1f} GiB; cloud_sync={cloud_sync}"
        )
    except (OSError, AttributeError, ValueError) as exc:
        actual = f"storage details unavailable ({type(exc).__name__})"
    return CheckResult(
        name="repo.storage",
        status="INFO",
        actual=actual,
        expected="storage context reported; no threshold",
        detail="Reports filesystem, drive class, free space, and known OneDrive path membership.",
    )


def check_git_feature_state(repo_root: Path) -> CheckResult:
    values: dict[str, str] = {}
    for key in ("core.fsmonitor", "core.untrackedCache", "core.preloadIndex"):
        rc, output = run_cmd(
            [
                "git",
                "-C",
                str(repo_root),
                "config",
                "--show-scope",
                "--get",
                key,
            ]
        )
        if rc == 0:
            _, separator, value = output.partition("\t")
            values[key] = value if separator else output
        else:
            values[key] = "<unset>" if rc == 1 else "<unknown>"

    rc, output = run_cmd(
        ["git", "-C", str(repo_root), "fsmonitor--daemon", "status"]
    )
    if rc == 0:
        daemon = "running"
    elif rc == 1 and (not output or "not running" in output.casefold()):
        daemon = "not running"
    else:
        daemon = f"unknown (rc={rc})"
    actual = "; ".join(f"{key}={value}" for key, value in values.items())
    actual += f"; fsmonitor_daemon={daemon}"
    return CheckResult(
        name="git.feature_state",
        status="INFO",
        actual=actual,
        expected="configured values and daemon state reported",
        detail="Read-only check; the fsmonitor daemon is not started or stopped.",
    )


def check_origin_probe(repo_root: Path, enabled: bool) -> CheckResult:
    if not enabled:
        return CheckResult(
            name="git.origin_probe",
            status="INFO",
            actual="not run",
            expected="optional read-only origin probe",
            detail="Pass --check-origin to contact origin; no network call was made.",
        )

    started = time.perf_counter()
    rc, output = run_cmd(
        [
            "git",
            "-C",
            str(repo_root),
            "-c",
            "credential.interactive=never",
            "ls-remote",
            "--heads",
            "origin",
        ],
        timeout=8.0,
        env={
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
            "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=5",
        },
    )
    elapsed_ms = (time.perf_counter() - started) * 1000
    if rc == 0:
        head_count = sum(bool(line.strip()) for line in output.splitlines())
        actual = f"completed; heads={head_count}; elapsed={elapsed_ms:.1f} ms"
        detail = "Read-only git ls-remote; branch names and remote errors are suppressed."
    else:
        actual = f"not completed; rc={rc}; elapsed={elapsed_ms:.1f} ms"
        detail = "Network/authentication details are suppressed; no prompts were enabled."
    return CheckResult(
        name="git.origin_probe",
        status="INFO",
        actual=actual,
        expected="optional read-only origin probe",
        detail=detail,
    )


def check_subprocess_hygiene() -> CheckResult:
    try:
        kernel32 = ctypes.windll.kernel32
        console_input = kernel32.GetConsoleCP()
        console_output = kernel32.GetConsoleOutputCP()
    except AttributeError:
        console_input = console_output = 0
    actual = (
        f"stdout_encoding={sys.stdout.encoding or '<unknown>'}; "
        f"locale_encoding={locale.getpreferredencoding(False)}; "
        f"console_cp={console_input or '<none>'}; "
        f"console_output_cp={console_output or '<none>'}; "
        f"PYTHONUTF8={'set' if os.environ.get('PYTHONUTF8') else 'unset'}; "
        f"pager={'set' if os.environ.get('GIT_PAGER') or os.environ.get('PAGER') else 'unset'}; "
        f"editor={'set' if os.environ.get('GIT_EDITOR') or os.environ.get('EDITOR') else 'unset'}; "
        f"git_prompt={os.environ.get('GIT_TERMINAL_PROMPT', '<unset>')}; "
        f"gcm_interactive={os.environ.get('GCM_INTERACTIVE', '<unset>')}"
    )
    return CheckResult(
        name="process.subprocess_hygiene",
        status="INFO",
        actual=actual,
        expected="current encoding and interaction context reported",
        detail="Environment values are summarized without exposing pager/editor command strings.",
    )


def main() -> int:
    if sys.platform != "win32":
        print("This script targets Windows 10+.", file=sys.stderr)
        return 2

    repo_root = Path.cwd()
    json_mode = "--json" in sys.argv
    only_warns = "--warnings-only" in sys.argv

    checks: list[CheckResult] = [
        check_long_paths(),
        check_last_access(),
        check_symlink_eval(),
        check_defender_status(),
        check_git_minimum_version(),
        check_worktree_storage(repo_root),
        check_git_feature_state(repo_root),
        check_origin_probe(repo_root, enabled="--check-origin" in sys.argv),
        check_subprocess_hygiene(),
        *check_tool_resolution(),
        *check_env_vars(),
        *check_git_configs(repo_root),
        check_git_status_latency(repo_root),
        *check_tools(["git", "rg", "uv", "task", "jq", "yq", "es"]),
        check_windows_sku(),
        check_policy_ntfs_overrides(),
        check_symlink_priv(),
    ]

    if only_warns:
        checks = [c for c in checks if c.status == "WARN"]

    if json_mode:
        print(json.dumps([asdict(c) for c in checks], indent=2))
    else:
        for c in checks:
            print(
                f"[{c.status:4s}] {c.name}: actual={c.actual} | expected={c.expected}"
            )
            print(f"       {c.detail}")

    return 1 if any(c.status == "WARN" for c in checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
