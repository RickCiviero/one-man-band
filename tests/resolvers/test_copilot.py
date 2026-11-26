from pathlib import Path

from onemanband.registry import load_registry
from onemanband.surfaces import RESOLVERS
from resolver_support import act, build, codes, put, run, state

REPO_WIDE = ".github/copilot-instructions.md"


def test_every_tier1_surface_has_a_resolver():
    assert set(load_registry().ids(1)) <= set(RESOLVERS)


def test_copilot_vscode_reads_both_repo_files(tmp_path):
    same = "Use tabs.\n"
    root = build(tmp_path, {REPO_WIDE: same, "AGENTS.md": same, "CLAUDE.md": "c\n", "GEMINI.md": "g\n", "pkg/AGENTS.md": "n\n"})
    put(tmp_path / "home", ".copilot/copilot-instructions.md", "mine\n")
    acts, _ = run(root, "copilot-vscode", home=tmp_path / "home")
    assert state(acts, REPO_WIDE) == ["always"] and state(acts, "AGENTS.md") == ["always"]
    assert state(acts, "CLAUDE.md") == [] and state(acts, "GEMINI.md") == []  # the Copilot harness does not read them
    assert all(a.dup_of is None for a in acts)  # de-duplication is unverified here, so identical copies both count
    assert state(acts, "pkg/AGENTS.md") == ["on-demand"]
    assert [(Path(a.file).name, a.state) for a in acts if a.reason == "user"] == [("copilot-instructions.md", "always")]
    assert state(run(root, "copilot-vscode", touched=("pkg/x.py",))[0], "pkg/AGENTS.md") == ["always"]  # on the path of a file worked on
    assert state(run(root, "copilot-vscode", cwd=root / "pkg")[0], "pkg/AGENTS.md") == ["always"]


def test_copilot_cli_reads_claude_and_gemini_md(tmp_path):
    root = build(tmp_path, {REPO_WIDE: "r\n", "AGENTS.md": "a\n", "CLAUDE.md": "c\n", ".claude/CLAUDE.md": "dc\n", "GEMINI.md": "g\n",
                            "pkg/CLAUDE.md": "pc\n", "pkg/sub/GEMINI.md": "sg\n", "other/AGENTS.md": "o\n"})
    acts, _ = run(root, "copilot-cli")
    for f in (REPO_WIDE, "AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md", "GEMINI.md"):
        assert state(acts, f) == ["always"]
    assert [state(acts, f) for f in ("pkg/CLAUDE.md", "pkg/sub/GEMINI.md", "other/AGENTS.md")] == [["on-demand"]] * 3
    assert [a.order for a in acts] == list(range(len(acts)))
    acts, _ = run(root, "copilot-cli", cwd=root / "pkg" / "sub")  # the root, the directories between and the working directory
    assert state(acts, "pkg/CLAUDE.md") == ["always"] and state(acts, "pkg/sub/GEMINI.md") == ["always"]
    assert state(acts, "other/AGENTS.md") == ["on-demand"]
    acts, _ = run(root, "copilot-cli", touched=("other/deep/f.py",))  # the directories on the path of a file being worked on
    assert state(acts, "other/AGENTS.md") == ["always"] and state(acts, "pkg/CLAUDE.md") == ["on-demand"]


def test_copilot_cli_identical_copies_deduped(tmp_path):
    root = build(tmp_path, {REPO_WIDE: "Use tabs.\nBe kind.\n", "AGENTS.md": "Use tabs.\nBe kind.\n", ".claude/CLAUDE.md": "Use tabs.\nBe kind. \n", "GEMINI.md": "g\n"})
    put(root, "CLAUDE.md", b"\xef\xbb\xbfUse tabs.\r\nBe kind.\r\n")  # the same text: only the BOM and the line endings differ
    acts, _ = run(root, "copilot-cli")
    assert [(a.file, a.dup_of) for a in acts] == [
        (REPO_WIDE, None), ("AGENTS.md", REPO_WIDE), ("CLAUDE.md", REPO_WIDE), (".claude/CLAUDE.md", None), ("GEMINI.md", None),
    ]  # a trailing space is a real difference
    assert state(acts, "CLAUDE.md") == ["always"]  # still a standard location; the tool loads the text once
    reg = load_registry()
    assert reg.surface("copilot-cli")["dedupe_identical"] is True
    for sid in ("copilot-vscode", "copilot-github"):  # dedupe_identical is null: copies count as duplicates
        assert reg.surface(sid)["dedupe_identical"] is None
        assert all(a.dup_of is None for a in run(root, sid)[0])


