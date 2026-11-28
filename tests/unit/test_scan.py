"""scan(): the inventory of a project. The activation matrix per surface, the metrics in est. tokens, and every finding, with no text in it."""

import json
import time
from dataclasses import asdict
from pathlib import Path

import pytest
import repo_factory
from fs_support import build, put
from onemanband import model, textutil
from onemanband import scan as scan_mod
from onemanband.registry import TIER1, load_registry
from onemanband.scan import SurfaceMetrics, scan

GOLDEN = Path(__file__).parent.parent / "fixtures" / "golden" / "sprawl"
MATRIX_SURFACES = [*TIER1, "windsurf", "zed", "cline"]


def env_of(tmp_path):
    return {"HOME": str(tmp_path / "home")}


def do_scan(root, tmp_path, **kw):
    """The scan as the tests run it: a fake home, Linux paths, and the upward CLAUDE.md search bounded at the repo's parent."""
    opts = {
        "surfaces": None, "mode": "lossless", "keep_scoped": False, "user_level": "report", "excludes": [],
        "claude_mode": "claude-md-or-agents-md", "env": env_of(tmp_path), "platform": "linux", "home": root.parent,
    }
    return scan(root, **{**opts, **kw})


def keys(findings):
    return [(f.code, f.path) for f in findings]


def tokens(text):
    return textutil.est_tokens(text)


def matrix_of(inv, sid):
    return {"activations": [[a.file, a.state, a.via, a.order, a.dup_of, a.reason] for a in inv.activations[sid]], "metrics": asdict(inv.metrics[sid])}


# ---- the golden outputs for the sprawling project -----------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def sprawl_inv(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("sprawl")
    return do_scan(repo_factory.make("sprawl", tmp / "repo"), tmp, surfaces=MATRIX_SURFACES)


@pytest.mark.parametrize("sid", MATRIX_SURFACES)
def test_activation_matrix_sprawl(sprawl_inv, sid):
    golden = json.loads((GOLDEN / "matrix" / f"{sid}.json").read_text(encoding="utf-8"))
    assert matrix_of(sprawl_inv, sid) == golden


def test_findings_sprawl(sprawl_inv):
    inv = sprawl_inv
    golden = json.loads((GOLDEN / "findings.json").read_text(encoding="utf-8"))
    assert [[f.code, f.path, f.line, f.severity] for f in inv.findings] == golden
    assert len(set(keys(inv.findings))) == len(inv.findings)  # one finding per (code, path), whatever the number of resolvers that saw it


# ---- the inventory itself ---------------------------------------------------------------------------------------------------------------------


def test_inventory_totals_ids_and_the_selection(tmp_path):
    root = repo_factory.make("sprawl", tmp_path / "repo")
    inv = do_scan(root, tmp_path)
    assert [f.id for f in inv.files] == [f"F{i}" for i in range(1, 17)] and inv.root == root
    assert inv.blocks_total == sum(len(f.blocks) for f in inv.files)
    assert inv.est_tokens_total == sum(tokens((root / f.path).read_text(encoding="utf-8")) for f in inv.files)
    # what the repository shows: .claude, the Copilot files, .cursor, .gemini and .agents; not Codex or Windsurf, which leave no trace in it
    assert inv.surfaces_detected == ["claude-code", "copilot-vscode", "copilot-github", "cursor", "gemini-cli", "antigravity"]
    assert inv.surfaces_selected == inv.surfaces_detected and list(inv.activations) == inv.surfaces_selected and list(inv.metrics) == inv.surfaces_selected
    assert inv.options == {"mode": "lossless", "keep_scoped": False, "user_level": "report", "claude_mode": "claude-md-or-agents-md", "excludes": [], "denied_by_policy": []}
    assert inv.tokens["AGENTS.md"] == tokens((root / "AGENTS.md").read_text(encoding="utf-8")) and inv.tokens["README.md"] > 0  # imports count too


def test_surfaces_asked_for_unknown_and_nothing_detected(tmp_path):
    root = repo_factory.make("zed-shadow", tmp_path / "repo")
    assert do_scan(root, tmp_path).surfaces_detected == ["cursor"]  # `.cursorrules` is Cursor's file; AGENTS.md names no tool
    plain = build(tmp_path, {"AGENTS.md": "a\n"}, name="plain")
    inv = do_scan(plain, tmp_path)
    assert inv.surfaces_detected == [] and inv.surfaces_selected == [s for s in TIER1 if s != "copilot-instructions-only"]  # the Tier 1 surfaces that need no mirror
    assert do_scan(root, tmp_path, surfaces=["codex", "zed", "codex"]).surfaces_selected == ["codex", "zed"]
    with pytest.raises(ValueError, match="unknown surface"):
        do_scan(root, tmp_path, surfaces=["codex", "emacs"])


