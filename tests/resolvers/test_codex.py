import pytest
from onemanband.surfaces import RESOLVERS, ResolveContext
from onemanband.view import ProjectView


def build(tmp_path, files):
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def run(root, cwd=None, **kw):
    view = ProjectView.from_disk(root, home=root.parent)
    ctx = ResolveContext(cwd=cwd or root, env={"HOME": str(root.parent / "nohome")}, platform="linux", **kw)
    return [(a.file, a.state, a.reason) for a in RESOLVERS["codex"](view, ctx)], view


def test_codex_override_replaces(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "a\n", "AGENTS.override.md": "o\n"})
    got, _ = run(root)
    assert ("AGENTS.override.md", "always", None) in got
    assert ("AGENTS.md", "shadowed", "overridden-by:AGENTS.override.md") in got


def test_codex_one_file_per_dir(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "r\n", "sub/AGENTS.md": "s\n", "sub/AGENTS.override.md": "o\n", "sub/deep/AGENTS.md": "d\n"})
    got, _ = run(root, cwd=root / "sub")
    assert [f for f, s, _ in got if s == "always"] == ["AGENTS.md", "sub/AGENTS.override.md"]  # root first, one per directory
    assert ("sub/AGENTS.md", "shadowed", "overridden-by:AGENTS.override.md") in got


def test_codex_fallback_names(tmp_path):
    root = build(tmp_path, {"TEAM.md": "t\n", "sub/AGENTS.md": "  \n", "sub/TEAM.md": "t2\n", "other/COACH.md": "c\n"})
    got, view = run(root, cwd=root / "sub", codex_fallbacks=("TEAM.md", "COACH.md", "bad/name.md"))
    assert [f for f, s, _ in got if s == "always"] == ["TEAM.md", "sub/TEAM.md"]  # the empty AGENTS.md is skipped
    assert ("sub/AGENTS.md", "not-loaded", "empty") in got
    assert "codex-fallback-invalid" in [f.code for f in view.findings]
    got, _ = run(root, cwd=root / "sub")  # without the setting, fallbacks are not read
    assert [f for f, s, _ in got if s == "always"] == []


def test_codex_nothing_below_cwd(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "r\n", "sub/AGENTS.md": "s\n", "sibling/AGENTS.md": "x\n"})
    got, _ = run(root)
    assert [f for f, s, _ in got if s == "always"] == ["AGENTS.md"]
    assert ("sub/AGENTS.md", "not-loaded", "off-path") in got and ("sibling/AGENTS.md", "not-loaded", "off-path") in got


def test_codex_size_limit(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "x" * 30, "a/AGENTS.md": "y" * 30, "a/b/AGENTS.md": "z" * 5})
    got, view = run(root, cwd=root / "a" / "b", codex_max_bytes=50)
    assert got[0] == ("AGENTS.md", "always", None)
    assert got[1] == ("a/AGENTS.md", "shadowed", "size-limit")
    assert got[2] == ("a/b/AGENTS.md", "shadowed", "size-limit")  # every later file too, even a small one
    assert [f.code for f in view.findings] == ["codex-size-limit"]
    got, _ = run(root, cwd=root / "a" / "b", codex_max_bytes=65)
    assert [s for _, s, _ in got] == ["always"] * 3


def test_codex_cwd_outside_root_is_an_error(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "r\n"})
    with pytest.raises(ValueError):
        run(root, cwd=tmp_path)