def test_copilot_cli_include_only_in_three_files(tmp_path):
    root = build(tmp_path, {
        "AGENTS.md": "See @docs/a.md and @/etc/hosts and @~/notes.md\n",
        "GEMINI.md": "See @docs/g.md\n",
        ".github/instructions/x.instructions.md": '---\napplyTo: "**"\n---\nSee @docs/i.md\n',
        "docs/a.md": "A\n", "docs/g.md": "G\n", "docs/i.md": "I\n",
    })
    acts, view = run(root, "copilot-cli")
    assert [(a.file, a.state, a.via) for a in acts if a.file == "docs/a.md"] == [("docs/a.md", "always", "AGENTS.md")]
    assert state(acts, "docs/g.md") == [] and state(acts, "docs/i.md") == []  # GEMINI.md and *.instructions.md are not expanded
    assert {"import-outside-root", "import-home"} <= set(codes(view))  # never absolute, never ~/
    for sid in ("copilot-vscode", "copilot-github"):  # no include syntax on the other surfaces
        assert state(run(root, sid)[0], "docs/a.md") == []


def test_copilot_apply_to_comma_globs(tmp_path):
    d = ".github/instructions/"
    root = build(tmp_path, {
        d + "ts.instructions.md": '---\napplyTo: "**/*.ts, **/*.tsx"\n---\nTS\n',
        d + "braces.instructions.md": '---\napplyTo: "src/{a,b}/**"\n---\nB\n',
        d + "bad.instructions.md": '---\napplyTo: ", ,"\n---\nBad\n',
        d + "none.instructions.md": "---\ndescription: no applyTo\n---\nNone\n",
    })
    acts, view = run(root, "copilot-cli", touched=("web/App.tsx",))
    assert [(a.state, a.reason) for a in (act(acts, d + "ts.instructions.md"),)] == [("scoped", "matches-touched")]  # the second glob of the list
    assert (act(acts, d + "braces.instructions.md").state, act(acts, d + "braces.instructions.md").reason) == ("scoped", None)  # the comma inside {} is not a separator
    assert (act(acts, d + "bad.instructions.md").state, act(acts, d + "bad.instructions.md").reason) == ("scoped", "frontmatter-scope-unusable")  # never widened
    assert (act(acts, d + "none.instructions.md").state, act(acts, d + "none.instructions.md").reason) == ("manual", "no-applyTo")
    assert codes(view) == ["frontmatter-scope-unusable"]
    acts, _ = run(root, "copilot-cli", touched=("src/b/x.go", "docs/readme.md"))
    assert act(acts, d + "braces.instructions.md").reason == "matches-touched" and act(acts, d + "ts.instructions.md").reason is None
    assert all(a.state != "always" for a in acts)


def test_copilot_path_specific_malformed_never_widens(tmp_path):
    d = ".github/instructions/"
    root = build(tmp_path, {
        d + "unclosed.instructions.md": "---\napplyTo: src/**\nBody\n",
        d + "wrongtype.instructions.md": "---\napplyTo: true\n---\nBody\n",
        d + "dots.instructions.md": '---\napplyTo: "./"\n---\nBody\n',
        d + "notes.md": "not an instructions file\n",
        d + "sub/deep.instructions.md": '---\napplyTo: "lib/**"\n---\nDeep\n',
    })
    put(tmp_path / "home", ".copilot/instructions/mine.instructions.md", '---\napplyTo: "**/*.py"\n---\nMine\n')
    acts, view = run(root, "copilot-vscode", home=tmp_path / "home")
    for f in ("unclosed", "wrongtype", "dots"):
        assert act(acts, f"{d}{f}.instructions.md").state == "scoped"
    assert state(acts, d + "notes.md") == [] and state(acts, d + "sub/deep.instructions.md") == ["scoped"]
    assert codes(view).count("frontmatter-scope-unusable") == 2 and "frontmatter-broken" in codes(view)
    assert [(Path(a.file).name, a.state) for a in acts if a.reason == "user"] == [("mine.instructions.md", "scoped")]


def test_instructions_only_ignores_agents_md(tmp_path):
    root = build(tmp_path, {REPO_WIDE: "r\n", "AGENTS.md": "a\n", "CLAUDE.md": "c\n", "pkg/AGENTS.md": "n\n",
                            ".github/instructions/ts.instructions.md": '---\napplyTo: "**/*.ts"\n---\nTS\n'})
    acts, _ = run(root, "copilot-instructions-only")
    assert [a.file for a in acts if a.state == "always"] == [REPO_WIDE]
    assert not any(a.file.endswith(("AGENTS.md", "CLAUDE.md")) for a in acts)  # it does not read them: the mirror is needed
    assert state(acts, ".github/instructions/ts.instructions.md") == ["not-loaded"]  # path-specific files: Visual Studio, JetBrains and Xcode only
    acts, _ = run(root, "copilot-instructions-only", opts={"with_path_specific": True})
    assert state(acts, ".github/instructions/ts.instructions.md") == ["scoped"]
    assert not any(a.file.endswith("AGENTS.md") for a in acts)


