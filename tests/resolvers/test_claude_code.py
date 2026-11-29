import pytest
import repo_factory
from onemanband.surfaces import RESOLVERS, ResolveContext
from onemanband.view import ProjectView


def put(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def run(root, cwd=None, **kw):
    view = ProjectView.from_disk(root, home=root.parent)
    ctx = ResolveContext(cwd=cwd or root, env={"HOME": str(root.parent / "nohome")}, platform="linux", **kw)
    return RESOLVERS["claude-code"](view, ctx), view


def state(acts, f):
    return [a.state for a in acts if a.file == f]


def codes(view):
    return [f.code for f in view.findings]


@pytest.fixture
def trap(tmp_path):
    root = repo_factory.make("claude-trap", tmp_path / "repo")
    return root, tmp_path / "CLAUDE.md", root / "CLAUDE.local.md"


def test_claude_reads_agents_md_without_claude_md(trap):
    root, parent, local = trap
    parent.unlink()
    local.unlink()
    acts, view = run(root)
    assert state(acts, "AGENTS.md") == ["always"]
    assert "claude-agents-md-suppressed" not in codes(view)


def test_claude_local_md_blocks_agents_md(trap):
    root, parent, _ = trap
    parent.unlink()
    acts, view = run(root)
    assert state(acts, "CLAUDE.local.md") == ["always"]
    assert state(acts, "AGENTS.md") == ["not-loaded"]
    assert "claude-agents-md-suppressed" in codes(view)
    assert not any(a.file.endswith(("AGENTS.local.md", "AGENTS.override.md")) for a in acts)


def test_parent_claude_md_blocks_agents_md(trap):
    root, parent, local = trap
    local.unlink()
    acts, view = run(root)
    assert state(acts, "AGENTS.md") == ["not-loaded"]
    f = next(f for f in view.findings if f.code == "claude-agents-md-suppressed")
    assert parent.resolve().as_posix() in f.detail  # the blocker lives outside the repository
    acts, _ = run(root, claude_mode="claude-md-and-agents-md")  # the user-level setting restores it
    assert state(acts, "AGENTS.md") == ["always"]


def test_claude_md_and_agents_md_mode_dedupes_import(trap):
    root, parent, local = trap
    parent.unlink()
    local.unlink()
    put(root, "CLAUDE.md", "@AGENTS.md\n")
    acts, _ = run(root, claude_mode="claude-md-and-agents-md")
    assert [(a.file, a.state, a.via) for a in acts if a.file == "AGENTS.md"] == [("AGENTS.md", "always", "CLAUDE.md")]
    assert [a.order for a in acts] == list(range(len(acts)))
    acts, view = run(root)  # default mode: the import still loads it, once, so nothing is suppressed
    assert [(a.state, a.via) for a in acts if a.file == "AGENTS.md"] == [("always", "CLAUDE.md")]
    assert "claude-agents-md-suppressed" not in codes(view)


def test_claude_rules_paths_scoped(trap):
    root, parent, local = trap
    parent.unlink()
    local.unlink()
    put(root, ".claude/rules/always.md", "Plain.\n")
    put(root, ".claude/rules/api/scoped.md", "---\npaths:\n  - src/api/**\n---\nBody.\n")
    put(root, ".claude/rules/empty.md", "---\npaths:\n---\nBody.\n")
    put(root, ".claude/rules/dot.md", "---\npaths: ./\n---\nBody.\n")
    put(root, ".claude/rules/broken.md", "---\npaths: [src\nBody.\n")
    acts, view = run(root)
    assert state(acts, ".claude/rules/always.md") == ["always"]
    assert state(acts, ".claude/rules/api/scoped.md") == ["scoped"]
    for bad in ("empty", "dot", "broken"):  # a malformed scope is never widened to always
        assert state(acts, f".claude/rules/{bad}.md") == ["scoped"]
    assert codes(view).count("frontmatter-scope-unusable") == 2 and "frontmatter-broken" in codes(view)


def test_claude_import_depth_four(tmp_path):
    root = repo_factory.make("imports", tmp_path / "repo")
    acts, view = run(root)
    assert [state(acts, f"hops/h{i}.md") for i in range(1, 7)] == [["always"]] * 4 + [["not-loaded"]] + [[]]
    assert next(a for a in acts if a.file == "hops/h5.md").reason == "import-too-deep"
    assert next(a for a in acts if a.file == "hops/h2.md").via == "hops/h1.md"
    got = codes(view)
    assert "import-too-deep" in got and "import-cycle" in got and "import-home" in got and "import-outside-root" in got
    assert state(acts, "README.md") == ["always"] and state(acts, "docs/cyc-b.md") == ["always"]
    assert state(acts, "AGENTS.md") == []


def test_claude_html_comments_stripped(trap):
    root, parent, _ = trap
    parent.unlink()
    put(root, "CLAUDE.local.md", "<!-- note to self -->\n\nReal rule.\n\n<!-- another\nspans lines -->\n")
    _, view = run(root)
    f = next(f for f in view.findings if f.code == "html-comment-stripped")
    assert (f.path, f.detail.split()[0]) == ("CLAUDE.local.md", "2")


def test_claude_md_excludes(trap):
    root, parent, _ = trap
    parent.unlink()
    put(root, "CLAUDE.md", "Rules.\n")
    put(root, ".claude/settings.local.json", '{"claudeMdExcludes": ["**/CLAUDE.local.md"]}')
    acts, view = run(root)
    assert state(acts, "CLAUDE.local.md") == ["not-loaded"] and state(acts, "CLAUDE.md") == ["always"]
    assert next(a for a in acts if a.file == "CLAUDE.local.md").reason == "claudeMdExcludes"
    put(root, ".claude/settings.local.json", '{"claudeMdExcludes": ["**/CLAUDE.local.md"],}')  # not strict JSON
    acts, view = run(root)
    assert state(acts, "CLAUDE.local.md") == ["always"] and "settings-json-invalid" in codes(view)


def test_claude_nested_files_are_on_demand_and_links_are_skipped(trap):
    root, parent, local = trap
    parent.unlink()
    local.unlink()
    put(root, "pkg/CLAUDE.md", "Nested.\n")
    acts, _ = run(root)
    assert state(acts, "pkg/CLAUDE.md") == ["on-demand"]
    acts, _ = run(root, cwd=root / "pkg")
    assert state(acts, "pkg/CLAUDE.md") == ["always"]
    try:  # the link must carry an instruction-file name: a link under any other name is not a candidate and is never reported
        (root / "other").mkdir()
        (root / "other" / "CLAUDE.md").symlink_to(root / "AGENTS.md")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    _, view = run(root)
    assert "link" in codes(view)


def test_home_claude_md_blocks_agents_md(tmp_path):
    home = tmp_path / "home"
    root = repo_factory.make("claude-trap", home / "repo")  # the PARENT file lands in `home`; remove it so only .claude/CLAUDE.md blocks
    (home / "CLAUDE.md").unlink()
    (root / "CLAUDE.local.md").unlink()
    put(home, ".claude/CLAUDE.md", "User level.\n")
    acts, view = run(root)
    assert state(acts, "AGENTS.md") == ["not-loaded"]
    f = next(f for f in view.findings if f.code == "claude-agents-md-suppressed")
    assert (home / ".claude" / "CLAUDE.md").resolve().as_posix() in f.detail