def test_a_policy_can_deny_a_surface_and_cap_the_user_level(tmp_path):
    root = repo_factory.make("sprawl", tmp_path / "repo")
    cfg = tmp_path / "home" / ".config" / "onemanband"
    put(cfg, "config.toml", 'deny_surfaces = ["cursor"]\nuser_level = "off"\n')
    inv = do_scan(root, tmp_path, user_level="analyze")
    assert "cursor" in inv.surfaces_detected and "cursor" not in inv.surfaces_selected and inv.options["denied_by_policy"] == ["cursor"]
    assert inv.options["user_level"] == "off"  # the policy is an upper bound: it narrows the request, never widens it


def test_bad_options_are_refused(tmp_path):
    root = repo_factory.make("zed-shadow", tmp_path / "repo")
    for bad in ({"mode": "heavy"}, {"user_level": "all"}, {"claude_mode": "both"}, {"excludes": ["a\\b"]}):
        with pytest.raises(ValueError):
            do_scan(root, tmp_path, **bad)


def test_excludes_keep_a_path_out_of_files_and_out_of_every_activation(tmp_path):
    root = repo_factory.make("sprawl", tmp_path / "repo")
    inv = do_scan(root, tmp_path, excludes=["packages/legacy/**"])
    assert "packages/legacy/AGENTS.md" not in [f.path for f in inv.files]
    assert not [a for acts in inv.activations.values() for a in acts if a.file.startswith("packages/legacy")]
    assert ("packages/legacy", "excluded") in inv.skipped


def test_claude_mode_is_passed_to_the_resolver(tmp_path):
    root = repo_factory.make("sprawl", tmp_path / "repo")
    default = {a.file: a.state for a in do_scan(root, tmp_path).activations["claude-code"]}
    both = {a.file: a.state for a in do_scan(root, tmp_path, claude_mode="claude-md-and-agents-md").activations["claude-code"]}
    assert default["AGENTS.md"] == "not-loaded" and both["AGENTS.md"] == "always"  # a CLAUDE.md is present: Claude Code skips AGENTS.md in the default mode


def test_a_big_docs_tree_does_not_hide_an_instruction_file(tmp_path):
    tree = {"AGENTS.md": "- Use `pnpm`.\n", "src/AGENTS.md": "- A rule for src.\n", "CLAUDE.md": "See @docs/d1500.md\n", ".cursor/rules/old.md": "- plain\n"}
    surfaces = ["claude-code", "codex", "cursor", "copilot-cli", "gemini-cli", "windsurf", "zed"]
    small = do_scan(build(tmp_path, {**tree, "docs/d1500.md": "Doc 1500.\n"}, name="small"), tmp_path, surfaces=surfaces)
    big = do_scan(build(tmp_path, {**tree, **{f"docs/d{i}.md": f"Doc {i}.\n" for i in range(2001)}}, name="big"), tmp_path, surfaces=surfaces)
    # 2 001 documents: one more than the cap, and none of them is an instruction file. src/AGENTS.md is read after them in the walk
    assert big.activations == small.activations and big.metrics == small.metrics
    assert "too-many-files" not in [f.code for f in big.findings]
    claude = {(a.file, a.state, a.via) for a in big.activations["claude-code"]}
    assert ("src/AGENTS.md", "on-demand", None) in claude  # as the registry says: read when Claude works in src/
    assert ("docs/d1500.md", "always", "CLAUDE.md") in claude  # an import of a document is served by the disk fallback
    assert ("src/AGENTS.md", "on-demand") in {(a.file, a.state) for a in big.activations["cursor"]} and (".cursor/rules/old.md", "not-loaded") in {
        (a.file, a.state) for a in big.activations["cursor"]
    }  # and a plain .md in a rules folder is still reported by Cursor


def test_names_a_tool_is_configured_with_are_found_in_a_big_docs_tree(tmp_path):
    settings = {".gemini/settings.json": '{"context": {"fileName": ["CONTEXT.md"]}}', "CONTEXT.md": "c\n", "pkg/CONTEXT.md": "n\n"}
    root = build(tmp_path, {**settings, **{f"docs/d{i}.md": "d\n" for i in range(2001)}})
    inv = do_scan(root, tmp_path, surfaces=["gemini-cli"])
    assert {(a.file, a.state) for a in inv.activations["gemini-cli"]} == {("CONTEXT.md", "always"), ("pkg/CONTEXT.md", "on-demand")}


