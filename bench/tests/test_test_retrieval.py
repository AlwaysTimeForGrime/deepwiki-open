from pathlib import Path
from subprocess import CompletedProcess
import subprocess

import pytest
from cerberus_bench.test_retrieval import (
    _path_tokens,
    _source_batch,
    is_test_file,
    rank_files,
    words,
)


def test_test_file_classification() -> None:
    assert is_test_file('codex-rs/core/tests/suite/example.rs')
    assert is_test_file('codex-rs/core/src/example_tests.rs')
    assert is_test_file('codex-rs/core/src/tests.rs')
    assert not is_test_file('codex-rs/core/src/example.rs')
    assert not is_test_file('codex-rs/core/tests/readme.md')


def test_identifier_tokenization_and_deterministic_ranking() -> None:
    assert words('handleFooBar') == ['handle', 'foo', 'bar']
    candidates = ['repo/b/tests/bar.rs', 'repo/a/tests/foo.rs']
    ranking = rank_files('repo/src/foo.rs', 'pub fn handle_foo() {}', candidates)
    assert ranking == ['repo/a/tests/foo.rs', 'repo/b/tests/bar.rs']
    assert ranking == rank_files('repo/src/foo.rs', 'pub fn handle_foo() {}', list(reversed(candidates)))


def test_rare_path_term_has_more_weight_than_frequent_term() -> None:
    candidates = ['repo/tests/alpha.rs', 'repo/tests/beta.rs'] + [
        f'repo/tests/alpha_case_{index}.rs' for index in range(8)
    ]
    ranking = rank_files('repo/src/alpha_beta.rs', '', candidates)
    assert ranking[0] == 'repo/tests/beta.rs'


def test_path_token_cache_is_bounded_and_reused() -> None:
    _path_tokens.cache_clear()
    paths = ['repo/tests/alpha.rs', 'repo/tests/beta.rs']
    first = rank_files('repo/src/alpha.rs', '', paths)
    second = rank_files('repo/src/alpha.rs', '', paths)
    info = _path_tokens.cache_info()
    assert first == second
    assert info.hits >= 2
    assert info.maxsize == 8192


def test_source_batch_matches_git_show_and_reports_missing(tmp_path: Path) -> None:
    def git(*args: str) -> CompletedProcess[bytes]:
        return subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    _ = git("init", "-q")
    _ = git("config", "user.email", "test@example.invalid")
    _ = git("config", "user.name", "Test")
    (tmp_path / "with space.rs").write_bytes(b"alpha\n\xffomega\n")
    (tmp_path / "other.rs").write_bytes(b"beta\x00gamma")
    _ = git("add", ".")
    _ = git("commit", "-qm", "snapshot")
    rows = [{"base": "HEAD", "source": name} for name in ("with space.rs", "other.rs")]
    expected = [git("show", f"HEAD:{row['source']}").stdout.decode("utf-8", errors="replace") for row in rows]
    assert _source_batch(tmp_path, rows) == expected
    with pytest.raises(subprocess.CalledProcessError):
        _ = _source_batch(tmp_path, [{"base": "HEAD", "source": "missing.rs"}])
