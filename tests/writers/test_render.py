"""The canonical renderer, the private files and gate P9 (spec 5.4, 6.2, 8.1)."""

from pathlib import Path

import pytest
from fs_support import build
from gates_support import item, world
from onemanband.model import Draft, Item, Plan, ScopedGroup, Verbatim
from onemanband.registry import load_registry
from onemanband.render import render_canonical, render_private
from onemanband.schema import ValidationError, check_budgets, validate_draft
from writer_support import SPRAWL, do_scan, fixed_draft
from writer_support import item as mk

GOLDEN = Path(__file__).parent / "golden"


def test_canonical_golden(tmp_path):
    root = build(tmp_path, {"AGENTS.md": SPRAWL["AGENTS.md"]})
    inv = do_scan(root, tmp_path)
    text = render_canonical(fixed_draft(inv), [], inv)
    assert text.encode("utf-8") == (GOLDEN / "canonical.md.fx").read_bytes()
    assert text.endswith("\n") and not text.endswith("\n\n") and "<!--" not in text and not text.startswith("# ")


def test_private_files_golden():
    d = fixed_draft()
    assert render_private(d, "claude-code") == "- Always run `/compact` when a session grows long.\n"
    for name in ("copilot", "cursor", "antigravity"):
        assert render_private(d, name).encode("utf-8") == (GOLDEN / f"private-{name}.fx").read_bytes()
    assert render_private(Draft({}, [], [], {}, [], {}), "cursor") is None
    with pytest.raises(ValueError):
        render_private(d, "codex")


def test_headings_follow_the_language_of_the_sources(tmp_path):
    text = "## Comandi\n- Usa sempre il formato di questo progetto per i file.\n- Non usare la rete per le prove di questo progetto.\n"
    root = build(tmp_path, {"AGENTS.md": text})
    inv = do_scan(root, tmp_path)
    d = Draft({"commands": [mk(1, "Esegui `pnpm test`.")]}, [], [], {}, [], {})
    assert render_canonical(d, [], inv) == "## Comandi\n- Esegui `pnpm test`.\n"


def test_markup_outside_backticks_is_escaped(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "- x\n"})
    inv = do_scan(root, tmp_path)
    d = Draft({"notes": [mk(1, "Use *bold* and `a_b*c` here.")]}, [], [], {}, [], {})
    assert render_canonical(d, [], inv) == "## Notes\n- Use \\*bold\\* and `a_b*c` here.\n"


def test_render_is_idempotent(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "- x\n"})
    first = render_canonical(fixed_draft(), [], do_scan(root, tmp_path))
    (root / "AGENTS.md").write_bytes(first.encode("utf-8"))
    inv = do_scan(root, tmp_path)
    # the fake model's equivalent rules: one rule and one item per bullet, placed by the heading above the bullet
    names = {"Overview": "overview", "Commands": "commands", "Security and safety": "security"}
    sections, scoped, notes = {}, [], []
    for n, b in enumerate((b for b in inv.files[0].blocks if b.type == "bullet"), 1):
        it = Item(f"I{n}", b.text[2:], (f"R{n}",), "info")
        if b.heading_path[0] in names:
            sections.setdefault(names[b.heading_path[0]], []).append(it)
        elif b.heading_path[0] == "Scoped rules":
            globs = tuple(g.strip("`") for g in b.heading_path[1].split(", "))
            if not scoped or scoped[-1].globs != globs:
                scoped.append(ScopedGroup(globs, []))
            scoped[-1].items.append(it)
        else:
            notes.append(it)
    second = render_canonical(Draft(sections, scoped, notes, {}, [], {}), [], inv)
    assert second.encode("utf-8") == first.encode("utf-8")


# ---- P9 -----------------------------------------------------------------------------------------------------------------------------------------


def test_p9_budgets_per_surface(tmp_path):
    reg, env = load_registry(), {"HOME": str(tmp_path)}
    big = check_budgets("x" * 24_001, ["antigravity"], reg, env)
    assert big[0][0] == "fail" and "24000" in big[0][1]
    assert check_budgets("x" * 24_001, ["cursor", "claude-code"], reg, env) == []  # no hard limit for these
    assert check_budgets("x" * 32_768, ["codex"], reg, env) == []
    assert check_budgets("x" * 32_769, ["codex"], reg, env)[0][0] == "fail"
    (tmp_path / ".codex").mkdir()  # the Codex limit is read from ~/.codex/config.toml
    (tmp_path / ".codex" / "config.toml").write_text("project_doc_max_bytes = 100\n", encoding="utf-8")
    assert check_budgets("x" * 101, ["codex"], reg, env)[0][0] == "fail"
    (tmp_path / ".codex" / "config.toml").write_text("project_doc_max_bytes = [\n", encoding="utf-8")  # broken: the default applies
    assert check_budgets("x" * 101, ["codex"], reg, env) == []
    assert [lv for lv, _ in check_budgets("a\n" * 201, ["claude-code"], reg, env)] == ["warn"]  # soft: Claude Code over 200 lines
    assert check_budgets("a\n" * 200, ["claude-code"], reg, env) == []


