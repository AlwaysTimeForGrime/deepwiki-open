#!/usr/bin/env python3
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

CMDS = [
    [sys.executable, str(REPO / 'scripts' / 'check_agents_md_size.py')],
    [sys.executable, str(REPO / 'scripts' / 'check_generated_docs.py')],
]

for cmd in CMDS:
    proc = subprocess.run(cmd, cwd=REPO, text=True, capture_output=True)
    print('COMMAND:', ' '.join(cmd))
    print('EXIT:', proc.returncode)
    if proc.stdout:
        print(proc.stdout.strip())
    if proc.stderr:
        print(proc.stderr.strip(), file=sys.stderr)
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)

print('All lefthook-mapped commands passed.')