def test_the_production_scan_looks_for_a_claude_md_above_the_repo_all_the_way_up(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "a\n"}, name="a/b/repo")
    (tmp_path / "CLAUDE.md").write_text("A parent directory's file.\n", encoding="utf-8")
    ceiling = do_scan(root, tmp_path, home=tmp_path / "a")  # a test may bound the search: the file above the ceiling is not seen
    assert "claude-agents-md-suppressed" not in [f.code for f in ceiling.findings]
    production = do_scan(root, tmp_path, home=None)  # no home argument: to the root of the file system, as in production
    (f,) = [f for f in production.findings if f.code == "claude-agents-md-suppressed"]
    assert (tmp_path / "CLAUDE.md").resolve().as_posix() in f.detail


# ---- duplicates --------------------------------------------------------------------------------------------------------------------------------


def test_duplicate_load_reported(tmp_path):
    agents = "- Use `pnpm` for all package tasks.\n- Keep pull requests small.\n"
    root = build(tmp_path, {
        "AGENTS.md": agents, "CLAUDE.md": "@AGENTS.md\n", "GEMINI.md": "@AGENTS.md\n@[rules](AGENTS.md)\n",
        ".gemini/settings.json": '{"context": {"fileName": ["GEMINI.md", "AGENTS.md"]}}',
    })
    inv = do_scan(root, tmp_path, surfaces=["claude-code", "copilot-cli", "gemini-cli", "antigravity"])
    for sid in ("copilot-cli", "gemini-cli", "antigravity"):  # the same file reaches the surface twice: through an import and on its own
        loads = [a for a in inv.activations[sid] if a.file == "AGENTS.md"]
        assert sorted(a.reason or "" for a in loads) == ["", "double-load"], sid  # two activations of the one file, the second marked
        assert inv.metrics[sid].duplicate == tokens(agents), sid  # the repeated load counts as duplicate tokens
    assert inv.metrics["claude-code"].duplicate == 0  # an import in Claude Code is a single load
    (f,) = [f for f in inv.findings if f.code == "double-load"]
    assert f.path == "AGENTS.md" and f.severity == "warn"
    assert all(sid in f.detail for sid in ("copilot-cli", "gemini-cli", "antigravity"))  # one finding, and it says which surfaces


def test_identical_copies_are_duplicates_unless_the_surface_dedupes_them(tmp_path):
    text = "- Use `pnpm`.\n- Keep pull requests small.\n"
    root = build(tmp_path, {"AGENTS.md": text, ".github/copilot-instructions.md": text, "CLAUDE.md": text})
    inv = do_scan(root, tmp_path, surfaces=["copilot-vscode", "copilot-github", "copilot-cli"])
    t = tokens(text)
    assert inv.metrics["copilot-vscode"].always == 2 * t and inv.metrics["copilot-vscode"].duplicate == t  # no de-duplication documented: paid twice
    assert inv.metrics["copilot-github"].always == 3 * t and inv.metrics["copilot-github"].duplicate == 2 * t
    cli = inv.metrics["copilot-cli"]  # documented: identical copies are read once, so there is nothing loaded twice
    assert cli.always == t and cli.duplicate == 0 and cli.files == 1
    assert [(a.file, a.dup_of) for a in inv.activations["copilot-cli"]] == [
        (".github/copilot-instructions.md", None), ("AGENTS.md", ".github/copilot-instructions.md"), ("CLAUDE.md", ".github/copilot-instructions.md"),
    ]


def test_equal_blocks_in_different_files_are_duplicate_tokens(tmp_path):
    shared = "- Prefer named exports.\n"
    root = build(tmp_path, {"AGENTS.md": "- Use `pnpm`.\n" + shared, ".github/copilot-instructions.md": shared + "- Use Copilot Chat.\n"})
    m = do_scan(root, tmp_path, surfaces=["copilot-vscode"]).metrics["copilot-vscode"]
    assert m.duplicate == tokens("- Prefer named exports.") and m.always == tokens("- Use `pnpm`.\n" + shared) + tokens(shared + "- Use Copilot Chat.\n")
    assert 0 < m.duplicate < m.always


