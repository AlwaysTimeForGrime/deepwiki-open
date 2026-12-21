#!/usr/bin/env python3
"""Generate third-party .pyi stubs into the shared root typings directory.

Projects are discovered from ``*/pyproject.toml`` directories that have a
``.venv``. For every project's site-packages, top-level importable modules are
inventoried and unioned. Modules already covered in the root typings tree are
skipped unless ``--force`` is passed; ``*-stubs`` packages are copied into the
shared tree instead of regenerated. Remaining modules are generated with
Pyrefly stubgen first, falling back to mypy stubgen in runtime inspect mode.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "typings"
DEFAULT_EXCLUDES = frozenset(
    {
        "_distutils_hack",
        "distutils-precedence",
        "pip",
        "pkg_resources",
        "pyrefly",
        "setuptools",
        "test",
        "tests",
        "wheel",
    }
)
SKIP_DIR_SUFFIXES = (".dist-info", ".egg-info", ".libs")


@dataclass(frozen=True)
class Project:
    name: str
    directory: Path
    python: Path
    site_packages: Path


@dataclass(frozen=True)
class ModuleTarget:
    name: str
    project: Project
    path: Path
    is_dir: bool


@dataclass(frozen=True)
class StubPackage:
    name: str
    project: Project
    path: Path


def _resolve_executable(explicit: str | None, name: str, fallbacks: Sequence[Path]) -> Path | None:
    if explicit:
        candidate = Path(explicit).expanduser()
        return candidate if candidate.is_file() else None
    on_path = shutil.which(name)
    for candidate in (
        Path(on_path) if on_path else None,
        *fallbacks,
    ):
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def _resolve_pyrefly(explicit: str | None) -> Path | None:
    return _resolve_executable(
        explicit,
        "pyrefly",
        (
            Path.home() / ".local" / "bin" / "pyrefly.exe",
            Path.home() / ".local" / "bin" / "pyrefly",
        ),
    )


def _resolve_uv(explicit: str | None) -> Path | None:
    return _resolve_executable(
        explicit,
        "uv",
        (
            Path.home() / ".local" / "bin" / "uv.exe",
            Path.home() / ".local" / "bin" / "uv",
            Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Links" / "uv.exe",
        ),
    )


def _resolve_stubgen(explicit: str | None, project_dir: Path) -> Path | None:
    if explicit:
        candidate = Path(explicit).expanduser()
        return candidate if candidate.is_file() else None
    for candidate in (
        project_dir / ".venv" / "Scripts" / "stubgen.exe",
        project_dir / ".venv" / "bin" / "stubgen",
    ):
        if candidate.is_file():
            return candidate
    return None


def _venv_paths(project_dir: Path) -> tuple[Path, Path]:
    venv = project_dir / ".venv"
    if (venv / "Scripts").is_dir():
        python = venv / "Scripts" / "python.exe"
        site_packages = venv / "Lib" / "site-packages"
        if site_packages.is_dir():
            return python, site_packages
    if (venv / "bin").is_dir():
        python = venv / "bin" / "python"
        matches = sorted(venv.glob("lib/python*/site-packages"))
        if matches:
            return python, matches[0]
    raise FileNotFoundError(f"could not find .venv site-packages under {project_dir}")


def _discover_projects(
    root: Path,
    selected: Sequence[str],
) -> tuple[list[Project], list[str]]:
    directories: list[Path]
    if selected:
        directories = []
        for value in selected:
            candidate = Path(value).expanduser()
            if not candidate.is_absolute():
                candidate = root / candidate
            directories.append(candidate.resolve())
    else:
        directories = [
            pyproject.parent
            for pyproject in sorted(root.glob("*/pyproject.toml"))
            if (pyproject.parent / ".venv").is_dir()
        ]

    projects: list[Project] = []
    errors: list[str] = []
    for directory in directories:
        if not (directory / "pyproject.toml").is_file():
            errors.append(f"project missing pyproject.toml: {directory}")
            continue
        try:
            python, site_packages = _venv_paths(directory)
        except FileNotFoundError as exc:
            errors.append(str(exc))
            continue
        if not python.is_file():
            errors.append(f"project python not found: {python}")
            continue
        projects.append(
            Project(
                name=directory.name,
                directory=directory,
                python=python,
                site_packages=site_packages,
            )
        )
    return projects, errors


def _is_package_directory(directory: Path) -> bool:
    if (directory / "__init__.py").is_file() or (directory / "__init__.pyi").is_file():
        return True
    try:
        children = list(directory.iterdir())
    except OSError:
        return False
    for child in children:
        if not child.is_dir() or child.name.startswith("."):
            continue
        if (child / "__init__.py").is_file() or (child / "__init__.pyi").is_file():
            return True
    return False


def _inventory(
    projects: Sequence[Project],
) -> tuple[dict[str, ModuleTarget], dict[str, StubPackage]]:
    targets: dict[str, ModuleTarget] = {}
    stub_packages: dict[str, StubPackage] = {}

    for project in projects:
        try:
            entries = sorted(project.site_packages.iterdir())
        except OSError as exc:
            print(f"warning: cannot read {project.site_packages}: {exc}", file=sys.stderr)
            continue
        for entry in entries:
            name = entry.name
            if entry.is_file():
                if entry.suffix == ".py":
                    module_name = entry.stem
                    targets.setdefault(
                        module_name,
                        ModuleTarget(module_name, project, entry, False),
                    )
                continue
            if not entry.is_dir() or name.startswith("."):
                continue
            if name == "__pycache__" or name.endswith(SKIP_DIR_SUFFIXES):
                continue
            if name.endswith("-stubs") and len(name) > len("-stubs"):
                import_name = name[: -len("-stubs")]
                stub_packages.setdefault(
                    import_name,
                    StubPackage(import_name, project, entry),
                )
                continue
            if _is_package_directory(entry):
                targets.setdefault(
                    name,
                    ModuleTarget(name, project, entry, True),
                )
    return targets, stub_packages


def _root_has_stubs(output: Path, name: str, is_dir: bool) -> bool:
    package_stubs = output / name
    if package_stubs.is_dir() and any(package_stubs.rglob("*.pyi")):
        return True
    if not is_dir and (output / f"{name}.pyi").is_file():
        return True
    return False


def _has_inline_stubs(target: ModuleTarget) -> bool:
    if target.is_dir:
        if (target.path / "__init__.pyi").is_file():
            return True
        return any(target.path.glob("*.pyi"))
    return target.path.with_suffix(".pyi").is_file()


def _run(command: Sequence[str], cwd: Path, label: str) -> bool:
    print(f"+ [{label}] {' '.join(str(part) for part in command)}")
    result = subprocess.run(
        [str(part) for part in command],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"  {label} stubgen exited with {result.returncode}", file=sys.stderr)
        output = (result.stderr or result.stdout).strip()
        if output:
            for line in output.splitlines()[-12:]:
                print(f"    {line}", file=sys.stderr)
        return False
    return True


def _has_stubs(directory: Path) -> bool:
    return any(directory.rglob("*.pyi"))


def _install_stubs(
    temp_output: Path,
    output: Path,
    package: str,
    package_is_dir: bool,
) -> None:
    output.mkdir(parents=True, exist_ok=True)
    if package_is_dir and not (temp_output / package).is_dir():
        # Pyrefly stubgen in single-file mode writes package contents directly.
        shutil.copytree(temp_output, output / package, dirs_exist_ok=True)
    else:
        shutil.copytree(temp_output, output, dirs_exist_ok=True)


def _pyrefly_config(directory: Path) -> Path:
    config = directory / "stubgen-pyrefly.toml"
    config.write_text(
        'project-includes = ["**/*.py", "**/*.pyi"]\nproject-excludes = []\n',
        encoding="utf-8",
    )
    return config


def _pyrefly_command(
    pyrefly: Path,
    package: str,
    temp_output: Path,
    python: Path,
    config: Path,
    package_is_dir: bool,
) -> list[str]:
    target = f"{package}/**" if package_is_dir else f"{package}.py"
    return [
        str(pyrefly),
        "stubgen",
        target,
        "-o",
        str(temp_output),
        "-j",
        "1",
        "--python-interpreter-path",
        str(python),
        "-c",
        str(config),
    ]


def _mypy_command(
    package: str,
    temp_output: Path,
    project_dir: Path,
    uv: Path | None,
    stubgen: Path | None,
) -> list[str]:
    if stubgen is not None:
        prefix = [str(stubgen)]
    elif uv is not None:
        prefix = [
            str(uv),
            "run",
            "--project",
            str(project_dir),
            "--with",
            "mypy",
            "stubgen",
        ]
    else:
        raise FileNotFoundError(
            "mypy stubgen not found; install mypy or pass --stubgen / --uv"
        )
    return [
        *prefix,
        "--inspect-mode",
        "--ignore-errors",
        "-o",
        str(temp_output),
        "-p",
        package,
    ]


def _copy_stub_package(
    stub_package: StubPackage,
    output: Path,
    *,
    dry_run: bool,
) -> bool:
    destination = output / stub_package.name
    if dry_run:
        print(f"would copy {stub_package.name}: {stub_package.path} -> {destination}")
        return True
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copytree(stub_package.path, destination, dirs_exist_ok=True)
    if not _has_stubs(destination):
        print(f"  copied stub package has no .pyi files: {stub_package.path}", file=sys.stderr)
        return False
    print(f"copied {stub_package.name} stubs from {stub_package.path}")
    return True


def _generate_package(
    target: ModuleTarget,
    output: Path,
    *,
    tool: str,
    pyrefly: Path | None,
    uv: Path | None,
    stubgen: Path | None,
) -> bool:
    generated = False
    if tool in ("auto", "pyrefly"):
        assert pyrefly is not None
        with tempfile.TemporaryDirectory(prefix=f"pyrefly-{target.name}-") as temp_dir:
            temp_root = Path(temp_dir)
            temp_output = temp_root / "out"
            temp_output.mkdir()
            config = _pyrefly_config(temp_root)
            ok = _run(
                _pyrefly_command(
                    pyrefly,
                    target.name,
                    temp_output,
                    target.project.python,
                    config,
                    target.is_dir,
                ),
                target.project.site_packages,
                "pyrefly",
            )
            if ok and _has_stubs(temp_output):
                _install_stubs(temp_output, output, target.name, target.is_dir)
                generated = True
            else:
                print(f"  pyrefly did not generate stubs for {target.name}", file=sys.stderr)

    if not generated and tool in ("auto", "mypy"):
        with tempfile.TemporaryDirectory(prefix=f"mypy-{target.name}-") as temp_dir:
            temp_root = Path(temp_dir)
            temp_output = temp_root / "out"
            temp_output.mkdir()
            try:
                command = _mypy_command(
                    target.name,
                    temp_output,
                    target.project.directory,
                    uv,
                    stubgen,
                )
            except FileNotFoundError as exc:
                print(str(exc), file=sys.stderr)
            else:
                ok = _run(command, temp_root, "mypy")
                if ok and _has_stubs(temp_output):
                    _install_stubs(temp_output, output, target.name, target.is_dir)
                    generated = True
                else:
                    print(f"  mypy did not generate stubs for {target.name}", file=sys.stderr)
    return generated


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "packages",
        nargs="*",
        help="optional explicit module names; omit to auto-discover all stubless modules",
    )
    parser.add_argument(
        "--project",
        action="append",
        default=[],
        help="project directory name or path; repeatable; default all */pyproject.toml with .venv",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="shared stub output directory",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="module name to skip; repeatable (added to built-in exclusions)",
    )
    parser.add_argument("--pyrefly", help="path to pyrefly executable")
    parser.add_argument("--uv", help="path to uv executable for the mypy fallback environment")
    parser.add_argument("--stubgen", help="explicit mypy stubgen executable (overrides uv)")
    parser.add_argument(
        "--tool",
        choices=("auto", "pyrefly", "mypy"),
        default="auto",
        help="auto tries Pyrefly then mypy; pyrefly/mypy forces one",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="regenerate/copy even if the module is already covered in output",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print what would be copied/generated without writing",
    )
    args = parser.parse_args(argv)

    output = args.output.expanduser().resolve()
    projects, project_errors = _discover_projects(ROOT, args.project)
    if project_errors:
        for error in project_errors:
            print(error, file=sys.stderr)
        return 2
    if not projects:
        print("no projects with pyproject.toml and .venv found", file=sys.stderr)
        return 2

    all_projects, _ = _discover_projects(ROOT, [])
    targets, _ = _inventory(projects)
    _, all_stub_packages = _inventory(all_projects)
    stub_packages = {
        name: stub
        for name, stub in all_stub_packages.items()
        if name in targets
    }
    excludes = set(DEFAULT_EXCLUDES) | set(args.exclude)

    pyrefly = _resolve_pyrefly(args.pyrefly)
    uv = _resolve_uv(args.uv)
    stubgen = _resolve_stubgen(args.stubgen, projects[0].directory)
    if stubgen is None and uv is None:
        on_path = shutil.which("stubgen")
        if on_path:
            stubgen = Path(on_path)

    if args.tool in ("auto", "pyrefly") and pyrefly is None:
        print("pyrefly executable not found; pass --pyrefly", file=sys.stderr)
        return 2
    if args.tool == "mypy" and stubgen is None and uv is None:
        print("mypy stubgen not found; pass --stubgen or --uv", file=sys.stderr)
        return 2

    explicit = list(args.packages)
    discovered = set(targets) | set(stub_packages)
    if explicit:
        missing = sorted(set(explicit) - discovered)
        if missing:
            print(
                f"not found in selected project environments: {', '.join(missing)}",
                file=sys.stderr,
            )
            return 2
        requested = explicit
    else:
        requested = sorted(discovered)

    print(f"projects: {', '.join(p.name for p in projects)}")
    print(f"output: {output}")
    print(f"discovered modules: {len(discovered)}; requested: {len(requested)}")

    failures: list[str] = []
    skipped = 0
    for name in requested:
        if name in excludes:
            print(f"skip {name}: excluded")
            skipped += 1
            continue
        if name in stub_packages:
            stub_package = stub_packages[name]
            if not args.force and _root_has_stubs(output, name, True):
                print(f"skip {name}: already covered in {output}")
                skipped += 1
                continue
            if not _copy_stub_package(stub_package, output, dry_run=args.dry_run):
                failures.append(name)
            continue

        target = targets.get(name)
        if target is None:
            print(f"skip {name}: no importable module found", file=sys.stderr)
            failures.append(name)
            continue
        if not args.force and _root_has_stubs(output, name, target.is_dir):
            print(f"skip {name}: already covered in {output}")
            skipped += 1
            continue
        if _has_inline_stubs(target):
            print(f"skip {name}: package already contains .pyi stubs")
            skipped += 1
            continue
        if args.dry_run:
            print(f"would generate {name} using {target.project.name}: {target.path}")
            continue
        if _generate_package(
            target,
            output,
            tool=args.tool,
            pyrefly=pyrefly,
            uv=uv,
            stubgen=stubgen,
        ):
            print(f"generated stubs for {name}")
        else:
            failures.append(name)

    print(f"skipped: {skipped}; failed: {len(failures)}")
    if failures:
        print(f"failed: {', '.join(failures)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
