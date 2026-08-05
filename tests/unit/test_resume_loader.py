from pathlib import Path

from app.documents.resume_loader import load_candidate_resume_json


def test_returns_none_when_file_is_absent(tmp_path: Path) -> None:
    assert load_candidate_resume_json(tmp_path / "no-such-resume.json") is None


def test_returns_file_contents_when_present(tmp_path: Path) -> None:
    path = tmp_path / "resume.json"
    path.write_text('{"name": "JB"}')

    assert load_candidate_resume_json(path) == '{"name": "JB"}'


def test_returns_none_rather_than_raising_when_path_is_a_directory(tmp_path: Path) -> None:
    """A directory happening to sit at the configured résumé path is a
    misconfiguration, not something to crash the packet command over --
    enrichment must degrade the same way a missing file does."""
    directory = tmp_path / "resume.json"
    directory.mkdir()

    assert load_candidate_resume_json(directory) is None