def test_a_consolidated_project_loads_nothing_twice(tmp_path):
    root = repo_factory.make("consolidated", tmp_path / "repo")
    inv = do_scan(root, tmp_path, surfaces=["claude-code", "codex", "copilot-vscode", "copilot-cli", "cursor", "gemini-cli", "antigravity"])
    assert {sid: m.duplicate for sid, m in inv.metrics.items()} == {sid: 0 for sid in inv.metrics}
    assert "double-load" not in [f.code for f in inv.findings]
    assert inv.metrics["codex"].always == tokens((root / "AGENTS.md").read_text(encoding="utf-8")) and inv.metrics["codex"].files == 1


def test_metrics_count_always_scoped_the_on_demand_index_and_files(tmp_path):
    style = "---\ndescription: Code style\nalwaysApply: true\n---\n- Use 2-space indentation.\n"
    ts = "---\nglobs: '**/*.ts'\n---\n- Enable `strict` mode.\n"
    review = "---\ndescription: Use when reviewing a pull request.\n---\n- Check that every change has a test.\n"
    root = build(tmp_path, {".cursor/rules/style.mdc": style, ".cursor/rules/ts.mdc": ts, ".cursor/rules/review.mdc": review, ".cursor/rules/manual.mdc": "- Manual.\n"})
    inv = do_scan(root, tmp_path, surfaces=["cursor"])
    assert inv.metrics["cursor"] == SurfaceMetrics(
        always=tokens(style), scoped=tokens(ts), on_demand_index=tokens("Use when reviewing a pull request."), duplicate=0, files=4,
    )  # the manual rule is a file the tool can read; its index costs nothing


# ---- unverified activations -------------------------------------------------------------------------------------------------------------------


def test_unverified_activations_keep_their_state_and_reason_and_are_never_hoisted_to_root(tmp_path):
    root = build(tmp_path, {
        ".kiro/steering/api.md": "---\ninclusion: fileMatch\nfileMatchPattern: '*.ts'\n---\n- Kiro scopes this file.\n",
        ".continue/rules/ts.md": "---\nglobs: '**/*.ts'\n---\n- Continue scopes this file.\n",
        ".clinerules/broken.md": "---\npaths:\n  - src/**\nThe closing fence is missing.\n",
    })
    inv = do_scan(root, tmp_path, surfaces=["kiro", "continue", "cline"])
    got = {(sid, a.file): (a.state, a.reason) for sid, acts in inv.activations.items() for a in acts}
    assert got == {
        ("kiro", ".kiro/steering/api.md"): ("always", "unverified"),  # an upper bound, reported as one
        ("continue", ".continue/rules/ts.md"): ("always", "unverified"),
        ("cline", ".clinerules/broken.md"): ("always", "frontmatter-broken"),  # what Cline does with a broken file: recorded as it is
    }
    scope = {f.path: sorted(f.scope.globs) for f in inv.files}
    assert scope == {".kiro/steering/api.md": [], ".continue/rules/ts.md": ["**/*.ts"], ".clinerules/broken.md": []}  # none of them is taken for a root file
    assert not [a for acts in inv.activations.values() for a in acts if "verified" in (a.reason or "").replace("unverified", "")]
    assert inv.metrics["kiro"].always > 0  # counted as always-on: the upper bound


# ---- findings -----------------------------------------------------------------------------------------------------------------------------------


def test_secret_finding_has_no_value(tmp_path):
    root = repo_factory.make("secrets", tmp_path / "repo")
    inv = do_scan(root, tmp_path)
    found = [(f.code, f.path, f.line, f.severity) for f in inv.findings if f.code.startswith("secret:")]
    assert found == [
        ("secret:github-pat", ".cursor/rules/deploy.mdc", 2, "fail"),  # a secret in the frontmatter is found too
        ("secret:aws-access-key", "AGENTS.md", 4, "fail"), ("secret:generic-secret", "AGENTS.md", 5, "fail"),
        ("secret:github-pat", "AGENTS.md", 3, "fail"), ("secret:private-key-block", "AGENTS.md", 9, "fail"), ("secret:url-credentials", "AGENTS.md", 6, "fail"),
    ]
    blob = json.dumps(scan_mod.inventory_json(inv)) + scan_mod.card(inv) + "\n".join(f"{f.code} {f.path} {f.detail}" for f in inv.findings)
    S = repo_factory.SECRETS
    pieces = [  # each value, and the part of it that is the secret
        S["github-pat"], S["github-pat#fine"], S["aws-access-key"], S["generic-secret"], S["generic-secret"].split("=")[1],
        S["url-credentials"], S["url-credentials"].split(":")[2].split("@")[0], *S["private-key-block"].split("\n")[1:-1],
    ]
    assert len(pieces) == 12 and all(len(p) >= 14 for p in pieces)
    assert [p for p in pieces if p in blob] == []  # nothing of a secret is in what the scan reports


