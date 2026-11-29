"""Discovery: which instruction files a project has, found by the registry's names, never through a link, with every skip reported."""

import os

import pytest
import repo_factory
from fs_support import build, ignores_case, link_dir, link_file, put
from onemanband import discover
from onemanband.model import SourceFile
from onemanband.registry import load_registry
from onemanband.safe_io import UnsafePathError
from onemanband.scope import Scope

REG = load_registry()


def walk(root, **kw):
    return discover.walk(root, excludes=kw.pop("excludes", []), registry=REG, **kw)


def paths(result):
    return [f.path for f in result.files]


def codes(result):
    return [(f.code, f.path, f.severity) for f in result.findings]


def globs(f: SourceFile):
    return sorted(f.scope.globs)


# ---- what is skipped, and why ---------------------------------------------------------------------------------------------------------------


def test_vendored_and_submodules_excluded(tmp_path):
    root = repo_factory.make("vendored", tmp_path / "repo")
    r = walk(root)
    assert paths(r) == ["AGENTS.md"] and set(r.texts) == {"AGENTS.md"}  # the project's own file only
    assert sorted(r.skipped) == sorted([
        ("node_modules", "vendored"), ("vendor", "vendored"), ("third_party", "vendored"), ("external", "vendored"),
        ("out", "excluded"), ("libs/shared", "submodule"),
    ])  # `.git` is the repository itself: not skipped content, so not listed
    assert r.findings == [] and all(f.trust == "project" for f in r.files)


def test_user_excludes_apply_to_folders_and_to_instruction_files(tmp_path):
    root = repo_factory.make("sprawl", tmp_path / "repo")
    r = walk(root, excludes=["packages/legacy/**", "**/*.mdc"])
    assert "packages/legacy/AGENTS.md" not in paths(r) and not [p for p in paths(r) if p.endswith(".mdc")]
    assert ("packages/legacy", "excluded") in r.skipped and (".cursor/rules/style.mdc", "excluded") in r.skipped
    assert "AGENTS.md" in paths(r) and not [s for s in r.skipped if s[0].endswith(".md") and s[0] != ".cursor/rules/old.md"]
    with pytest.raises(ValueError):
        walk(root, excludes=["a\\b"])  # a bad glob is refused up front, not once per file


def test_oversized_and_long_line_files_are_skipped_with_a_finding(tmp_path):
    root = repo_factory.make("huge", tmp_path / "repo")
    assert (root / "CLAUDE.md").stat().st_size > 1_048_576 and (root / "GEMINI.md").stat().st_size < 1_048_576  # one over the cap, one under it
    r = walk(root)
    assert paths(r) == ["AGENTS.md"]
    assert r.skipped == [("CLAUDE.md", "oversized"), ("GEMINI.md", "oversized")]  # the line cap is enforced where the file is read
    assert codes(r) == [("oversized", "CLAUDE.md", "warn"), ("oversized", "GEMINI.md", "warn")]
    assert len(r.files[0].blocks) == 5001  # the heading and 5 000 bullets


def test_more_files_than_the_cap_are_skipped_and_said(tmp_path):
    root = build(tmp_path, {f"pkg{i}/AGENTS.md": f"rule {i}\n" for i in range(4)})
    r = walk(root, max_files=2)
    assert paths(r) == ["pkg0/AGENTS.md", "pkg1/AGENTS.md"]
    assert r.skipped == [("pkg2/AGENTS.md", "too-many"), ("pkg3/AGENTS.md", "too-many")]
    assert [(c, p) for c, p, _ in codes(r)] == [("too-many-files", "pkg2/AGENTS.md")]  # one finding, for the first file left out


def test_link_outside_root_not_followed(tmp_path, monkeypatch):
    root = build(tmp_path, {"AGENTS.md": "a\n", "real/CLAUDE.md": "c\n"})
    put(tmp_path / "outside", "AGENTS.md", "behind the link\n")
    put(tmp_path / "outside", "deep/GEMINI.md", "deeper\n")
    link_dir(root / "docs", tmp_path / "outside")  # a junction on Windows, where os.walk would go into it
    link_dir(root / "alias", root / "real")
    opened = []
    real_open = os.open
    monkeypatch.setattr(os, "open", lambda path, *a, **k: (opened.append(os.fspath(path)), real_open(path, *a, **k))[1])
    r = walk(root)
    assert paths(r) == ["AGENTS.md", "real/CLAUDE.md"]
    assert r.links == [("alias", "inside"), ("docs", "outside")]
    assert r.skipped == [("alias", "link-inside"), ("docs", "link-outside")]
    assert codes(r) == [("link", "alias", "warn"), ("link", "docs", "warn")]
    behind = os.path.normcase(str(tmp_path / "outside"))
    assert opened and not [p for p in opened if os.path.normcase(p).startswith(behind)]  # nothing behind the link was opened


