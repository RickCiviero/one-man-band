import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from onemanband.registry import SURFACE_IDS, TIER3, load_registry
from onemanband.scope import glob_match
from onemanband.surfaces import RESOLVERS, ResolveContext
from onemanband.view import ProjectView
from resolver_support import act, build, codes, put, run, state

ZED_LIST = [".rules", ".cursorrules", ".windsurfrules", ".clinerules", ".github/copilot-instructions.md", "AGENT.md", "AGENTS.md", "CLAUDE.md", "GEMINI.md"]
BIG = "x" * (1_048_576 + 1)


def got(acts):
    return [(a.file, a.state, a.reason) for a in acts]


def user_files(acts, home):
    return {Path(a.file).relative_to(home).as_posix(): (a.state, a.reason) for a in acts if Path(a.file).is_absolute()}


def link_dir(link, target):
    """`link` -> the directory `target`: a symlink where that works, else an NTFS junction (no privilege needed); skips where neither can be made.
    (The `mklink` call is test setup only: runtime code never starts a process.)"""
    try:
        link.symlink_to(target, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    if sys.platform == "win32" and subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True).returncode == 0:
        return
    pytest.skip("directory links unavailable")


def test_every_surface_has_a_resolver():
    assert set(RESOLVERS) == SURFACE_IDS


# ---- Zed -------------------------------------------------------------------------------------------------------------------------------


def test_zed_first_match_shadows(tmp_path):
    root = build(tmp_path, {n: f"{n}\n" for n in ZED_LIST} | {"pkg/AGENTS.md": "nested\n"})
    acts, view = run(root, "zed")
    # the exact list, in its order; the first file wins and every later candidate is shadowed; a nested file is no candidate
    assert got(acts) == [(".rules", "always", None)] + [(n, "shadowed", "first-match:.rules") for n in ZED_LIST[1:]]
    assert [a.order for a in acts] == list(range(9)) and codes(view) == []
    for i, gone in enumerate(ZED_LIST[:-1]):  # as the leading files go, the next one in the list takes over
        (root / gone).unlink()
        rest = ZED_LIST[i + 1 :]
        acts, _ = run(root, "zed")
        assert got(acts) == [(rest[0], "always", None)] + [(n, "shadowed", f"first-match:{rest[0]}") for n in rest[1:]]
        assert all(a.dup_of is None for a in acts)  # different texts: no shadowed file is a copy of the winner


def test_zed_identical_mirror_is_harmless(tmp_path):
    text = "Use pnpm.\n\nRun the tests before committing.\n"
    mirror = ".github/copilot-instructions.md"
    root = build(tmp_path, {"AGENTS.md": text, mirror: text.replace("\n", "\r\n")})  # a CRLF mirror: the same text for the model
    acts, view = run(root, "zed")
    win, lost = acts
    assert (win.file, win.state, win.reason) == (mirror, "always", None)  # Zed reads the mirror first ...
    assert (lost.file, lost.state, lost.reason, lost.dup_of) == ("AGENTS.md", "shadowed", f"first-match:{mirror}", mirror)  # ... which is harmless: same text
    assert codes(view) == []
    put(root, "AGENTS.md", text.replace("pnpm", "npm"))  # a mirror that has drifted is not harmless
    acts, _ = run(root, "zed")
    assert [(a.file, a.state, a.dup_of) for a in acts] == [(mirror, "always", None), ("AGENTS.md", "shadowed", None)]
    put(root, "AGENTS.md", text + "\n\n")  # only the outer whitespace differs: still the same text
    assert act(run(root, "zed")[0], "AGENTS.md").dup_of == mirror


def test_zed_skips_directories_and_picks_files_it_cannot_read(tmp_path):
    root = build(tmp_path, {".clinerules/01-style.txt": "Cline's directory layout.\n", "AGENTS.md": "a\n"})
    acts, view = run(root, "zed")
    assert got(acts) == [("AGENTS.md", "always", None)] and codes(view) == []  # a directory is no rules file (Zed takes files only), and says nothing
    put(root, ".clinerules/style.md", "s\n")
    acts, view = run(root, "zed")
    assert got(acts) == [("AGENTS.md", "always", None)] and codes(view) == []
    put(root, ".rules", BIG)  # a file Zed would pick but we cannot read: it still wins, and the finding says why
    acts, view = run(root, "zed")
    assert got(acts) == [(".rules", "always", "oversized"), ("AGENTS.md", "shadowed", "first-match:.rules")]
    assert [(f.code, f.path, f.severity) for f in view.findings] == [("oversized", ".rules", "warn")]
    put(root, ".rules", "  \n")  # an empty file wins too: nothing in Zed's loader checks for content
    acts, view = run(root, "zed")
    assert got(acts) == [(".rules", "always", "empty"), ("AGENTS.md", "shadowed", "first-match:.rules")] and codes(view) == []
    put(root, ".rules", "r\n")
    (root / "AGENTS.md").unlink()
    put(root, "AGENTS.md", BIG)  # a candidate over the cap: from_disk already reported it; the resolver adds nothing
    acts, view = run(root, "zed")
    assert got(acts) == [(".rules", "always", None), ("AGENTS.md", "shadowed", "first-match:.rules")]
    assert [(f.code, f.path) for f in view.findings] == [("oversized", "AGENTS.md")]


