import repo_factory
from onemanband.imports import resolve


def edges(root, file, **kw):
    text = (root / file).read_text(encoding="utf-8")
    return resolve(file, text, root=root, **{"dialect": "claude", **kw})


def test_imports_never_leave_root(tmp_path):
    root = repo_factory.make("imports", tmp_path / "repo")
    got = {e.target: e for e in edges(root, "CLAUDE.md")}
    assert got["README.md"].status == "ok"
    assert got["~/home-notes.md"].status == "home"
    assert got["../outside.md"].status == "outside-root"
    assert "ignored.md" not in got and "also-ignored.md" not in got  # code fence and code span
    assert not any("example.com" in t for t in got)
    # absolute and Windows-absolute targets are never read either
    (root / "x.md").write_text("@/etc/passwd @C:\\Users\\x\\y.md @docs/../../up.md\n", encoding="utf-8")
    assert {e.status for e in edges(root, "x.md")} == {"absolute", "outside-root"}


def test_imports_cycle_and_depth(tmp_path):
    root = repo_factory.make("imports", tmp_path / "repo")
    es = edges(root, "docs/cyc-a.md")
    assert [(e.target, e.depth, e.status) for e in es] == [("docs/cyc-b.md", 1, "ok"), ("docs/cyc-a.md", 2, "cycle")]
    chain = [(e.target, e.depth, e.status) for e in edges(root, "hops/h1.md")]
    assert chain == [
        ("hops/h2.md", 1, "ok"),
        ("hops/h3.md", 2, "ok"),
        ("hops/h4.md", 3, "ok"),
        ("hops/h5.md", 4, "ok"),
        ("hops/h6.md", 5, "too-deep"),
    ]
    # Claude Code stops after four hops from the loaded file
    (root / "top.md").write_text("@hops/h1.md\n", encoding="utf-8")
    deep = {e.target: e.status for e in edges(root, "top.md")}
    assert deep["hops/h4.md"] == "ok" and deep["hops/h5.md"] == "too-deep" and "hops/h6.md" not in deep
    gem = {e.target: e.status for e in edges(root, "top.md", dialect="gemini")}  # other dialects use max_depth (5)
    assert gem["hops/h5.md"] == "ok" and gem["hops/h6.md"] == "too-deep"


def test_import_dialects(tmp_path):
    (tmp_path / "AGENTS.md").write_text("@a.md and @[Label](b.md)\n", encoding="utf-8")
    (tmp_path / "GEMINI.md").write_text("@a.md\n", encoding="utf-8")
    (tmp_path / "a.md").write_text("x\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("y\n", encoding="utf-8")
    assert [e.target for e in edges(tmp_path, "AGENTS.md", dialect="antigravity")] == ["b.md"]
    assert [e.target for e in edges(tmp_path, "AGENTS.md", dialect="copilot-cli")] == ["a.md"]
    assert edges(tmp_path, "GEMINI.md", dialect="copilot-cli") == []  # not one of the three files