def test_a_file_that_is_a_link_is_a_link_whatever_it_points_at(tmp_path):
    root = build(tmp_path, {"real.md": "x\n"})
    (tmp_path / "outside.md").write_text("secret\n", encoding="utf-8")
    link_file(root / "AGENTS.md", tmp_path / "outside.md")
    link_file(root / "CLAUDE.md", root / "real.md")
    r = walk(root)
    assert paths(r) == [] and r.links == [("AGENTS.md", "outside"), ("CLAUDE.md", "inside")]
    assert r.skipped == [("AGENTS.md", "link-outside"), ("CLAUDE.md", "link-inside")]
    assert codes(r) == [("link", "AGENTS.md", "warn"), ("link", "CLAUDE.md", "warn")]


def test_link_and_unreadable_are_told_apart(tmp_path, monkeypatch):
    root = build(tmp_path, {"AGENTS.md": "a\n", "CLAUDE.md": "c\n", "GEMINI.md": "g\n"})
    real = discover.read_instruction

    def fake(path, *, root, **kw):
        if path.name == "AGENTS.md":
            raise UnsafePathError("a link on the way")
        if path.name == "CLAUDE.md":
            raise PermissionError("denied")
        return real(path, root=root, **kw)

    monkeypatch.setattr(discover, "read_instruction", fake)
    r = walk(root)
    assert paths(r) == ["GEMINI.md"]
    assert codes(r) == [("link", "AGENTS.md", "warn"), ("unreadable", "CLAUDE.md", "warn")]
    assert r.skipped == [("AGENTS.md", "link-inside"), ("CLAUDE.md", "unreadable")]


def test_a_folder_named_like_an_instruction_file_is_a_finding_not_a_crash(tmp_path):
    root = build(tmp_path, {"AGENTS.md/notes.txt": "x\n", "CLAUDE.md": "c\n"})
    r = walk(root)
    assert paths(r) == ["CLAUDE.md"] and codes(r) == [("unreadable", "AGENTS.md", "warn")]


def test_a_path_the_glob_matcher_cannot_take_is_a_finding_not_a_crash(tmp_path, monkeypatch):
    name = ".roo/rules/a\\b.md"  # legal on Linux and macOS, impossible on Windows: the walk is stood in for
    monkeypatch.setattr(discover, "walk_tree", lambda root, **kw: iter([("", [], ["AGENTS.md"], [], []), (".roo/rules", [], ["a\\b.md"], [], [])]))
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    r = walk(root)
    assert paths(r) == ["AGENTS.md"] and codes(r) == [("path-unsupported", name, "warn")]


# ---- names ------------------------------------------------------------------------------------------------------------------------------------


def test_case_variant_names(tmp_path):
    root = build(tmp_path, {"Agents.md": "a\n", "pkg/Claude.md": "c\n", "readme.md": "not an instruction file\n"})
    r = walk(root)  # works on a disk that ignores case too: a variant on its own
    assert paths(r) == ["Agents.md", "pkg/Claude.md"] and [f.kind for f in r.files] == ["root", "nested"]
    assert r.case_variants == [("AGENTS.md", "Agents.md"), ("pkg/CLAUDE.md", "pkg/Claude.md")]
    assert codes(r) == [("case-variant", "Agents.md", "warn"), ("case-variant", "pkg/Claude.md", "warn")]
    assert "Linux" in r.findings[0].detail  # read on Windows and macOS, not on Linux


def test_case_variant_next_to_the_real_name(tmp_path):
    if ignores_case(tmp_path):
        pytest.skip("this disk cannot hold AGENTS.md and agents.md together")
    root = build(tmp_path, {"AGENTS.md": "a\n", "agents.md": "b\n"})
    r = walk(root)
    assert paths(r) == ["AGENTS.md", "agents.md"] and r.case_variants == [("AGENTS.md", "agents.md")]
    assert codes(r) == [("case-variant", "agents.md", "warn")] and "also here" in r.findings[0].detail  # reported, and the pair is known