def test_p9_fails_validate_draft():
    rules, inv = world("R1")
    d = {"version": 1, "sections": [{"name": "commands", "items": [item(1, "R1")]}], "scoped": [], "tool_notes": [], "private": {}, "verbatim": []}
    kw = {"rules": rules, "plan": Plan([], [], [], [], []), "decisions": {}, "inv": inv, "surfaces": ["antigravity"], "registry": load_registry()}
    validate_draft(d, render=lambda dr: "x" * 24_000, **kw)
    with pytest.raises(ValidationError) as e:
        validate_draft(d, render=lambda dr: "x" * 24_001, **kw)
    assert e.value.gate == "P9"


def test_validate_draft_exits_7_when_a_budget_is_broken(tmp_path, monkeypatch, capsys, home):
    import json

    from onemanband import cli

    (home / ".codex" / "config.toml").write_text("project_doc_max_bytes = 10\n", encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "AGENTS.md").write_text("- Always use pnpm.\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    assert cli.main(["scan", "--surfaces", "codex", "--out", str(tmp_path / "run")]) == 0
    bid = json.loads((tmp_path / "run" / "inventory.json").read_text(encoding="utf-8"))["files"][0]["blocks"][0]["id"]
    rule = {"id": "R1", "blocks": [bid], "quote": "Always use pnpm.", "statement": "Always use pnpm.", "keys": {"package-manager": "pnpm"},
            "kind": "convention", "topic": "tooling", "modality": "must", "scope": None, "audience": "all", "safety": False}
    rules, plan, draft = tmp_path / "rules.json", tmp_path / "plan.json", tmp_path / "draft.json"
    rules.write_text(json.dumps({"rules": [rule], "skipped": []}), encoding="utf-8")
    plan.write_text(json.dumps({"version": 1, "merges": [], "conflicts": [], "drops": [], "private": [], "verbatim": []}), encoding="utf-8")
    draft.write_text(json.dumps({"version": 1, "sections": [{"name": "commands", "items": [
        {"id": "I1", "text": "Always use pnpm.", "rules": ["R1"], "modality": "must"}]}], "scoped": [], "tool_notes": [], "private": {}, "verbatim": []}),
        encoding="utf-8")
    assert cli.main(["validate", "plan", str(plan), "--rules", str(rules)]) == 0
    assert cli.main(["validate", "draft", str(draft), "--rules", str(rules)]) == 7
    assert "[P9]" in capsys.readouterr().out
    (home / ".codex" / "config.toml").write_text("project_doc_max_bytes = 1000\n", encoding="utf-8")
    assert cli.main(["validate", "draft", str(draft), "--rules", str(rules)]) == 0
    assert "P1-P9" in capsys.readouterr().out


@pytest.mark.parametrize("glob", ["src/**`", "src/**\n## injected", "src/**‮"])
def test_a_glob_cannot_break_out_of_its_heading(glob):
    rules, inv = world("R3")
    d = {"version": 1, "sections": [], "scoped": [{"globs": [glob], "items": [item(3, "R3")]}], "tool_notes": [], "private": {}, "verbatim": []}
    with pytest.raises(ValidationError) as e:
        validate_draft(d, rules=rules, plan=Plan([], [], [], [], []), decisions={}, inv=inv, surfaces=["claude-code"], registry=None)
    assert e.value.pointer == "/scoped/0/globs"


def test_verbatim_keeps_here_string_and_redacts_secrets(tmp_path):
    secret = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    src = f"## Commands\n\n```sh\ngrep a <<< b\n```\n\n```sh\nexport TOKEN={secret}\n```\n"
    inv = do_scan(build(tmp_path, {"AGENTS.md": src}), tmp_path)
    ids = [b.id for f in inv.files for b in f.blocks if b.type == "code"]
    assert len(ids) == 2
    d = Draft({}, [], [], {}, [Verbatim("V1", ids[0], "commands"), Verbatim("V2", ids[1], "commands")], {})
    out = render_canonical(d, [], inv)
    assert "grep a <<< b" in out and "‹‹‹" not in out
    assert secret not in out