def test_hidden_unicode_finding_names_the_places_and_never_the_characters(tmp_path):
    root = repo_factory.make("hidden-unicode", tmp_path / "repo")
    inv = do_scan(root, tmp_path)
    (f,) = [f for f in inv.findings if f.code == "hidden-unicode"]
    assert (f.path, f.line, f.severity) == ("AGENTS.md", 3, "warn")
    assert "line(s) 3, 4" in f.detail and "ZERO WIDTH SPACE" in f.detail and "RIGHT-TO-LEFT OVERRIDE" in f.detail and "TAG LATIN SMALL LETTER G" in f.detail
    assert f.detail.isascii()  # the characters themselves are not in the report


def test_text_findings_locate_a_match_in_one_pass_whatever_the_size_of_the_file():
    secret = repo_factory.SECRETS["github-pat"]
    key = repo_factory.SECRETS["private-key-block"]
    started = time.perf_counter()
    big = "- A rule.\n" * 30_000 + f"token {secret}\n" + key + "\n"
    found = scan_mod.text_findings("AGENTS.md", big)
    assert [(f.code, f.line) for f in found] == [("secret:github-pat", 30_001), ("secret:private-key-block", 30_002)]  # a spanning match: its first line
    hostile = "ab" + "\u200b" * 300_000 + "\ncd\n" + "\u202e\n"  # a hit per character must not cost a scan of the text each
    found = scan_mod.text_findings("AGENTS.md", hostile)
    assert [(f.code, f.line) for f in found] == [("hidden-unicode", 1)]
    assert "300001 hidden character(s) on line(s) 1, 3" in found[0].detail and "ZERO WIDTH SPACE" in found[0].detail
    assert time.perf_counter() - started < 20  # a pass per line or per hit takes minutes here


def test_fixture_like_finding(tmp_path):
    root = build(tmp_path, {
        "AGENTS.md": "a\n", "tests/fixtures/app/AGENTS.md": "f\n", "docs/examples/CLAUDE.md": "e\n", "latest/AGENTS.md": "not a test folder\n",
        "my-golden-files/GEMINI.md": "g\n", "src/__tests__/AGENTS.md": "t\n",
    })
    inv = do_scan(root, tmp_path)
    found = [(f.path, f.severity) for f in inv.findings if f.code == "fixture-like"]
    assert found == [("docs/examples/CLAUDE.md", "warn"), ("my-golden-files/GEMINI.md", "warn"), ("src/__tests__/AGENTS.md", "warn"), ("tests/fixtures/app/AGENTS.md", "warn")]


def test_legacy_and_shadowed_findings(tmp_path):
    root = repo_factory.make("zed-shadow", tmp_path / "repo")
    inv = do_scan(root, tmp_path, surfaces=["zed", "cursor"])
    assert [(f.code, f.path, f.severity) for f in inv.findings if f.code in ("legacy-file", "shadowed:zed")] == [
        ("legacy-file", ".cursorrules", "info"), ("shadowed:zed", "AGENTS.md", "warn"),  # in path order
    ]
    assert [(a.file, a.state, a.reason) for a in inv.activations["zed"]] == [(".cursorrules", "always", None), ("AGENTS.md", "shadowed", "first-match:.cursorrules")]
    assert inv.metrics["zed"].always == tokens((root / ".cursorrules").read_text(encoding="utf-8")) and inv.metrics["zed"].files == 1


def test_discovery_findings_are_in_the_inventory_once(tmp_path):
    root = repo_factory.make("huge", tmp_path / "repo")
    inv = do_scan(root, tmp_path)
    assert sorted((f.code, f.path) for f in inv.findings if f.code == "oversized") == [("oversized", "CLAUDE.md"), ("oversized", "GEMINI.md")]  # the view and discovery both saw them
    assert [f.path for f in inv.files] == ["AGENTS.md"] and ("CLAUDE.md", "oversized") in inv.skipped