def test_case_variant_pair_from_a_listing_that_has_both_names(tmp_path, monkeypatch):
    # a disk that ignores case reads both names as one file, so the listing is stood in for; a disk that keeps case needs both files
    root = build(tmp_path, {"AGENTS.md": "a\n"} if ignores_case(tmp_path) else {"AGENTS.md": "a\n", "agents.md": "b\n"})
    monkeypatch.setattr(discover, "walk_tree", lambda root, **kw: iter([("", [], ["AGENTS.md", "agents.md"], [], [])]))
    r = walk(root)
    assert paths(r) == ["AGENTS.md", "agents.md"] and r.case_variants == [("AGENTS.md", "agents.md")]
    assert codes(r) == [("case-variant", "agents.md", "warn")] and "also here" in r.findings[0].detail


CLASSIFIED = {
    "AGENTS.md": ("root", ""), "pkg/AGENTS.md": ("nested", "pkg"), ".agents/AGENTS.md": ("root", ""), ".claude/CLAUDE.md": ("root", ""),
    ".github/copilot-instructions.md": ("root", ""), "pkg/.github/copilot-instructions.md": ("nested", "pkg"),
    ".cursor/rules/a.mdc": ("mdc", ""), "a/b/.cursor/rules/x/y.mdc": ("mdc", "a/b"), ".cursorrules": ("legacy", ""),
    ".windsurf/rules/r.md": ("legacy", ""), ".agent/rules/r.md": ("legacy", ""), ".agents/rules/r.md": ("rule", ""),
    "CLAUDE.local.md": ("local", ""), "AGENTS.override.md": ("override", ""), "REVIEW.md": ("review", ""), "AGENT.md": ("root", ""),
    ".junie/guidelines.md": ("rule", ""), ".roo/rules/a/b.md": ("rule", ""), ".goosehints": ("root", ""), ".rules": ("root", ""),
    ".github/instructions/a/b.instructions.md": ("scoped", ""), "QWEN.md": ("root", ""), "WARP.md": ("root", ""),
}
NOT_INSTRUCTION_FILES = [
    "README.md", "docs/REVIEW.md", "docs/.cursorrules", ".cursor/rules/a.md", ".github/instructions/x.md", "src/app.ts", ".claude/settings.json",
    "docs/QWEN.md", "agents.txt",
]


def test_classify_names_and_rules_folders():
    for rel, (kind, base) in CLASSIFIED.items():
        m = discover.classify(rel, REG)
        assert m is not None and (m.kind, m.base, m.variant_of) == (kind, base, None), rel
    for rel in NOT_INSTRUCTION_FILES:
        assert discover.classify(rel, REG) is None, rel
    # a name that differs from a known one only in case: the known path is named; a root-only name is a variant at the root only
    assert [(m.kind, m.base, m.variant_of) for m in map(lambda r: discover.classify(r, REG), ["agents.md", "pkg/Claude.md", "Review.md"])] == [
        ("root", "", "AGENTS.md"), ("nested", "pkg", "pkg/CLAUDE.md"), ("review", "", "REVIEW.md"),
    ]
    assert discover.classify("docs/Review.md", REG) is None and discover.classify("readme.md", REG) is None


def test_classify_refuses_a_backslash_loudly_so_the_walk_can_report_it():
    with pytest.raises(ValueError):
        discover.classify(".roo/rules/a\\b.md", REG)


def test_kinds_ids_and_scopes_of_a_sprawling_project(tmp_path):
    root = repo_factory.make("sprawl", tmp_path / "repo")
    r = walk(root)
    got = {f.path: (f.kind, globs(f)) for f in r.files}
    assert got == {
        ".agents/rules/draft.md": ("rule", ["**"]),
        ".agents/rules/security.md": ("rule", ["**"]),
        ".agents/rules/typescript.md": ("rule", ["**/*.ts"]),
        ".claude/rules/general.md": ("rule", ["**"]),
        ".claude/rules/testing.md": ("rule", ["**/*.test.ts"]),
        ".cursor/rules/manual.mdc": ("mdc", ["**"]),
        ".cursor/rules/review.mdc": ("mdc", ["**"]),
        ".cursor/rules/style.mdc": ("mdc", ["**"]),
        ".cursor/rules/typescript.mdc": ("mdc", ["**/*.ts"]),
        ".cursorrules": ("legacy", ["**"]),
        ".github/copilot-instructions.md": ("root", ["**"]),
        ".github/instructions/api.instructions.md": ("scoped", ["apps/api/**"]),
        "AGENTS.md": ("root", ["**"]),
        "CLAUDE.md": ("root", ["**"]),
        "GEMINI.md": ("root", ["**"]),
        "packages/legacy/AGENTS.md": ("nested", ["packages/legacy/**"]),
    }  # not README.md, .gemini/settings.json, or a plain .md in the Cursor rules folder
    assert [f.path for f in r.files] == sorted(paths(r)) and [f.id for f in r.files] == [f"F{i}" for i in range(1, 17)]
    style = next(f for f in r.files if f.path == ".cursor/rules/style.mdc")
    assert style.frontmatter == {"description": "Code style", "alwaysApply": True} and not style.frontmatter_broken
    assert [(b.id, b.start, b.end) for b in style.blocks] == [(f"{style.id}:B1", 5, 5), (f"{style.id}:B2", 6, 6)]  # lines count from the top of the file
    assert style.meta.eol == "\n" and not style.meta.bom and style.meta.bytes == (root / ".cursor/rules/style.mdc").stat().st_size
    assert r.texts["AGENTS.md"] == (root / "AGENTS.md").read_text(encoding="utf-8")
    assert r.skipped == [] and r.findings == [] and r.case_variants == [] and r.links == []