def test_zed_picks_a_link_it_cannot_read(tmp_path):
    """The same case without a file system (symlinks need a privilege on Windows): a view that reports why two files could not be read."""
    why = {".rules": "link", "AGENTS.md": "unreadable"}.get
    view = ProjectView.from_texts(tmp_path / "repo", {"CLAUDE.md": "c\n"}, fallback=lambda rel: None, unread=lambda rel: why(rel))
    acts = RESOLVERS["zed"](view, ResolveContext(cwd=tmp_path / "repo", env={"HOME": str(tmp_path / "nohome")}, platform="linux"))
    assert got(acts) == [(".rules", "always", "link"), ("AGENTS.md", "shadowed", "first-match:.rules"), ("CLAUDE.md", "shadowed", "first-match:.rules")]
    assert [(f.code, f.path) for f in view.findings] == [("link", ".rules")]  # AGENTS.md is a Markdown name: reporting it is the view's job, not ours


def test_zed_symlinked_rules_file_is_a_link_finding(tmp_path):
    root = build(tmp_path, {"real.txt": "x\n", "AGENTS.md": "a\n"})
    try:
        (root / ".rules").symlink_to(root / "real.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    acts, view = run(root, "zed")
    assert got(acts) == [(".rules", "always", "link"), ("AGENTS.md", "shadowed", "first-match:.rules")]  # Zed would read the link: it hides AGENTS.md
    assert [(f.code, f.path) for f in view.findings] == [("link", ".rules")]


def test_zed_junction_rules_is_a_link_finding_and_nothing_is_read_through_it(tmp_path, monkeypatch):
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    put(tmp_path / "outside", "note.txt", "behind the link\n")
    link_dir(root / ".rules", tmp_path / "outside")  # a link to a directory is not followed to find out what it is
    opened = []
    real = os.open
    monkeypatch.setattr(os, "open", lambda path, *a, **k: (opened.append(os.fspath(path)), real(path, *a, **k))[1])
    acts, view = run(root, "zed")
    assert got(acts) == [(".rules", "always", "link"), ("AGENTS.md", "shadowed", "first-match:.rules")]  # present, but skipped: it still hides the rest
    assert [(f.code, f.path, f.severity) for f in view.findings] == [("link", ".rules", "warn")]
    assert opened and not [p for p in opened if "outside" in p or p.endswith(".rules")]  # AGENTS.md was opened; neither the link nor its target was


def test_zed_matches_candidate_names_exactly_whatever_the_disk_does(tmp_path):
    ctx = ResolveContext(cwd=tmp_path / "repo", env={"HOME": str(tmp_path / "nohome")}, platform="linux")
    texts = {"agents.md": "x\n"}  # a stub view over a disk that ignores case: a read of AGENTS.md would find agents.md
    view = ProjectView.from_texts(tmp_path / "repo", texts, fallback=lambda rel: texts.get(rel.lower()))
    assert RESOLVERS["zed"](view, ctx) == [] and view.findings == []  # `AGENTS.md` is not in the view, so it is not reported as loaded
    texts = {"AGENTS.md": "a\n", "agents.md": "x\n"}  # with the exact name present, that file is the one found
    view = ProjectView.from_texts(tmp_path / "repo", texts, fallback=lambda rel: texts.get(rel.lower()))
    assert got(RESOLVERS["zed"](view, ctx)) == [("AGENTS.md", "always", None)]
    root = build(tmp_path, {"agents.md": "x\n"})  # the real thing on a case-insensitive file system (Windows, macOS); on Linux it is a plain miss
    assert run(root, "zed")[0] == []


# ---- Cline -----------------------------------------------------------------------------------------------------------------------------


def test_cline_autodetects_legacy_files(tmp_path):
    root = build(tmp_path, {
        ".clinerules/style.md": "s\n", ".cline/rules/more.md": "m\n", "AGENTS.md": "a\n", "pkg/AGENTS.md": "nested\n",
        ".cursorrules": "cursor\n", ".windsurfrules": "windsurf\n",
    })
    acts, view = run(root, "cline")
    assert got(acts) == [  # workspace first (workspace rules win over global ones), in the brief's order
        (".clinerules/style.md", "always", None), (".cline/rules/more.md", "always", None), ("AGENTS.md", "always", None),
        (".cursorrules", "always", None), (".windsurfrules", "always", None),
    ]
    assert [a.order for a in acts] == list(range(5)) and codes(view) == []  # Cline reads AGENTS.md at the root only
    (root / ".windsurfrules").unlink()
    (root / ".windsurfrules").mkdir()  # a directory named like a legacy file: a finding, never a crash; the rest is untouched
    acts, view = run(root, "cline")
    assert [(f.code, f.path) for f in view.findings] == [("unreadable", ".windsurfrules")]
    assert state(acts, ".windsurfrules") == [] and state(acts, ".cursorrules") == ["always"]


def test_cline_single_clinerules_file_and_directory(tmp_path):
    root = build(tmp_path, {".clinerules": "the legacy single file\n", "AGENTS.md": "a\n"})
    acts, view = run(root, "cline")
    assert got(acts) == [(".clinerules", "always", "unverified"), ("AGENTS.md", "always", None)] and codes(view) == []  # in Cline's source, not in its docs
    (root / ".clinerules").unlink()
    put(root, ".clinerules/note.txt", "A directory holding no .md file: nothing to report, nothing to complain about.\n")
    acts, view = run(root, "cline")
    assert got(acts) == [("AGENTS.md", "always", None)] and codes(view) == []


def test_cline_clinerules_that_is_a_link_is_a_finding_not_a_directory(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    put(tmp_path / "outside", "note.txt", "behind the link\n")
    link_dir(root / ".clinerules", tmp_path / "outside")  # not followed: it is neither read as the legacy file nor taken for a plain directory
    acts, view = run(root, "cline")
    assert got(acts) == [("AGENTS.md", "always", None)]
    assert [(f.code, f.path, f.severity) for f in view.findings] == [("link", ".clinerules", "warn")]


def test_cline_broken_frontmatter_active(tmp_path):
    R = ".clinerules/"
    root = build(tmp_path, {
        R + "unclosed.md": "---\npaths:\n  - src/**\nBody, and the closing fence is missing.\n",
        R + "badlist.md": "---\npaths: [src/**\n---\nBody\n",
        R + "anchor.md": "---\npaths: &a [src/**]\n---\nBody\n",
        R + "fine.md": '---\npaths:\n  - "src/**"\n---\nBody\n',
    })
    acts, view = run(root, "cline")
    # Cline "fails open" on YAML it cannot parse: the rule is active and its raw content, frontmatter included, is read (docs.cline.bot, Conditional
    # Rules). So a malformed file is `always` here, and that is not a widening on our side: it is what Cline loads. It is the one such case.
    broken = ("always", "frontmatter-broken")
    assert {a.file: (a.state, a.reason) for a in acts} == {R + "unclosed.md": broken, R + "badlist.md": broken, R + "anchor.md": broken, R + "fine.md": ("scoped", None)}
    assert sorted(f.path for f in view.findings if f.code == "frontmatter-broken") == [R + "anchor.md", R + "badlist.md", R + "unclosed.md"]
    assert "frontmatter-scope-unusable" not in codes(view)


def test_cline_paths_scope_and_switches(tmp_path):
    R = ".clinerules/"
    root = build(tmp_path, {
        R + "plain.md": "No frontmatter.\n",
        R + "empty-block.md": "---\n---\nBody\n",
        R + "unknown-key.md": "---\nfoo: bar\n---\nBody\n",  # unknown keys are ignored
        R + "scoped.md": '---\npaths:\n  - "src/**"\n  - "*.config.js"\n---\nS\n',
        R + "elsewhere.md": '---\npaths: ["docs/**"]\n---\nS\n',
        R + "never.md": "---\npaths: []\n---\nN\n",  # documented: `paths: []` never activates
        R + "off.md": "---\ndisabled: true\n---\nO\n",
        R + "legacy-off.md": "---\nenabled: false\n---\nO\n",
        R + "on.md": "---\ndisabled: false\n---\nO\n",
        R + "enabled.md": "---\nenabled: true\n---\nO\n",  # `enabled` only narrows: true switches nothing off
        R + "both.md": "---\ndisabled: false\nenabled: false\n---\nO\n",  # a contradictory pair: `enabled: false` still switches the rule off
        R + "quoted.md": '---\ndisabled: "true"\n---\nQ\n',  # a flag that is not a boolean is no switch to rely on: manual, with a finding, never always
        R + "maybe.md": "---\ndisabled: maybe\n---\nQ\n",
        R + "blank-flag.md": "---\ndisabled:\n---\nQ\n",
        R + "enabled-text.md": '---\nenabled: "false"\n---\nQ\n',
        R + "string.md": "---\npaths: src/**\n---\nT\n",  # Cline wants a list; a string is not read as one, and never widens
        R + "null.md": "---\npaths:\n---\nT\n",
        R + "dots.md": "---\npaths: [./]\n---\nT\n",
        R + "sub/nested.md": "N\n",  # only files directly inside the rules directory are rules
        R + "workflows/deploy.md": "W\n",
        R + "skills/x/SKILL.md": "K\n",
        ".cline/rules/sub/nested.md": "N\n",
    })
    acts, view = run(root, "cline", touched=("src/app.ts",))
    assert {a.file[len(R):]: (a.state, a.reason) for a in acts if a.file.startswith(R)} == {
        "plain.md": ("always", None), "empty-block.md": ("always", None), "unknown-key.md": ("always", None),
        "scoped.md": ("scoped", "matches-touched"), "elsewhere.md": ("scoped", None),
        "never.md": ("not-loaded", "paths-empty"), "off.md": ("not-loaded", "disabled"), "legacy-off.md": ("not-loaded", "disabled"), "on.md": ("always", None),
        "enabled.md": ("always", None), "both.md": ("not-loaded", "disabled"),
        "quoted.md": ("manual", "frontmatter-scope-unusable"), "maybe.md": ("manual", "frontmatter-scope-unusable"),
        "blank-flag.md": ("manual", "frontmatter-scope-unusable"), "enabled-text.md": ("manual", "frontmatter-scope-unusable"),
        "string.md": ("scoped", "frontmatter-scope-unusable"), "null.md": ("scoped", "frontmatter-scope-unusable"), "dots.md": ("scoped", "frontmatter-scope-unusable"),
        "sub/nested.md": ("not-loaded", "nested-rule"), "workflows/deploy.md": ("not-loaded", "nested-rule"), "skills/x/SKILL.md": ("not-loaded", "nested-rule"),
    }
    assert (act(acts, ".cline/rules/sub/nested.md").state, act(acts, ".cline/rules/sub/nested.md").reason) == ("not-loaded", "nested-rule")
    assert {f.path[len(R):]: f.detail for f in view.findings if f.code == "frontmatter-scope-unusable" and "not a boolean" in f.detail} == {
        "quoted.md": "disabled not a boolean", "maybe.md": "disabled not a boolean", "blank-flag.md": "disabled not a boolean", "enabled-text.md": "enabled not a boolean",
    }
    assert sorted(f.path[len(R):] for f in view.findings if f.code == "frontmatter-scope-unusable") == [
        "blank-flag.md", "dots.md", "enabled-text.md", "maybe.md", "null.md", "quoted.md", "string.md",
    ]
    assert act(run(root, "cline")[0], R + "scoped.md").reason is None  # nothing touched: scoped, no match


def test_cline_workspace_before_global_and_user_files(tmp_path):
    home = tmp_path / "home"
    put(home, "Documents/Cline/Rules/global.md", "G\n")
    put(home, ".cline/rules/scoped.md", '---\npaths:\n  - "docs/**"\n---\nS\n')
    put(home, "Cline/Rules/broken.md", "---\npaths: [x\n---\nB\n")
    put(home, ".agents/AGENTS.md", "A\n")
    put(home, ".cline/rules/huge.md", BIG)
    root = build(tmp_path, {".clinerules/w.md": "W\n", "AGENTS.md": "a\n"})
    acts, view = run(root, "cline", home=home)
    assert [a.file for a in acts][:2] == [".clinerules/w.md", "AGENTS.md"]  # workspace rules win, so they come first
    assert user_files(acts, home) == {
        "Documents/Cline/Rules/global.md": ("always", "user"), ".cline/rules/scoped.md": ("scoped", "user"),
        "Cline/Rules/broken.md": ("always", "frontmatter-broken"), ".agents/AGENTS.md": ("always", "user"),
    }
    assert sorted((Path(f.path).name, f.code) for f in view.findings) == [("broken.md", "frontmatter-broken"), ("huge.md", "oversized")]  # read, not skipped
    assert [a.order for a in acts] == list(range(len(acts)))


def test_user_file_that_cannot_be_read_is_a_finding_not_a_crash(tmp_path, monkeypatch):
    home = tmp_path / "home"
    put(home, ".cline/rules/a.md", "x\n")
    put(home, ".devin/rules/b.md", "x\n")

    def denied(path, max_bytes=0):
        raise PermissionError(13, "denied")

    monkeypatch.setattr("onemanband.surfaces.read_text", denied)
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    for sid, name in (("cline", "a.md"), ("windsurf", "b.md")):
        acts, view = run(root, sid, home=home)
        assert user_files(acts, home) == {} and [(Path(f.path).name, f.code, f.severity) for f in view.findings] == [(name, "unreadable", "warn")]
        assert state(acts, "AGENTS.md") == ["always"]  # the project files are untouched by it


# ---- Windsurf --------------------------------------------------------------------------------------------------------------------------


def test_windsurf_global_rules_precedence(tmp_path):
    rule = "---\ntrigger: always_on\n---\n"
    root = build(tmp_path, {
        ".devin/global_rules.md": "devin\n", ".windsurf/global_rules.md": "windsurf\n",
        ".devin/rules/a.md": rule + "A\n", ".windsurf/rules/b.md": rule + "B\n", ".windsurfrules": "legacy\n",
    })
    acts, view = run(root, "windsurf")
    assert got(acts) == [
        (".devin/global_rules.md", "always", None),
        (".windsurf/global_rules.md", "shadowed", "overridden-by:.devin/global_rules.md"),  # when both exist, only .devin/global_rules.md loads
        (".devin/rules/a.md", "always", None),
        (".windsurf/rules/b.md", "always", None),  # files in both rule folders load
        (".windsurfrules", "always", None),
    ]
    assert codes(view) == [] and [a.order for a in acts] == list(range(5))
    (root / ".devin" / "global_rules.md").unlink()  # alone, the legacy file loads
    acts, _ = run(root, "windsurf")
    assert (act(acts, ".windsurf/global_rules.md").state, act(acts, ".windsurf/global_rules.md").reason) == ("always", None)
    put(root, ".devin/global_rules.md", BIG)  # a winner we cannot read still hides the legacy file: the docs say "when both exist", and existence is a stat
    acts, view = run(root, "windsurf")
    assert (act(acts, ".windsurf/global_rules.md").state, act(acts, ".windsurf/global_rules.md").reason) == ("shadowed", "overridden-by:.devin/global_rules.md")
    assert state(acts, ".devin/global_rules.md") == [] and [(f.code, f.path) for f in view.findings] == [("oversized", ".devin/global_rules.md")]  # its own finding


def test_windsurf_rule_triggers_never_widen(tmp_path):
    R = ".devin/rules/"
    root = build(tmp_path, {
        R + "on.md": "---\ntrigger: always_on\n---\nA\n",
        R + "glob.md": '---\ntrigger: glob\nglobs: "**/*.test.ts"\n---\nG\n',
        R + "model.md": "---\ntrigger: model_decision\ndescription: when editing the API\n---\nM\n",
        R + "manual.md": "---\ntrigger: manual\n---\nX\n",
        R + "none.md": "Plain body.\n",  # nothing says when it applies: manual, never always
        R + "camel.md": "---\ntrigger: alwaysOn\n---\nB\n",
        R + "list.md": "---\ntrigger: [always_on]\n---\nB\n",
        R + "noglobs.md": "---\ntrigger: glob\n---\nG\n",
        R + "dots.md": "---\ntrigger: glob\nglobs: ./\n---\nG\n",
        R + "broken.md": "---\ntrigger: always_on\nX\n",
        R + "sub/n.md": "---\ntrigger: always_on\n---\nN\n",  # the rule folders are flat
        R + "x.mdc": "---\ntrigger: always_on\n---\nX\n",  # only .md files are rules (the registry and the spec say so), however they are written
        R + "sub/z.mdc": "---\ntrigger: always_on\n---\nZ\n",
        ".windsurf/rules/y.mdc": "---\ntrigger: always_on\n---\nY\n",
        ".windsurf/rules/legacy.md": "---\ntrigger: always_on\n---\nL\n",
    })
    acts, view = run(root, "windsurf", touched=("src/app.test.ts",))
    assert {a.file: (a.state, a.reason) for a in acts} == {
        R + "on.md": ("always", None), R + "glob.md": ("scoped", "matches-touched"), R + "model.md": ("on-demand", None), R + "manual.md": ("manual", None),
        R + "none.md": ("manual", "no-trigger"), R + "camel.md": ("manual", "frontmatter-scope-unusable"), R + "list.md": ("manual", "frontmatter-scope-unusable"),
        R + "noglobs.md": ("scoped", "frontmatter-scope-unusable"), R + "dots.md": ("scoped", "frontmatter-scope-unusable"),
        R + "broken.md": ("manual", "frontmatter-broken"), R + "sub/n.md": ("not-loaded", "nested-rule"), ".windsurf/rules/legacy.md": ("always", None),
    }
    assert [a.file for a in acts if a.state == "always"] == [R + "on.md", ".windsurf/rules/legacy.md"]  # nothing malformed or unspecified is ever always
    assert [state(acts, f) for f in (R + "x.mdc", R + "sub/z.mdc", ".windsurf/rules/y.mdc")] == [[], [], []]  # not a rule: no activation at all
    assert sorted(f.path for f in view.findings if f.code == "frontmatter-scope-unusable") == [R + "camel.md", R + "dots.md", R + "list.md", R + "noglobs.md"]
    assert [f.path for f in view.findings if f.code == "frontmatter-broken"] == [R + "broken.md"]


def test_windsurf_agents_files_root_to_cwd(tmp_path):
    root = build(tmp_path, {
        "AGENTS.md": "r\n", "AGENTS.local.md": "l\n", "AGENT.md": "s\n", "pkg/AGENTS.md": "p\n", "pkg/sub/AGENTS.md": "d\n", "other/AGENTS.md": "o\n",
    })
    acts, _ = run(root, "windsurf", cwd=root / "pkg")
    assert got(acts) == [
        ("AGENTS.md", "always", None), ("AGENTS.local.md", "always", None), ("AGENT.md", "always", None), ("pkg/AGENTS.md", "always", None),
        ("other/AGENTS.md", "on-demand", None), ("pkg/sub/AGENTS.md", "on-demand", None),  # read when the work reaches their directory
    ]
    acts, _ = run(root, "windsurf", cwd=root / "pkg", touched=("other/x.py",))  # and the work reaches it by touching a file there
    assert [(a.file, a.state) for a in acts if a.state == "on-demand"] == [("pkg/sub/AGENTS.md", "on-demand")] and state(acts, "other/AGENTS.md") == ["always"]


def test_windsurf_user_level_files(tmp_path):
    home = tmp_path / "home"
    put(home, ".devin/global_rules.md", "g\n")
    put(home, ".devin/rules/on.md", "---\ntrigger: always_on\n---\nA\n")
    put(home, ".devin/rules/none.md", "x\n")
    put(home, ".devin/rules/sub/n.md", "---\ntrigger: always_on\n---\nN\n")
    put(home, ".devin/rules/huge.md", BIG)
    root = build(tmp_path, {".devin/global_rules.md": "project\n"})
    acts, view = run(root, "windsurf", home=home)
    assert user_files(acts, home) == {
        ".devin/global_rules.md": ("always", "user"), ".devin/rules/on.md": ("always", "user"),
        ".devin/rules/none.md": ("manual", "no-trigger"), ".devin/rules/sub/n.md": ("not-loaded", "nested-rule"),
    }
    assert state(acts, ".devin/global_rules.md") == ["always"]  # the project file is another scope: the user-level one does not shadow it
    assert [(Path(f.path).name, f.code) for f in view.findings] == [("huge.md", "oversized")]


# ---- generic (Tier 2 without a resolver of its own, and Tier 3) ----------------------------------------------------------------------


def test_generic_resolver_from_registry(tmp_path):
    root = build(tmp_path, {
        "AGENTS.md": "a\n", "CLAUDE.md": "c\n", "AGENT.md": "s\n", ".kiro/steering/product.md": "k\n", ".junie/guidelines.md": "j\n",
        ".roo/rules/a.md": "r\n", ".roo/rules/sub/b.md": "r2\n", ".kilocode/rules/k.md": "k\n", "CONVENTIONS.md": "c\n", ".continue/rules/c.md": "c\n",
        ".goosehints": "g\n", "WARP.md": "w\n", ".augment/rules/a.md": "a\n", "QWEN.md": "q\n",
    })
    want = {
        "opencode": [("AGENTS.md", "always"), ("CLAUDE.md", "shadowed")],  # CLAUDE.md is the fallback: read only where there is no AGENTS.md
        "amp": [("AGENTS.md", "always"), ("AGENT.md", "shadowed"), ("CLAUDE.md", "shadowed")],
        "kiro": [("AGENTS.md", "always"), (".kiro/steering/product.md", "always")],
        "junie": [(".junie/guidelines.md", "always")],
        "roo": [(".roo/rules/a.md", "always"), (".roo/rules/sub/b.md", "always")],
        "kilo": [(".kilocode/rules/k.md", "always")], "aider": [("CONVENTIONS.md", "always")], "continue": [(".continue/rules/c.md", "always")],
        "goose": [(".goosehints", "always")],  # not a Markdown name, so it is looked up by name
        "warp": [("WARP.md", "always")], "droid": [("AGENTS.md", "always")], "augment": [(".augment/rules/a.md", "always")], "qwen-code": [("QWEN.md", "always")],
    }
    assert set(want) == {"opencode", "amp", "kiro", "junie", *TIER3}
    for sid, expected in want.items():
        acts, view = run(root, sid)
        assert [(a.file, a.state) for a in acts] == expected, sid
        assert {a.reason for a in acts} == {"unverified"}, sid  # nothing here is verified, and every activation says so
        assert [a.surface for a in acts] == [sid] * len(acts) and [a.order for a in acts] == list(range(len(acts))) and codes(view) == [], sid
    # driven by the registry and nothing else: another registry gives other results from the same tree (pattern, walk and activation)
    data = {"schema": 1, "as_of": "2026-11-26", "surfaces": {"kilo": {"tier": 3, "tool": "Kilo Code", "verified": False, "project": [
        {"pattern": "docs/ai/*.md", "kind": "rule", "walk": "recursive", "activation": "scoped"},
        {"pattern": "NOTES.md", "kind": "root", "walk": "root-to-cwd", "activation": "always"},
        {"pattern": "MANUAL.md", "kind": "root", "walk": "root", "activation": "manual"},
        {"pattern": "A.md", "kind": "root", "walk": "first-match", "activation": "always"},
        {"pattern": "B.md", "kind": "root", "walk": "first-match", "activation": "always"},
    ]}}}
    (tmp_path / "other.json").write_text(json.dumps(data), encoding="utf-8")
    custom = load_registry(tmp_path / "other.json")
    for rel in ("docs/ai/x.md", "docs/ai/deep/y.md", "NOTES.md", "pkg/NOTES.md", "other/NOTES.md", "MANUAL.md", "A.md", "B.md", "pkg/MANUAL.md"):
        put(root, rel, "t\n")
    acts, view = run(root, "kilo", cwd=root / "pkg", opts={"registry": custom})
    assert got(acts) == [
        ("docs/ai/x.md", "scoped", "unverified"),  # `*` does not cross `/`: docs/ai/deep/y.md is no match
        ("NOTES.md", "always", "unverified"), ("pkg/NOTES.md", "always", "unverified"),  # root to the working directory
        ("other/NOTES.md", "on-demand", "unverified"),  # elsewhere: read when the tool works there
        ("MANUAL.md", "manual", "unverified"),  # `root`: not pkg/MANUAL.md
        ("A.md", "always", "unverified"), ("B.md", "shadowed", "unverified"),  # first-match
    ]
    assert codes(view) == []
    acts, _ = run(root, "kilo", cwd=root / "pkg", touched=("other/x.py",), opts={"registry": custom})  # touching a file in `other` reaches its NOTES.md
    assert act(acts, "other/NOTES.md").state == "always"


def test_generic_fallback_names_are_read_per_directory(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "a\n", "CLAUDE.md": "c\n", "pkg/CLAUDE.md": "p\n", "other/AGENTS.md": "o\n", "other/CLAUDE.md": "oc\n"})
    acts, _ = run(root, "opencode", cwd=root / "pkg")
    assert [(a.file, a.state) for a in acts] == [
        ("AGENTS.md", "always"), ("other/AGENTS.md", "on-demand"),
        ("CLAUDE.md", "shadowed"),  # the root has an AGENTS.md
        ("pkg/CLAUDE.md", "always"),  # pkg has none: here CLAUDE.md is read instead
        ("other/CLAUDE.md", "shadowed"),
    ]


def test_generic_unreadable_names_are_findings_not_activations(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    (root / ".goosehints").mkdir()
    acts, view = run(root, "goose")
    assert acts == [] and [(f.code, f.path) for f in view.findings] == [("unreadable", ".goosehints")]
    (root / ".goosehints").rmdir()
    put(root, ".goosehints", BIG)
    acts, view = run(root, "goose")
    assert acts == [] and [(f.code, f.path) for f in view.findings] == [("oversized", ".goosehints")]


def test_shipped_registry_patterns_are_valid_globs():
    reg = load_registry()
    for sid in reg.ids():
        for part in ("project", "user", "managed"):
            for e in reg.surface(sid).get(part, []):
                glob_match(e["pattern"].removeprefix("~/"), "x/y.md", case_sensitive=True)  # raises ValueError on a bad pattern


def test_generic_bad_registry_pattern_stays_loud_unlike_a_bad_path(tmp_path):
    data = {"schema": 1, "as_of": "2026-11-26", "surfaces": {"kilo": {"tier": 3, "tool": "Kilo Code", "verified": False, "project": [
        {"pattern": "docs/../*.md", "kind": "rule", "walk": "root", "activation": "always"},
    ]}}}
    (tmp_path / "bad.json").write_text(json.dumps(data), encoding="utf-8")
    root = build(tmp_path, {"docs/a.md": "x\n"})
    with pytest.raises(ValueError, match="glob pattern"):  # a registry bug is not a file problem: it must not turn into `path-unsupported` for every file
        run(root, "kilo", opts={"registry": load_registry(tmp_path / "bad.json")})


# ---- malformed input -------------------------------------------------------------------------------------------------------------------


def test_malformed_files_never_crash_a_task8_resolver(tmp_path):
    bad = ["---\n", "---\n---\n", "---\ntrigger: [\n---\n", "---\n: x\n---\n", "---\ntrigger: &a x\n---\n", "﻿---\ntrigger: manual\n---\n", "---\nglobs: {a\n---\n",
           "---\ntrigger: glob\nglobs: [1, 2]\n---\n", "---\npaths: 5\n---\n", "---\npaths: [\n---\n", "---\ndisabled: maybe\n---\n", "@[x](", "@", "\x00\x01"]
    files = {".goosehints": "{", ".rules": "\x00", ".cursorrules": "x", ".windsurfrules": "---\n", ".clinerules/note.txt": "t"}
    home = tmp_path / "home"
    for i, b in enumerate(bad):
        for rel in (f".devin/rules/{i}.md", f".windsurf/rules/{i}.md", f".clinerules/{i}.md", f".cline/rules/{i}.md", f"d{i}/AGENTS.md", f".kiro/steering/{i}.md", f".roo/rules/{i}.md"):
            files[rel] = b
        put(home, f".devin/rules/{i}.md", b)
        put(home, f".cline/rules/{i}.md", b)
    root = build(tmp_path, files)
    for sid in ("windsurf", "zed", "cline", "opencode", "amp", "kiro", "junie", *TIER3):
        acts, _ = run(root, sid, cwd=root / "d3", home=home)
        assert [a.order for a in acts] == list(range(len(acts))), sid
    acts, _ = run(root, "windsurf", home=home)
    assert {int(a.file.split("/")[-1][:-3]): (a.state, a.reason) for a in acts if a.file.startswith(".devin/rules/")} == {
        0: ("manual", "frontmatter-broken"), 1: ("manual", "no-trigger"), 2: ("manual", "frontmatter-broken"), 3: ("manual", "frontmatter-broken"),
        4: ("manual", "frontmatter-broken"), 5: ("manual", None), 6: ("manual", "frontmatter-broken"), 7: ("scoped", None), 8: ("manual", "no-trigger"),
        9: ("manual", "frontmatter-broken"), 10: ("manual", "no-trigger"), 11: ("manual", "no-trigger"), 12: ("manual", "no-trigger"), 13: ("manual", "no-trigger"),
    }  # none of them is always
    assert not [a for a in acts if a.state == "always" and "/rules/" in a.file]  # not in the user's folder either
    acts, view = run(root, "cline", home=home)
    assert [(f.code, f.detail) for f in view.findings if f.path == ".clinerules/10.md"] == [("frontmatter-scope-unusable", "disabled not a boolean")]
    assert {int(a.file.split("/")[-1][:-3]): (a.state, a.reason) for a in acts if a.file.startswith(".clinerules/") and a.file.endswith(".md")} == {
        0: ("always", "frontmatter-broken"), 1: ("always", None), 2: ("always", "frontmatter-broken"), 3: ("always", "frontmatter-broken"),
        4: ("always", "frontmatter-broken"), 5: ("always", None), 6: ("always", "frontmatter-broken"), 7: ("always", None),
        8: ("scoped", "frontmatter-scope-unusable"),  # a malformed `paths` is the narrowest state, with a finding; unparsable frontmatter is Cline's fail-open case
        9: ("always", "frontmatter-broken"), 10: ("manual", "frontmatter-scope-unusable"),  # `disabled: maybe`: no switch to rely on, so the narrower state
        11: ("always", None), 12: ("always", None), 13: ("always", None),
    }
    acts, _ = run(root, "zed")
    assert got(acts)[0] == (".rules", "always", None)
    # A name with a backslash is legal on Linux and macOS (and cannot be made on Windows): a view built from texts stands in for it. The glob matcher
    # refuses such a path, so a surface that matches globs says it did not evaluate the file: not-loaded, `path-unsupported`, one finding, no crash.
    # A surface with only literal names never runs a glob, so it has nothing to say about that file (as for any file it has no pattern for).
    name = ".roo/rules/a\\b.md"
    ctx = ResolveContext(cwd=root / "d3", env={"HOME": str(home)}, platform="linux")
    reg = load_registry()
    for sid in ("opencode", "amp", "kiro", "junie", *TIER3):
        view = ProjectView.from_texts(root, {**files, name: "x\n"})
        acts = RESOLVERS[sid](view, ctx)
        globs = any(c in e["pattern"] for e in reg.surface(sid)["project"] for c in "*?[{")
        assert [(a.state, a.reason) for a in acts if a.file == name] == ([("not-loaded", "path-unsupported")] if globs else []), sid
        assert [(f.code, f.severity) for f in view.findings if f.path == name] == ([("path-unsupported", "warn")] if globs else []), sid
        assert [a.order for a in acts] == list(range(len(acts))), sid
    assert {sid for sid in ("opencode", "amp", "kiro", "junie", *TIER3) if any(c in e["pattern"] for e in reg.surface(sid)["project"] for c in "*?[{")} == {
        "kiro", "roo", "kilo", "continue", "augment",
    }  # the five that match globs: the check above is not vacuous
