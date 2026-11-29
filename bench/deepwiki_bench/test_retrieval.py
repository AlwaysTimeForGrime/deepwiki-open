"""File-level lexical test retrieval over frozen Git snapshots.

Labels are kept out of ranking and used only after results are produced.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import re
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any

_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*")
_COMMON = frozenset({"the", "and", "for", "with", "from", "self", "this", "that", "impl", "let", "mut", "pub", "use", "async", "fn", "struct", "mod", "test", "tests", "crate", "std", "super", "result", "option", "some", "none", "true", "false", "impls", "rust", "into", "as", "ref", "str", "new"})


def words(value: str) -> list[str]:
    """Split identifiers without consulting target labels."""
    separated = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value)
    return [word.lower() for word in _WORD.findall(separated) if len(word) >= 3 and word.lower() not in _COMMON]


@lru_cache(maxsize=8192)
def _path_tokens(path: str) -> tuple[str, ...]:
    """Cache path-only tokenization, independent of repository contents."""
    return tuple(words(path))


def is_test_file(path: str) -> bool:
    return path.endswith('.rs') and ('/tests/' in path or path.endswith(('_tests.rs', '/tests.rs')))


def rank_files(source_path: str, source_text: str, candidates: list[str]) -> list[str]:
    """Rank test file paths by lexical overlap with path and source identifiers."""
    path_words = set(words(source_path))
    counts = Counter(words(source_text))
    selected = {word for word, _ in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:80]}
    query = path_words | selected
    candidate_terms = [(path, set(_path_tokens(path)) & query) for path in candidates]
    document_frequency: Counter[str] = Counter()
    for _, terms in candidate_terms:
        document_frequency.update(terms)
    weights = {
        word: (2.0 if word in path_words else 1.0)
        * (1.0 + math.log((len(candidates) + 1) / (frequency + 1)))
        for word, frequency in document_frequency.items()
    }
    scored = []
    for path, candidate_words in candidate_terms:
        score = sum(weights[word] for word in candidate_words)
        scored.append((score, path))
    return [path for _, path in sorted(scored, key=lambda item: (-item[0], item[1]))]


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True)
    return result.stdout.decode('utf-8', errors='replace')


def _source_batch(repo: Path, rows: list[dict[str, Any]]) -> list[str]:
    specs = [f"{row['base']}:{row['source']}" for row in rows]
    if any("\n" in spec or "\r" in spec for spec in specs):
        return [_git(repo, 'show', spec) for spec in specs]
    result = subprocess.run(['git', '-C', str(repo), 'cat-file', '--batch'],
                            input=("\n".join(specs) + "\n").encode(),
                            check=True, capture_output=True)
    output = io.BytesIO(result.stdout)
    texts = []
    for spec in specs:
        header = output.readline().rstrip(b"\n").split()
        if len(header) != 3 or header[1] != b"blob":
            return [_git(repo, 'show', item) for item in specs]
        size = int(header[2])
        blob = output.read(size)
        if len(blob) != size or output.read(1) != b"\n":
            raise ValueError(f"invalid git batch response for {spec}")
        texts.append(blob.decode('utf-8', errors='replace'))
    return texts


def evaluate(repo: Path, manifest: Path) -> dict[str, Any]:
    records = json.loads(manifest.read_text(encoding='utf-8'))
    if not records:
        raise ValueError('manifest must contain at least one task')
    outcomes = []
    elapsed = 0.0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for start_index in range(0, len(records), 32):
            batch = records[start_index:start_index + 32]
            trees = [pool.submit(_git, repo, 'ls-tree', '-r', '--name-only', row['base'], '--', 'codex-rs') for row in batch]
            sources = _source_batch(repo, batch)
            for row, source_text, tree in zip(batch, sources, trees, strict=True):
                files = tree.result().splitlines()
                source = row['source']
                candidates = [path for path in files if is_test_file(path)]
                start = time.perf_counter()
                ranked = rank_files(source, source_text, candidates)
                elapsed += time.perf_counter() - start
                target = row['test']
                if target not in candidates:
                    raise ValueError(f'target absent from base candidates for {row["commit"]}')
                rank = ranked.index(target) + 1
                outcomes.append({'commit': row['commit'], 'rank': rank, 'candidates': len(candidates)})
    n = len(outcomes)
    return {'recall_at_5': sum(item['rank'] <= 5 for item in outcomes) / n,
            'mrr': sum(1.0 / item['rank'] for item in outcomes) / n,
            'rank_time_seconds': elapsed, 'queries': n, 'outcomes': outcomes}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument('--target-repo', type=Path, required=True)
    _ = parser.add_argument('--manifest', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.target_repo, args.manifest), sort_keys=True))


if __name__ == '__main__':
    main()