def test_every_resolver_gets_its_own_view(tmp_path, monkeypatch):
    root = build(tmp_path, {"AGENTS.md": "a\n", "CLAUDE.md": "x" * (1_048_576 + 1)})  # the view and discovery both report `oversized` for CLAUDE.md
    seen = []

    def resolver(name):
        def resolve(view, ctx):
            seen.append((name, id(view), [f.code for f in view.findings]))
            view.add("double-load", f"{name}.md", "warn", f"added by {name}")
            return []

        return resolve

    monkeypatch.setattr(scan_mod, "RESOLVERS", {"codex": resolver("codex"), "zed": resolver("zed")})
    inv = do_scan(root, tmp_path, surfaces=["codex", "zed"])
    assert len({i for _, i, _ in seen}) == 2  # a view each
    assert seen[1][2] == ["oversized"]  # what the first resolver added did not reach the second
    assert sorted(keys(inv.findings)) == [("double-load", "codex.md"), ("double-load", "zed.md"), ("oversized", "CLAUDE.md")]  # and the base findings are not doubled


def test_resolvers_run_twice_do_not_double_a_finding(tmp_path):
    root = build(tmp_path, {".claude/rules/x.md": "---\npaths:\n  - src/**\nBody, and the closing fence is missing.\n"})
    inv = do_scan(root, tmp_path, surfaces=["claude-code", "cursor", "windsurf", "cline", "antigravity"])
    assert keys(inv.findings).count(("frontmatter-broken", ".claude/rules/x.md")) == 1


# ---- user-level files ----------------------------------------------------------------------------------------------------------------------------


def user_home(tmp_path):
    home = tmp_path / "home"
    put(home, ".claude/CLAUDE.md", "User level: reply in English.\n")
    put(home, ".claude/rules/mine.md", "---\npaths:\n  - src/**\n---\nMy own rule.\n")
    return home


