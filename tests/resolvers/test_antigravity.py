from pathlib import Path

from resolver_support import act, build, codes, put, run, state

RULE = "---\ntrigger: always_on\n---\n"


def test_antigravity_truncates_over_24000_bytes(tmp_path):
    root = build(tmp_path, {
        "AGENTS.md": "x" * 24_001,
        "GEMINI.md": "y" * 24_000,  # exactly the limit: fine
        ".agents/AGENTS.md": "é" * 12_001,  # bytes, not characters: 24 002 bytes
        ".agents/rules/inc.md": RULE + "@[big](../../docs/big.md)\n",  # small itself; over the limit once the include is expanded (paths resolve from the rule's directory)
        "docs/big.md": "---\nignored: frontmatter\n---\n" + "z" * 24_000,
        ".agents/rules/small.md": RULE + "short\n",
    })
    acts, view = run(root, "antigravity")
    hits = {f.path: f for f in view.findings if f.code == "truncated:antigravity"}
    assert sorted(hits) == [".agents/AGENTS.md", ".agents/rules/inc.md", "AGENTS.md"]
    assert "byte offset 24000" in hits["AGENTS.md"].detail
    assert state(acts, "AGENTS.md") == ["always"] and state(acts, "docs/big.md") == ["always"]  # still loaded, only cut
    put(tmp_path / "home", ".gemini/GEMINI.md", "u" * 24_001)  # a global file too
    _, view = run(root, "antigravity", home=tmp_path / "home")
    cut = [f.path for f in view.findings if f.code == "truncated:antigravity" and Path(f.path).is_absolute()]
    assert len(cut) == 1 and cut[0].endswith("/.gemini/GEMINI.md")


def test_antigravity_invalid_trigger_discarded(tmp_path):
    r = ".agents/rules/"
    root = build(tmp_path, {
        r + "none.md": "No frontmatter.\n",
        r + "camel.md": "---\ntrigger: alwaysOn\n---\nX\n",
        r + "list.md": "---\ntrigger: [always_on]\n---\nX\n",
        r + "broken.md": "---\ntrigger: always_on\nX\n",
        r + "on.md": RULE + "On.\n",
        r + "decide.md": "---\ntrigger: model_decision\ndescription: when editing the API\n---\nD\n",
        r + "nodesc.md": "---\ntrigger: model_decision\n---\nD\n",
        r + "glob.md": '---\ntrigger: glob\nglobs: "src/**/*.ts"\n---\nG\n',
        r + "noglobs.md": "---\ntrigger: glob\n---\nG\n",
        r + "badglobs.md": "---\ntrigger: glob\nglobs: ./\n---\nG\n",
        r + "manual.md": "---\ntrigger: manual\n---\nM\n",
        r + "sub/nested.md": RULE + "Nested.\n",
        ".agent/rules/legacy.md": RULE + "Legacy.\n",
        ".agent/rules/legacy-bad.md": "---\ntrigger: nope\n---\nX\n",
    })
    acts, view = run(root, "antigravity")
    got = {a.file: (a.state, a.reason) for a in acts}
    discarded = ("not-loaded", "antigravity-rule-discarded")
    assert got == {
        r + "none.md": discarded, r + "camel.md": discarded, r + "list.md": discarded, r + "broken.md": discarded,
        r + "on.md": ("always", None),
        r + "decide.md": ("on-demand", None), r + "nodesc.md": discarded,
        r + "glob.md": ("scoped", None), r + "noglobs.md": discarded, r + "badglobs.md": ("scoped", "frontmatter-scope-unusable"),
        r + "manual.md": ("manual", None),
        r + "sub/nested.md": ("not-loaded", "nested-rule"),  # the rules directory is flat
        ".agent/rules/legacy.md": ("always", None), ".agent/rules/legacy-bad.md": discarded,
    }
    found = [f.path for f in view.findings if f.code == "antigravity-rule-discarded"]
    assert sorted(found) == sorted(f for f, v in got.items() if v == discarded)
    assert all(a.state != "always" for a in acts if a.reason)  # nothing malformed ever reaches always
    acts, _ = run(root, "antigravity", touched=("src/app/x.ts",))
    assert act(acts, r + "glob.md").reason == "matches-touched"


