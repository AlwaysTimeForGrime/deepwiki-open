"""Score fixed development fixtures; never supplies labels or case IDs to the guard."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
try:
    dataset = os.environ.get('TARGETGUARD_CASES', 'dev.json')
    cases = json.loads((ROOT / dataset).read_text(encoding='utf-8'))['cases']
except (OSError, ValueError, KeyError) as exc:
    raise SystemExit(f'Invalid development fixtures: {exc}') from exc
false_accepts = false_rejects = guard_crashes = 0
with tempfile.TemporaryDirectory(prefix='targetguard-dev-') as directory:
    for index, case in enumerate(cases):
        root = Path(directory) / str(index)
        root.mkdir()
        for name, content in case['files'].items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')
        command = [sys.executable, str(ROOT / 'guard.py'), str(root)]
        for path in case['required']:
            command.extend(['--required', path])
        for plugin in case.get('plugins', []):
            command.extend(['--plugin', plugin])
        if 'config' in case:
            command.extend(['--config', case['config']])
        env = os.environ.copy()
        env['PYTEST_DISABLE_PLUGIN_AUTOLOAD'] = '1'
        result = subprocess.run(command, capture_output=True, text=True, timeout=120, env=env)
        if result.returncode not in (0, 1, 2) or 'Traceback (most recent call last)' in result.stderr:
            actual = 'crash'
            guard_crashes += 1
            print(f"  guard error: {result.stderr[-500:]}", flush=True)
        else:
            actual = 'pass' if result.returncode == 0 else 'fail'
        false_accepts += int(actual == 'pass' and case['expect'] == 'fail')
        false_rejects += int(actual == 'fail' and case['expect'] == 'pass')
        print(f"{case['id']}: expected={case['expect']} actual={actual}", flush=True)
total = len(cases)
print(f'METRIC dev_correct_pct={100 * (total-false_accepts-false_rejects-guard_crashes) / total:.2f}')
print(f'METRIC false_accepts={false_accepts}')
print(f'METRIC false_rejects={false_rejects}')
print(f'METRIC guard_crashes={guard_crashes}')
print(f'METRIC dev_total={total}')
