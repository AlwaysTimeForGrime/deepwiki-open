"""Prove optimized ranking matches the frozen IDF reference on varied inputs."""

import math
import random
from collections import Counter

from cerberus_bench.test_retrieval import rank_files, words


def _count_order(pair: tuple[str, int]) -> tuple[int, str]:
    return (-pair[1], pair[0])


def _score_order(item: tuple[float, str]) -> tuple[float, str]:
    return (-item[0], item[1])


def reference_rank(source_path: str, source_text: str, candidates: list[str]) -> list[str]:
    path_words = set(words(source_path))
    counts = Counter(words(source_text))
    selected = {word for word, _ in sorted(counts.items(), key=_count_order)[:80]}
    query = path_words | selected
    candidate_terms = [(path, set(words(path))) for path in candidates]
    frequency: Counter[str] = Counter()
    for _, terms in candidate_terms:
        frequency.update(terms)
    scores = []
    for path, terms in candidate_terms:
        score = sum(
            (2.0 if word in path_words else 1.0)
            * (1.0 + math.log((len(candidates) + 1) / (frequency[word] + 1)))
            for word in terms & query
        )
        scores.append((score, path))
    return [path for _, path in sorted(scores, key=_score_order)]


def test_ranking_matches_frozen_reference() -> None:
    rng = random.Random(20261129)
    vocabulary = ['agent', 'cursor', 'thread', 'stream', 'guardian', 'delta', 'render', 'socket']
    for _ in range(30):
        candidates = [
            f'codex-rs/{rng.choice(vocabulary)}/tests/{rng.choice(vocabulary)}_{index}.rs'
            for index in range(rng.randrange(0, 60))
        ]
        source = f'codex-rs/{rng.choice(vocabulary)}/src/{rng.choice(vocabulary)}.rs'
        text = ' '.join(rng.choices(vocabulary, k=30))
        assert rank_files(source, text, candidates) == reference_rank(source, text, candidates)