def test_antigravity_nothing_below_workspace(tmp_path):
    root = build(tmp_path, {
        "AGENTS.md": "r\n", ".agents/rules/root.md": RULE + "root rule\n",
        "pkg/AGENTS.md": "p\n", "pkg/.agents/GEMINI.md": "pg\n",
        "pkg/sub/GEMINI.md": "s\n", "pkg/sub/.agents/rules/r.md": RULE + "below\n",
        "other/AGENTS.md": "o\n",
    })
    acts, _ = run(root, "antigravity", cwd=root / "pkg", touched=("pkg/sub/file.py",))  # editing a file below the workspace loads nothing new
    assert [(a.file, a.state) for a in acts if a.state != "not-loaded"] == [
        ("AGENTS.md", "always"), (".agents/rules/root.md", "always"), ("pkg/AGENTS.md", "always"), ("pkg/.agents/GEMINI.md", "always"),
    ]  # from the repo root down to the workspace
    assert [(act(acts, f).state, act(acts, f).reason) for f in ("pkg/sub/GEMINI.md", "pkg/sub/.agents/rules/r.md")] == [("not-loaded", "below-workspace")] * 2
    assert (act(acts, "other/AGENTS.md").state, act(acts, "other/AGENTS.md").reason) == ("not-loaded", "off-path")
    acts, _ = run(root, "antigravity", cwd=root / "pkg" / "sub")  # opening the sub folder as the workspace is what loads them
    assert state(acts, "pkg/sub/GEMINI.md") == ["always"] and state(acts, "pkg/sub/.agents/rules/r.md") == ["always"]


def test_antigravity_at_label_inlines_at_file_does_not(tmp_path):
    root = build(tmp_path, {
        "AGENTS.md": "Style: @[style](docs/style.md)\nAlso @docs/other.md and @[home](~/x.md) and @[abs](/etc/hosts)\n",
        ".agents/rules/m.md": "---\ntrigger: manual\n---\n@[m](../../docs/m.md)\n",
        "docs/style.md": "S\n", "docs/other.md": "O\n", "docs/m.md": "M\n",
    })
    acts, view = run(root, "antigravity")
    assert [(a.file, a.state, a.via) for a in acts if a.file == "docs/style.md"] == [("docs/style.md", "always", "AGENTS.md")]
    assert state(acts, "docs/other.md") == []  # `@file` is not inlined
    assert [(a.state, a.via) for a in acts if a.file == "docs/m.md"] == [("manual", ".agents/rules/m.md")]  # an include follows its parent's state
    assert {"import-home", "import-outside-root"} <= set(codes(view))


def test_antigravity_global_files_are_user_level(tmp_path):
    home = tmp_path / "home"
    g = ".gemini/"
    put(home, g + "AGENTS.md", "a\n")
    put(home, g + "config/GEMINI.md", "c\n")
    put(home, g + "config/rules/on.md", RULE + "On.\n")
    put(home, g + "config/rules/bad.md", "No frontmatter.\n")
    put(home, g + "config/rules/sub/n.md", RULE + "Nested.\n")
    root = build(tmp_path, {"AGENTS.md": "p\n"})
    acts, view = run(root, "antigravity", home=home)
    user = {Path(a.file).relative_to(home).as_posix(): (a.state, a.reason) for a in acts if Path(a.file).is_absolute()}
    assert user == {
        g + "AGENTS.md": ("always", "user"), g + "config/GEMINI.md": ("always", "user"), g + "config/rules/on.md": ("always", "user"),
        g + "config/rules/bad.md": ("not-loaded", "antigravity-rule-discarded"), g + "config/rules/sub/n.md": ("not-loaded", "nested-rule"),
    }
    assert state(acts, "AGENTS.md") == ["always"] and sum(f.code == "antigravity-rule-discarded" for f in view.findings) == 1


def test_antigravity_at_label_plus_native_counts_twice(tmp_path):
    root = build(tmp_path, {
        "AGENTS.md": "Rules.\n",
        "GEMINI.md": "See @[agents](AGENTS.md)\n",
        ".agents/rules/r.md": "---\ntrigger: manual\n---\nAlso @[agents](../../AGENTS.md)\n",
    })
    acts, view = run(root, "antigravity")
    assert [(a.file, a.state, a.via, a.reason, a.dup_of) for a in acts] == [
        ("AGENTS.md", "always", None, None, None),
        ("GEMINI.md", "always", None, None, None),
        ("AGENTS.md", "always", "GEMINI.md", "double-load", None),  # kept, flagged, not a de-duplicated copy
        (".agents/rules/r.md", "manual", None, None, None),
        ("AGENTS.md", "manual", ".agents/rules/r.md", "double-load", None),  # an include in a rule follows the rule's state
    ]
    assert [(f.code, f.path, f.severity) for f in view.findings] == [("double-load", "AGENTS.md", "warn")] * 2
    (root / ".agents" / "rules" / "r.md").unlink()  # the other order: the import comes first, the native load second
    put(root, "AGENTS.md", "Rules. @[g](GEMINI.md)\n")
    put(root, "GEMINI.md", "Plain.\n")
    acts, view = run(root, "antigravity")
    assert [(a.file, a.via, a.reason) for a in acts] == [("AGENTS.md", None, None), ("GEMINI.md", "AGENTS.md", None), ("GEMINI.md", None, "double-load")]
    assert codes(view) == ["double-load"]
