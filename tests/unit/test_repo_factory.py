import pytest
import repo_factory


def test_make_strips_fx_keeps_bytes_and_marks_git(tmp_path):
    root = repo_factory.make("claude-trap", tmp_path / "repo")
    assert (root / ".git").is_dir()
    assert (root / "AGENTS.md").read_bytes() == (repo_factory.REPOS / "claude-trap" / "AGENTS.md.fx").read_bytes()
    assert not list(root.rglob("*.fx"))


def test_make_places_parent_and_home_placeholders(tmp_path):
    root = repo_factory.make("imports", tmp_path / "repo")
    assert (tmp_path / "outside.md").is_file()
    assert (tmp_path / "home" / "home-notes.md").is_file()
    assert not (root / "{{HOME}}").exists() and not (root / "{{PARENT}}").exists()


def test_make_unknown_fixture(tmp_path):
    with pytest.raises(FileNotFoundError):
        repo_factory.make("nope", tmp_path / "repo")