def test_names_found_by_name_not_by_extension(tmp_path):
    root = build(tmp_path, {
        ".cursorrules": "c\n", ".windsurfrules": "w\n", ".clinerules": "single file\n", ".goosehints": "g\n", ".rules": "r\n", "CONVENTIONS.md": "c\n",
    })
    r = walk(root)
    assert {f.path: f.kind for f in r.files} == {
        ".cursorrules": "legacy", ".windsurfrules": "legacy", ".clinerules": "legacy", ".goosehints": "root", ".rules": "root", "CONVENTIONS.md": "root",
    }
    assert all(not f.frontmatter and not f.frontmatter_broken and f.scope == Scope.ROOT for f in r.files)
    assert [b.type for b in r.files[0].blocks] == ["paragraph"]


def test_nested_places_and_names_that_are_not_instruction_files(tmp_path):
    root = build(tmp_path, {
        "pkg/.cursor/rules/a.mdc": "---\nglobs: src/**\n---\nx\n", "pkg/CLAUDE.local.md": "l\n", "docs/AGENTS.md": "d\n",
        "docs/REVIEW.md": "not read below the root\n", "docs/CONVENTIONS.md": "no\n", "docs/.cursorrules": "no\n", "pkg/notes.md": "no\n",
        ".github/instructions/x/deep.instructions.md": "---\napplyTo: '**'\n---\nx\n",
    })
    r = walk(root)
    assert {f.path: (f.kind, globs(f)) for f in r.files} == {
        ".github/instructions/x/deep.instructions.md": ("scoped", ["**"]),
        "docs/AGENTS.md": ("nested", ["docs/**"]),
        "pkg/.cursor/rules/a.mdc": ("mdc", ["pkg/src/**"]),  # a rules folder below the root: its globs are relative to its own folder
        "pkg/CLAUDE.local.md": ("local", ["pkg/**"]),
    }


def test_a_cline_txt_rule_is_reported_because_the_scan_cannot_read_it(tmp_path):
    root = build(tmp_path, {
        ".clinerules/style.md": "s\n", ".clinerules/style.txt": "text rule\n", ".roo/rules/deep/more.txt": "t\n", ".clinerules/hooks/run.sh": "#!/bin/sh\n",
        "notes.txt": "elsewhere\n",
    })
    r = walk(root)
    assert paths(r) == [".clinerules/style.md"]
    assert codes(r) == [("unscanned-name", ".clinerules/style.txt", "warn"), ("unscanned-name", ".roo/rules/deep/more.txt", "warn")]


# ---- what is in a SourceFile ------------------------------------------------------------------------------------------------------------------


def test_meta_keeps_eol_and_bom_and_the_text_is_clean(tmp_path):
    raw = b"\xef\xbb\xbf# Rules\r\n\r\n- Use `pnpm`.\r\n"
    root = build(tmp_path, {"AGENTS.md": raw})
    (f,) = walk(root).files
    assert (f.meta.eol, f.meta.bom, f.meta.bytes) == ("\r\n", True, len(raw))
    assert [(b.type, b.text) for b in f.blocks] == [("heading", "# Rules"), ("bullet", "- Use `pnpm`.")]


