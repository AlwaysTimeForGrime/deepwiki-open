from pathlib import Path

from cerberus_bench.config import RunSpec


def test_run_spec_resolves_repository_and_has_stable_identity(tmp_path: Path) -> None:
    spec = RunSpec(repository=tmp_path, evaluator="retrieval")

    assert spec.repository == tmp_path.resolve()
    assert spec.questions is None
    assert spec.identity_payload()["evaluator"] == "retrieval"
    assert spec.identity_payload()["chunker"] == "cast"
    assert spec.identity_digest() == RunSpec(
        repository=tmp_path, evaluator="retrieval"
    ).identity_digest()