def test_malformed_files_never_crash_a_task7_resolver(tmp_path):
    bad = ["---\n", "---\n---\n", "---\napplyTo: [\n---\n", "---\n: x\n---\n", "---\napplyTo: &a x\n---\n", "﻿---\ntrigger: manual\n---\n",
           "---\nglobs: {a\n---\n", "---\ntrigger: glob\nglobs: [1, 2]\n---\n", "@[x](", "@", "\x00\x01"]
    files = {".gemini/settings.json": "{", ".github/copilot-instructions.md": "@a.md @a.md @[a](a.md)"}
    for i, b in enumerate(bad):
        for rel in (f".github/instructions/{i}.instructions.md", f".cursor/rules/{i}.mdc", f".agents/rules/{i}.md", f"d{i}/AGENTS.md", f"d{i}/GEMINI.md", f"d{i}/CLAUDE.md"):
            files[rel] = b
    root = build(tmp_path, files)
    always = {  # the only files that reach `always`, with their reasons: a malformed rule or instructions file is never among them
        "copilot-vscode": [(REPO_WIDE, None), ("d3/AGENTS.md", None)],
        "copilot-cli": [(REPO_WIDE, None), ("d3/AGENTS.md", None), ("d3/CLAUDE.md", "identical-copy"), ("d3/GEMINI.md", "identical-copy")],
        "copilot-github": [(REPO_WIDE, None)],
        "copilot-instructions-only": [(REPO_WIDE, None)],
        "cursor": [("d3/AGENTS.md", None)],
        "gemini-cli": [("d3/GEMINI.md", None)],
        "antigravity": [("d3/AGENTS.md", None), ("d3/GEMINI.md", None)],
    }
    for sid, expected in always.items():
        acts, _ = run(root, sid, cwd=root / "d3")
        assert [a.order for a in acts] == list(range(len(acts)))
        assert [(a.file, a.reason) for a in acts if a.state == "always"] == expected


def test_copilot_cli_import_plus_native_counts_twice(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "Shared rules.\n", "CLAUDE.md": "See @AGENTS.md\n", "GEMINI.md": "g\n"})
    acts, view = run(root, "copilot-cli")
    assert [(a.file, a.via, a.reason, a.dup_of) for a in acts] == [
        ("AGENTS.md", None, None, None),
        ("CLAUDE.md", None, None, None),
        ("AGENTS.md", "CLAUDE.md", "double-load", None),  # the import is kept and flagged; it is not a de-duplicated copy
        ("GEMINI.md", None, None, None),
    ]
    hits = [f for f in view.findings if f.code == "double-load"]
    assert [(f.path, f.severity) for f in hits] == [("AGENTS.md", "warn")] and "CLAUDE.md" in hits[0].detail
    put(root, REPO_WIDE, "Also @../AGENTS.md\n")  # the other order: the import is read first, the native load second
    acts, view = run(root, "copilot-cli")
    assert [(a.file, a.via, a.reason) for a in acts if a.file == "AGENTS.md"] == [
        ("AGENTS.md", REPO_WIDE, None), ("AGENTS.md", None, "double-load"), ("AGENTS.md", "CLAUDE.md", "double-load"),
    ]
    assert codes(view).count("double-load") == 2
    for sid in ("copilot-vscode", "copilot-github"):  # no include syntax there: nothing is imported, nothing is read twice
        acts, view = run(root, sid)
        assert "double-load" not in codes(view) and [a.file for a in acts].count("AGENTS.md") == 1


def test_copilot_cli_expands_include_in_claude_md(tmp_path):
    root = build(tmp_path, {"CLAUDE.md": "Style: @docs/style.md\n", "docs/style.md": "Style.\n", ".claude/CLAUDE.md": "Notes: @notes.md\n", ".claude/notes.md": "Notes.\n"})
    acts, view = run(root, "copilot-cli")
    assert [(a.file, a.state, a.via, a.reason) for a in acts if a.via] == [
        ("docs/style.md", "always", "CLAUDE.md", None), (".claude/notes.md", "always", ".claude/CLAUDE.md", None),  # relative to the importing file
    ]
    assert "double-load" not in codes(view)


def test_copilot_cli_expands_include_in_copilot_instructions(tmp_path):
    root = build(tmp_path, {REPO_WIDE: "Rules: @../docs/rules.md\n", "docs/rules.md": "Rules.\n"})
    acts, view = run(root, "copilot-cli")
    assert [(a.file, a.state, a.via) for a in acts] == [(REPO_WIDE, "always", None), ("docs/rules.md", "always", REPO_WIDE)]
    assert codes(view) == []
