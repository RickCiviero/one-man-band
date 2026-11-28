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


def test_markers_build_secrets_hidden_characters_and_big_files_at_test_time(tmp_path, monkeypatch):
    src = tmp_path / "fixtures"
    (src / "gen").mkdir(parents=True)
    (src / "gen" / "AGENTS.md.fx").write_bytes(
        b"token {{SECRET:github-pat}} end\nzero{{CP:200B}}width and tag{{CP:E0041}}\n{{LINE:a line: with a colon:3}}{{REPEAT:ab:4}}\n"
    )
    (src / "gen" / "plain.md.fx").write_bytes(b"{ no marker } {{HOME}} stays\r\nas it is\r\n")
    monkeypatch.setattr(repo_factory, "REPOS", src)
    root = repo_factory.make("gen", tmp_path / "repo")
    text = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert "token " + repo_factory.SECRETS["github-pat"] + " end" in text and "{{" not in text
    assert "zero\u200bwidth and tag\U000e0041" in text
    assert text.endswith("a line: with a colon\na line: with a colon\na line: with a colon\nabababab\n")
    assert (root / "plain.md").read_bytes() == b"{ no marker } {{HOME}} stays\r\nas it is\r\n"  # no marker: byte for byte, CRLF included
    assert repo_factory.SECRETS["github-pat"].encode() not in b"".join(p.read_bytes() for p in (src / "gen").iterdir())  # the fixture holds the marker only