def test_a_source_file_lists_the_imports_it_contains(tmp_path):
    root = build(tmp_path, {
        "CLAUDE.md": "See @README.md and @docs/a.md, @missing.md, @../outside.md and @~/notes.md.\n\n`@inline.md` and me@example.com are not imports.\n"
                     "\n```\n@fenced.md\n```\n\nAn Antigravity label: @[rules](docs/a.md)\n",
        "README.md": "Readme.\n", "docs/a.md": "Doc, with @README.md inside it.\n",
    })
    (f,) = walk(root).files
    assert [(e.target, e.status) for e in f.imports] == [
        ("../outside.md", "outside-root"), ("README.md", "ok"), ("docs/a.md", "ok"), ("missing.md", "missing"), ("~/notes.md", "home"),
    ]  # the references in this file only (not the ones inside README.md or docs/a.md), whichever tool follows them; the activations say who does
    assert all(e.src == "CLAUDE.md" and e.depth == 1 for e in f.imports)
    assert walk(build(tmp_path, {"AGENTS.md": "No imports here.\n"}, name="plain")).files[0].imports == ()


def test_listing_imports_reads_no_target_and_never_goes_through_a_link(tmp_path, monkeypatch):
    root = build(tmp_path, {"CLAUDE.md": "@README.md @docs/a.md @linked.md\n", "README.md": "Readme.\n", "docs/a.md": "Doc.\n", "real.md": "x\n"})
    opened = []
    real_open = os.open
    monkeypatch.setattr(os, "open", lambda path, *a, **k: (opened.append(os.path.basename(os.fspath(path))), real_open(path, *a, **k))[1])
    monkeypatch.setattr(discover, "has_link_below", lambda p, r: p.name == "linked.md")  # stands in for a symlink to a file
    (root / "linked.md").write_text("target\n", encoding="utf-8")
    (f,) = walk(root).files
    assert [(e.target, e.status) for e in f.imports] == [("README.md", "ok"), ("docs/a.md", "ok"), ("linked.md", "missing")]  # a link is no target
    assert [p for p in opened if p != ".gitmodules"] == ["CLAUDE.md"]  # the instruction file was read, and nothing it points at


def test_the_imports_fixture_lists_the_direct_imports_of_its_one_instruction_file(tmp_path):
    (f,) = walk(repo_factory.make("imports", tmp_path / "repo")).files
    assert [(e.target, e.status) for e in f.imports] == [
        ("../outside.md", "outside-root"), ("README.md", "ok"), ("docs/cyc-a.md", "ok"), ("hops/h1.md", "ok"), ("~/home-notes.md", "home"),
    ]


def test_broken_frontmatter_is_recorded_and_a_rule_is_never_taken_for_a_root_file(tmp_path):
    R = ".clinerules/"
    root = build(tmp_path, {
        R + "unclosed.md": "---\npaths:\n  - src/**\nBody, and the closing fence is missing.\n",
        R + "badlist.md": "---\npaths: [src/**\n---\nBody\n",
        "AGENTS.md": "---\nA horizontal rule, never closed.\n",
    })
    r = walk(root)
    by = {f.path: f for f in r.files}
    for name in ("unclosed.md", "badlist.md"):
        f = by[R + name]
        assert f.frontmatter_broken and f.frontmatter == {} and f.scope == Scope(frozenset()) and f.scope != Scope.ROOT  # unusable, never root
    root_file = by["AGENTS.md"]
    assert root_file.frontmatter_broken and root_file.scope == Scope.ROOT  # a root file takes no scope from its frontmatter
    assert [b.start for b in by[R + "unclosed.md"].blocks][0] == 1  # the whole text is the content, from line 1


def test_scope_that_cannot_be_used_is_never_widened_to_root(tmp_path):
    root = build(tmp_path, {
        ".claude/rules/bad.md": "---\npaths: 'src\\app/**'\n---\nx\n",
        ".kiro/steering/api.md": "---\ninclusion: fileMatch\nfileMatchPattern: '*.ts'\n---\nx\n",
        ".kiro/steering/always.md": "x\n",
    })
    r = walk(root)
    by = {f.path: f for f in r.files}
    assert by[".claude/rules/bad.md"].scope == Scope(frozenset()) and by[".kiro/steering/api.md"].scope == Scope(frozenset())
    assert by[".kiro/steering/always.md"].scope == Scope.ROOT  # no frontmatter: always, as the registry says
    assert sorted(codes(r)) == [("frontmatter-scope-unusable", ".claude/rules/bad.md", "warn"), ("frontmatter-scope-unusable", ".kiro/steering/api.md", "warn")]
