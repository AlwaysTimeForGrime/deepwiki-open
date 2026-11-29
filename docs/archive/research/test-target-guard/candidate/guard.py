"""Experimental, opt-in required pytest target execution check."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


def check_target(root: Path, target: str, scratch: Path, plugins: list[str], config: Path | None) -> tuple[bool, str]:
    """Execute one declared target and require a clean, ordinary test pass."""
    try:
        candidate = (root / target).resolve(strict=True)
        candidate.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return False, f'invalid or missing target: {target}'
    if (candidate == root and target not in ('.', './')) or not (candidate.is_file() or candidate.is_dir()):
        return False, f'invalid target: {target}'
    report = scratch / 'report.xml'
    if config is None:
        config = scratch / 'pytest.ini'
        config.write_text('[pytest]\n', encoding='utf-8')
    env = os.environ.copy()
    env['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'
    for variable in ('PYTEST_ADDOPTS', 'PYTEST_PLUGINS', 'PYTHONPATH'):
        env.pop(variable, None)
    command = [sys.executable, '-m', 'pytest', '-q', '-c', str(config),
               '--rootdir', str(root), '-o', 'xfail_strict=true',
               '--junitxml', str(report)]
    for plugin in plugins:
        command.extend(['-p', plugin])
    command.append(str(candidate))
    try:
        process = subprocess.run(command, cwd=root, env=env, capture_output=True,
                                 text=True, timeout=60)
        if process.returncode != 0:
            return False, f'{target}: pytest exit {process.returncode}'
        data = report.read_bytes()
        # Reject declarations (including DTDs/entities), alternate encodings and
        # oversized reports before handing bytes to the standard-library parser.
        if len(data) > 5_000_000 or b'<!' in data or b'\x00' in data:
            return False, f'{target}: unsafe or oversized report'
        tree = ET.fromstring(data)  # noqa: S314 -- declarations rejected above
        cases = tree.findall('.//testcase')
    except (OSError, subprocess.TimeoutExpired, ET.ParseError) as exc:
        return False, f'{target}: runner/report error: {exc}'
    if any(case.find('failure') is not None or case.find('error') is not None for case in cases):
        return False, f'{target}: failing test result'
    passed = sum(case.find('skipped') is None for case in cases)
    if passed == 0:
        return False, f'{target}: no ordinary tests passed'
    return True, f'{target}: {passed} tests passed'


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('--required', action='append', default=[])
    parser.add_argument('--plugin', action='append', default=[])
    parser.add_argument('--config')
    args = parser.parse_args()
    if any(not all(part.isidentifier() for part in plugin.split('.')) for plugin in args.plugin):
        print('invalid plugin declaration', file=sys.stderr)
        return 2
    try:
        root = args.root.resolve(strict=True)
    except OSError as exc:
        print(f'invalid root: {exc}', file=sys.stderr)
        return 2
    if not root.is_dir() or not args.required or len(set(args.required)) != len(args.required):
        print('invalid required target declaration', file=sys.stderr)
        return 2
    config = None
    if args.config is not None:
        try:
            config = (root / args.config).resolve(strict=True)
            config.relative_to(root)
            if not config.is_file():
                raise ValueError('configuration is not a file')
        except (OSError, RuntimeError, ValueError) as exc:
            print(f'invalid configuration: {exc}', file=sys.stderr)
            return 2
    with tempfile.TemporaryDirectory(prefix='test-target-guard-') as temp:
        scratch = Path(temp)
        for index, target in enumerate(args.required):
            target_scratch = scratch / str(index)
            target_scratch.mkdir()
            passed, detail = check_target(root, target, target_scratch, args.plugin, config)
            print(detail)
            if not passed:
                return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
