import pytest
from onemanband.registry import load_registry
from resolver_support import act, build, codes, put, run, state

R = ".cursor/rules/"


def test_cursor_mdc_modes(tmp_path):
    root = build(tmp_path, {
        R + "always.mdc": "---\nalwaysApply: true\n---\nA\n",
        R + "scoped.mdc": '---\nglobs: "src/**/*.ts, tests/**"\n---\nS\n',
        R + "smart.mdc": "---\ndescription: Use when editing the API\nalwaysApply: false\n---\nD\n",
        R + "blank.mdc": "---\ndescription: Cursor writes an empty globs line\nglobs:\nalwaysApply: false\n---\nB\n",
        R + "manual.mdc": "Plain body, no frontmatter.\n",
        R + "manual2.mdc": "---\nalwaysApply: false\n---\nM\n",
        R + "frontend/nested.mdc": '---\nglobs: ["web/**"]\n---\nN\n',
        R + "badglobs.mdc": "---\nglobs: ./\nalwaysApply: false\n---\nX\n",
        R + "quoted.mdc": '---\nalwaysApply: "true"\n---\nQ\n',
        R + "broken.mdc": "---\nglobs: [src\nQ\n",
    })
    acts, view = run(root, "cursor", touched=("src/app/x.ts",))
    got = {a.file[len(R):]: (a.state, a.reason) for a in acts if a.file.startswith(R)}
    assert got == {
        "always.mdc": ("always", None),
        "scoped.mdc": ("scoped", "matches-touched"),  # the second item of the comma list matches nothing, the first matches
        "smart.mdc": ("on-demand", None),
        "blank.mdc": ("on-demand", None),  # an empty `globs:` is no globs
        "manual.mdc": ("manual", None),
        "manual2.mdc": ("manual", None),
        "frontend/nested.mdc": ("scoped", None),
        "badglobs.mdc": ("scoped", "frontmatter-scope-unusable"),  # malformed: narrowest state, never always
        "quoted.mdc": ("manual", None),  # "true" in quotes is not the boolean
        "broken.mdc": ("manual", "frontmatter-broken"),
    }
    assert codes(view).count("frontmatter-scope-unusable") == 2 and codes(view).count("frontmatter-broken") == 1
    assert [a.file for a in acts if a.state == "always"] == [R + "always.mdc"]


def test_cursor_md_in_rules_ignored(tmp_path):
    root = build(tmp_path, {R + "style.md": "---\nalwaysApply: true\n---\nLooks like a rule.\n", R + "ok.mdc": "---\nalwaysApply: true\n---\nok\n",
                            "pkg/.cursor/rules/n.md": "x\n"})
    acts, view = run(root, "cursor")
    a = act(acts, R + "style.md")
    assert (a.state, a.reason) == ("not-loaded", "mdc-ignored")
    assert state(acts, R + "ok.mdc") == ["always"]
    assert sorted(f.path for f in view.findings if f.code == "mdc-ignored") == [R + "style.md", "pkg/.cursor/rules/n.md"]


def test_cursor_agents_md_nested_first_and_legacy_files_unverified(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "r\n", "pkg/AGENTS.md": "n\n", "pkg/deep/AGENTS.md": "d\n", "CLAUDE.md": "c\n", ".cursorrules": "legacy\n",
                            "pkg/CLAUDE.md": "x\n"})
    acts, _ = run(root, "cursor", cwd=root / "pkg")
    assert [state(acts, f) for f in ("AGENTS.md", "pkg/AGENTS.md", "pkg/deep/AGENTS.md")] == [["always"], ["always"], ["on-demand"]]
    order = {a.file: a.order for a in acts}
    assert order["pkg/deep/AGENTS.md"] < order["pkg/AGENTS.md"] < order["AGENTS.md"]  # earlier wins, so the more specific file comes first
    assert load_registry().surface("cursor")["precedence"] == "earlier-wins"
    assert {f: (act(acts, f).state, act(acts, f).reason) for f in ("CLAUDE.md", ".cursorrules")} == {"CLAUDE.md": ("always", "unverified"), ".cursorrules": ("always", "unverified")}
    assert state(acts, "pkg/CLAUDE.md") == []  # only the root CLAUDE.md (Cursor CLI)
    assert [a.order for a in acts] == list(range(len(acts)))


def test_cursor_nested_rules_dir_is_never_always(tmp_path):
    always = "---\nalwaysApply: true\n---\nA\n"
    root = build(tmp_path, {R + "root.mdc": always, "pkg/" + R + "nested.mdc": always, "pkg/" + R + "scoped.mdc": '---\nglobs: "*.ts"\n---\nS\n'})
    for cwd in (root, root / "pkg"):  # not even with the working directory inside the package
        acts, _ = run(root, "cursor", cwd=cwd)
        assert act(acts, R + "root.mdc").state == "always"
        nested = act(acts, "pkg/" + R + "nested.mdc")
        assert (nested.state, nested.reason) == ("on-demand", "unverified")  # a nested rules directory must not become global
        assert act(acts, "pkg/" + R + "scoped.mdc").state == "scoped"


def test_cursorrules_directory_is_unreadable_finding(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    assert codes(run(root, "cursor")[1]) == []  # a missing .cursorrules is not a finding
    (root / ".cursorrules").mkdir()
    acts, view = run(root, "cursor")
    assert [(f.code, f.path, f.severity) for f in view.findings] == [("unreadable", ".cursorrules", "warn")]
    assert state(acts, ".cursorrules") == [] and state(acts, "AGENTS.md") == ["always"]  # nothing is loaded from it, nothing else is lost


def test_cursorrules_oversized_is_finding(tmp_path):
    root = build(tmp_path, {".cursorrules": "x" * (1_048_576 + 1)})
    acts, view = run(root, "cursor")
    assert [(f.code, f.path) for f in view.findings] == [("oversized", ".cursorrules")] and state(acts, ".cursorrules") == []
    put(root, ".cursorrules", ("x" * 1023 + "\n") * 1024)  # exactly the cap is read (in lines: one line over 100 000 characters is skipped too)
    acts, view = run(root, "cursor")
    assert codes(view) == [] and state(acts, ".cursorrules") == ["always"]


def test_cursorrules_symlink_is_link_finding(tmp_path):
    root = build(tmp_path, {"real.txt": "legacy\n"})
    try:
        (root / ".cursorrules").symlink_to(root / "real.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    acts, view = run(root, "cursor")
    assert [(f.code, f.path) for f in view.findings] == [("link", ".cursorrules")] and state(acts, ".cursorrules") == []