def test_user_level_off_report_and_analyze(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    home = user_home(tmp_path)
    user = (home / ".claude" / "CLAUDE.md").as_posix()
    off = do_scan(root, tmp_path, surfaces=["claude-code"], user_level="off")
    assert [a.file for a in off.activations["claude-code"]] == ["AGENTS.md"] and not [f for f in off.files if f.trust != "project"]
    assert off.metrics["claude-code"].always == tokens("a\n")
    report = do_scan(root, tmp_path, surfaces=["claude-code"], user_level="report")
    assert [(a.file, a.state, a.reason) for a in report.activations["claude-code"]][:2] == [(user, "always", "user"), ((home / ".claude" / "rules" / "mine.md").as_posix(), "scoped", "user")]
    assert report.metrics["claude-code"].always == tokens("a\n") + tokens("User level: reply in English.\n")  # measured ...
    assert not [f for f in report.files if f.trust != "project"] and report.est_tokens_total == tokens("a\n")  # ... and never sent to the model
    analyze = do_scan(root, tmp_path, surfaces=["claude-code"], user_level="analyze")
    users = [f for f in analyze.files if f.trust == "user"]
    assert [(f.path, f.kind, f.id) for f in users] == [(user, "user", "F2"), ((home / ".claude" / "rules" / "mine.md").as_posix(), "user", "F3")]
    assert sorted(users[1].scope.globs) == ["src/**"] and analyze.est_tokens_total > report.est_tokens_total  # now they are sources, in the totals


def test_a_user_level_file_that_cannot_be_read_is_a_finding_in_analyze_mode(tmp_path, monkeypatch):
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    user_home(tmp_path)
    real = scan_mod.read_instruction

    def fake(path, *, root, **kw):
        if Path(path).name == "mine.md":
            raise PermissionError("denied")
        return real(path, root=root, **kw)

    monkeypatch.setattr(scan_mod, "read_instruction", fake)
    inv = do_scan(root, tmp_path, surfaces=["claude-code"], user_level="analyze")
    assert [(f.code, Path(f.path).name, f.severity) for f in inv.findings if f.code == "unreadable"] == [("unreadable", "mine.md", "warn")]
    assert [Path(f.path).name for f in inv.files if f.trust == "user"] == ["CLAUDE.md"]


# ---- the other fixtures ------------------------------------------------------------------------------------------------------------------------


def test_the_imports_fixture_reports_every_import_problem_and_counts_what_is_imported(tmp_path):
    root = repo_factory.make("imports", tmp_path / "repo")
    inv = do_scan(root, tmp_path, surfaces=["claude-code"])
    assert [f.path for f in inv.files] == ["CLAUDE.md"]  # the README and the docs are imported, they are not instruction files
    assert sorted((f.code, f.path) for f in inv.findings) == [
        ("import-cycle", "docs/cyc-b.md"), ("import-home", "CLAUDE.md"), ("import-outside-root", "CLAUDE.md"), ("import-too-deep", "hops/h4.md"),
    ]
    acts = {a.file: (a.state, a.via, a.reason) for a in inv.activations["claude-code"]}
    assert acts["README.md"] == ("always", "CLAUDE.md", None) and acts["hops/h5.md"] == ("not-loaded", "hops/h4.md", "import-too-deep")
    always = [f for f, (state, _, _) in acts.items() if state == "always"]
    assert inv.metrics["claude-code"].always == sum(inv.tokens[f] for f in always) and inv.metrics["claude-code"].files == 8
    assert inv.tokens["README.md"] == tokens((root / "README.md").read_text(encoding="utf-8"))  # what an import pulls in is paid for in every session


def test_the_claude_trap_fixture_shows_both_blockers(tmp_path):
    root = repo_factory.make("claude-trap", tmp_path / "repo")
    inv = do_scan(root, tmp_path, surfaces=["claude-code", "codex"])
    assert {a.file: (a.state, a.reason) for a in inv.activations["claude-code"]} == {"CLAUDE.local.md": ("always", None), "AGENTS.md": ("not-loaded", "claude-md-present")}
    assert [(a.file, a.state) for a in inv.activations["codex"]] == [("AGENTS.md", "always")]  # Codex still reads it
    (f,) = [f for f in inv.findings if f.code == "claude-agents-md-suppressed"]
    assert "CLAUDE.local.md" in f.detail and (tmp_path / "CLAUDE.md").resolve().as_posix() in f.detail  # the one in the parent directory too


def test_the_monorepo_fixture_scopes_nested_files_to_their_folders(tmp_path):
    root = repo_factory.make("monorepo", tmp_path / "repo")
    inv = do_scan(root, tmp_path, surfaces=["claude-code", "codex", "cursor"])
    assert {f.path: (f.kind, sorted(f.scope.globs)) for f in inv.files} == {
        "AGENTS.md": ("root", ["**"]), "apps/AGENTS.md": ("nested", ["apps/**"]), "apps/web/AGENTS.md": ("nested", ["apps/web/**"]),
        "apps/web/src/AGENTS.md": ("nested", ["apps/web/src/**"]), "packages/legacy/CLAUDE.md": ("nested", ["packages/legacy/**"]),
    }
    states = {sid: {a.file: a.state for a in acts} for sid, acts in inv.activations.items()}
    assert states["claude-code"] == {"AGENTS.md": "always", "apps/AGENTS.md": "on-demand", "apps/web/AGENTS.md": "on-demand",
                                     "apps/web/src/AGENTS.md": "on-demand", "packages/legacy/CLAUDE.md": "on-demand"}  # read when Claude reads a file there
    assert states["codex"]["AGENTS.md"] == "always" and {s for f, s in states["codex"].items() if f != "AGENTS.md"} == {"not-loaded"}  # the session starts at the root
    assert inv.metrics["claude-code"].always == tokens((root / "AGENTS.md").read_text(encoding="utf-8")) and inv.metrics["claude-code"].files == 5


def test_the_italian_fixture_is_scanned_like_any_other(tmp_path):
    root = repo_factory.make("italian", tmp_path / "repo")
    inv = do_scan(root, tmp_path, surfaces=["copilot-vscode"])
    assert [(f.path, f.kind) for f in inv.files] == [(".github/copilot-instructions.md", "root"), ("AGENTS.md", "root"), ("CLAUDE.md", "root")]
    assert inv.metrics["copilot-vscode"].duplicate == tokens("- Preferisci le esportazioni con nome.")  # the same Italian bullet in both files it reads
    assert all(f.blocks for f in inv.files) and inv.blocks_total == sum(len(f.blocks) for f in inv.files)


# ---- the card ------------------------------------------------------------------------------------------------------------------------------------


def test_the_card_for_the_sprawling_project(sprawl_inv):
    text = scan_mod.card(sprawl_inv, batches=1)
    assert text == (GOLDEN / "card.txt").read_text(encoding="utf-8").rstrip("\n") and text.isascii()
    lines = text.splitlines()
    assert lines[0] == "Sound check... 16 instruction files, 12 surfaces in use, 4 shadowed, 0 secrets."
    assert any(ln.startswith("zed") and ln.endswith("first match is .cursorrules: shadows 4") for ln in lines)  # what the spec shows for Zed
    assert any(ln.startswith("claude-code") and ln.endswith("AGENTS.md skipped: a CLAUDE.md is present") for ln in lines)


def test_the_card_counts_in_the_singular_and_lists_what_was_skipped(tmp_path):
    root = repo_factory.make("vendored", tmp_path / "repo")
    text = scan_mod.card(do_scan(root, tmp_path), batches=1)
    assert text.startswith("Sound check... 1 instruction file, 8 surfaces in use, 0 shadowed, 0 secrets.\n")
    assert "Skipped: excluded 1, submodule 1, vendored 4" in text and "Nothing is loaded twice" in text


def test_the_card_recommends_keep_scoped_when_inlining_would_outweigh_the_always_on_load(tmp_path):
    scoped = "---\nglobs: 'src/**'\n---\n" + "- A scoped rule that says something about the code in this folder.\n" * 40
    root = build(tmp_path, {"AGENTS.md": "- Short.\n", ".cursor/rules/big.mdc": scoped})
    asked = scan_mod.card(do_scan(root, tmp_path, surfaces=["cursor"]))
    assert "consider --keep-scoped" in asked
    assert "consider --keep-scoped" not in scan_mod.card(do_scan(root, tmp_path, surfaces=["cursor"], keep_scoped=True))


# ---- no text ---------------------------------------------------------------------------------------------------------------------------------------


def test_the_inventory_json_has_no_instruction_text(tmp_path):
    root = repo_factory.make("sprawl", tmp_path / "repo")
    inv = do_scan(root, tmp_path, surfaces=MATRIX_SURFACES)
    blob = json.dumps(scan_mod.inventory_json(inv))
    doc = json.loads(blob)
    assert doc["schema"] == 1 and [f["id"] for f in doc["files"]] == [f.id for f in inv.files] and set(doc) >= {"activations", "metrics", "findings", "tokens", "options"}
    for f in inv.files:
        for line in (root / f.path).read_text(encoding="utf-8").splitlines():
            assert len(line) < 12 or line not in blob, line  # no line of any source file, and no frontmatter value
    assert "Code style" not in blob and "vitest" not in blob
    first = doc["files"][0]
    assert set(first) == {"id", "path", "kind", "trust", "scope", "scope_usable", "sha256", "bytes", "eol", "bom", "frontmatter_broken", "blocks", "imports"}
    assert set(first["blocks"][0]) == {"id", "type", "start", "end"}
    claude = next(f for f in doc["files"] if f["path"] == "CLAUDE.md")
    assert claude["imports"] == [{"target": "README.md", "status": "ok"}]


def test_every_finding_a_scan_reports_is_a_declared_code(tmp_path):
    seen = set()
    for name in ("sprawl", "secrets", "hidden-unicode", "huge", "vendored", "imports", "claude-trap", "zed-shadow", "italian", "monorepo", "consolidated"):
        root = repo_factory.make(name, tmp_path / name)
        inv = do_scan(root, tmp_path, surfaces=list(load_registry().ids()))
        seen |= {f.code for f in inv.findings}
    for f in inv.findings:
        assert f.severity in ("info", "warn", "fail") and f.detail.strip() and f.path
    assert {"secret:aws-access-key", "hidden-unicode", "oversized", "import-cycle", "claude-agents-md-suppressed", "legacy-file"} <= seen  # not vacuous
    assert [c for c in sorted(seen) if c not in model.FINDING_CODES and not c.startswith(model.FINDING_PREFIXES)] == []


def test_a_token_after_an_at_sign_does_not_reach_the_inventory_or_the_findings(tmp_path):
    key = repo_factory.SECRETS["aws-access-key"]
    root = build(tmp_path, {"CLAUDE.md": f"Look at @../{key} and at @~/{key}.md for the keys.\n"})
    inv = do_scan(root, tmp_path, surfaces=["claude-code"])
    assert {f.code for f in inv.findings} >= {"import-outside-root", "import-home", "secret:aws-access-key"}  # the import problems are reported ...
    blob = json.dumps(scan_mod.inventory_json(inv)) + scan_mod.card(inv)
    assert key not in blob and "[REDACTED:aws-access-key]" in blob  # ... without the key that followed the @


def test_scan_changes_nothing_on_disk(tmp_path):
    root = repo_factory.make("sprawl", tmp_path / "repo")

    def snapshot():
        return {p.relative_to(tmp_path).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(tmp_path.rglob("*")) if p.is_file()}

    before = snapshot()
    do_scan(root, tmp_path, user_level="analyze")
    assert snapshot() == before
