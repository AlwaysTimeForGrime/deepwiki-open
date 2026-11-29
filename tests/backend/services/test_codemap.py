from types import SimpleNamespace

import pytest

from api.schemas.codemap import CodeMap, CodeMapCitation, CodeMapSection, CodeMapStep
from api.services import codemap


def test_read_repo_file_rejects_parent_traversal(tmp_path, monkeypatch):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    outside_file = tmp_path / "outside.py"
    outside_file.write_text("secret", encoding="utf-8")
    monkeypatch.setattr(
        codemap,
        "Repo",
        lambda **kwargs: SimpleNamespace(save_path=str(repo_dir)),
    )

    with pytest.raises(ValueError, match="escapes the repository directory"):
        codemap.read_repo_file("unused", "local", "../outside.py")


def test_ground_citations_ignores_paths_outside_repository(tmp_path):
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    outside_file = tmp_path / "outside.py"
    outside_file.write_text("first line\nsecret marker\n", encoding="utf-8")
    codemap_model = CodeMap(
        title="Example",
        sections=[
            CodeMapSection(
                id="1",
                title="Example section",
                steps=[
                    CodeMapStep(
                        id="1a",
                        label="Example step",
                        citation=CodeMapCitation(
                            file_path="../outside.py", snippet="secret marker"
                        ),
                    )
                ],
            )
        ],
    )

    codemap._ground_citations(codemap_model, str(repo_dir))

    citation = codemap_model.sections[0].steps[0].citation
    assert citation is not None
    assert citation.start_line is None
    assert citation.end_line is None
