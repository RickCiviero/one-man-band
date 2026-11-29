"""Glue writers (spec 6.2, 6.3): what each one writes, moves and keeps. The writers only plan: they touch no file."""

import json

import pytest
from fs_support import build, link_file
from onemanband.render import render_canonical
from onemanband.writers import WRITERS, FileChange, plan_changes
from writer_support import by_path, do_scan, fixed_draft, opts, sprawl


def plan(inv, o, draft=None):
    draft = draft or fixed_draft(inv)
    return plan_changes(draft, inv, o, render_canonical(draft, [], inv))


def test_the_writers_are_the_seven_of_the_plan():
    assert set(WRITERS) == {"claude-code", "codex", "copilot", "cursor", "gemini", "antigravity", "guidance"}


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_mirror_is_byte_identical(tmp_path, eol):
    root = build(tmp_path, {"AGENTS.md": f"# T{eol}{eol}- Run `pnpm test`.{eol}{eol}| a | b |{eol}|---|---|{eol}| 1 | 2 |{eol}"})
    inv = do_scan(root, tmp_path)
    draft = fixed_draft(inv)
    text = render_canonical(draft, [], inv)
    got = by_path(plan_changes(draft, inv, opts("copilot-instructions-only"), text))
    assert got["AGENTS.md"].action == got[".github/copilot-instructions.md"].action == "write"
    assert got[".github/copilot-instructions.md"].new.encode() == got["AGENTS.md"].new.encode() == text.encode()
    if eol == "\r\n":  # every line break of the file, the verbatim table included, is the target's
        assert text.count("\r\n") == text.count("\n") > 5


def test_a_copilot_run_without_the_mirror_moves_the_old_file(tmp_path):
    root, inv = sprawl(tmp_path)
    got = by_path(plan(inv, opts("copilot-vscode")))
    assert got[".github/copilot-instructions.md"].action == "move-to-backup"
    assert got[".github/instructions/web.instructions.md"].action == "move-to-backup"
    private = got[".github/instructions/copilot.instructions.md"]
    assert private.action == "write" and private.new == '---\napplyTo: "**"\n---\n- Prefer inline chat.\n'


def test_existing_symlink_shim_moved_as_link(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "- Run `pnpm test`.\n", "real.md": "- other\n"})
    link_file(root / "CLAUDE.md", root / "real.md")
    inv = do_scan(root, tmp_path)
    got = by_path(plan(inv, opts("claude-code")))
    assert got["CLAUDE.md"].action == "move-to-backup" and got["CLAUDE.md"].old is None and "link" in got["CLAUDE.md"].reason
    both = [c for c in plan(inv, opts("claude-code", claude="import")) if c.path.name == "CLAUDE.md"]
    assert [c.action for c in both] == ["move-to-backup", "write"] and both[1].old is None and both[1].new == "@AGENTS.md\n"


def test_import_shim_exact_bytes(tmp_path):
    root, inv = sprawl(tmp_path)
    got = by_path(plan(inv, opts("claude-code", "gemini-cli", claude="import")))
    assert got["CLAUDE.md"].new.encode() == b"@AGENTS.md\n" and got["CLAUDE.md"].action == "write"
    assert got["GEMINI.md"].new.encode() == b"@AGENTS.md\n"
    none = by_path(plan(inv, opts("claude-code")))
    assert none["CLAUDE.md"].action == "move-to-backup" and none["CLAUDE.md"].new is None
    assert none[".claude/rules/old.md"].action == "move-to-backup"
    assert none[".claude/rules/claude-code.md"].new == "- Always run `/compact` when a session grows long.\n"
    assert none["AGENTS.md"].action == "write"


def test_an_existing_shim_that_is_already_right_is_kept(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "- x\n", "CLAUDE.md": "@AGENTS.md\r\n"})
    inv = do_scan(root, tmp_path)
    assert by_path(plan(inv, opts("claude-code", claude="import")))["CLAUDE.md"].action == "keep"  # same text, whatever the line ending


SETTINGS = '{\n    "theme": "dark",\n    "context": {"other": [1, 2], "fileName": "GEMINI.md"},\n    "z": null\n}\n'


def test_gemini_settings_preserves_other_keys(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "- x\n", "GEMINI.md": "- g\n", ".gemini/settings.json": SETTINGS})
    inv = do_scan(root, tmp_path)
    got = by_path(plan(inv, opts("gemini-cli", gemini="settings")))
    c = got[".gemini/settings.json"]
    assert c.action == "write" and c.old == SETTINGS
    new = json.loads(c.new)
    assert list(new) == ["theme", "context", "z"] and list(new["context"]) == ["other", "fileName"]
    assert new["context"]["fileName"] == ["AGENTS.md"] and new["context"]["other"] == [1, 2] and new["z"] is None
    assert c.new.startswith('{\n    "theme"') and c.new.endswith("}\n")  # the indentation of the original, four spaces
    assert got["GEMINI.md"].action == "move-to-backup"


def test_gemini_jsonc_untouched(tmp_path):
    jsonc = '{\n  // my notes\n  "theme": "dark"\n}\n'
    root = build(tmp_path, {"AGENTS.md": "- x\n", ".gemini/settings.json": jsonc})
    inv = do_scan(root, tmp_path)
    c = by_path(plan(inv, opts("gemini-cli", gemini="settings")))[".gemini/settings.json"]
    assert c.action == "keep" and c.new is None and "JSONC" in c.reason


def test_keep_scoped_leaves_native_files(tmp_path):
    root, inv = sprawl(tmp_path, keep_scoped=True)
    everything = ("claude-code", "codex", "copilot-vscode", "cursor", "gemini-cli", "antigravity")
    got = by_path(plan(inv, opts(*everything, keep_scoped=True)))
    for rel in (".cursor/rules/glob.mdc", ".github/instructions/web.instructions.md", ".claude/rules/scoped.md", "apps/web/AGENTS.md"):
        assert got[rel].action == "keep", rel
    for rel in (".cursor/rules/always.mdc", ".claude/rules/old.md", ".agents/rules/on.md", ".cursorrules"):
        assert got[rel].action == "move-to-backup", rel
    moved = by_path(plan(inv, opts(*everything)))
    for rel in (".cursor/rules/glob.mdc", ".github/instructions/web.instructions.md", ".claude/rules/scoped.md", "apps/web/AGENTS.md"):
        assert moved[rel].action == "move-to-backup", rel


def test_on_demand_mdc_kept(tmp_path):
    root, inv = sprawl(tmp_path)
    got = by_path(plan(inv, opts("cursor")))
    assert got[".cursor/rules/demand.mdc"].action == "keep" and got[".cursor/rules/manual.mdc"].action == "keep"
    assert got[".cursor/rules/always.mdc"].action == "move-to-backup" and got[".cursor/rules/glob.mdc"].action == "move-to-backup"
    assert got[".cursorrules"].action == "move-to-backup"
    assert got[".cursor/rules/cursor.mdc"].new == '---\nalwaysApply: true\n---\n- Prefer the `@file` mention.\n'


def test_codex_override_moved_with_a_warning_and_antigravity_rules(tmp_path):
    root, inv = sprawl(tmp_path)
    got = by_path(plan(inv, opts("codex", "antigravity")))
    assert got["AGENTS.override.md"].action == "move-to-backup" and "replace" in got["AGENTS.override.md"].reason
    assert got[".agents/rules/on.md"].action == "move-to-backup" and got[".agents/rules/model.md"].action == "keep"
    assert got[".agents/rules/antigravity.md"].new == "---\ntrigger: always_on\n---\n- Prefer short plans.\n"


def test_guidance_keeps_tier2_files_with_a_reason(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "- x\n", ".rules": "- zed\n", ".windsurfrules": "- ws\n", ".clinerules": "- c\n"})
    inv = do_scan(root, tmp_path)
    got = by_path(plan(inv, opts("zed", "windsurf", "cline")))
    for rel in (".rules", ".windsurfrules", ".clinerules"):
        assert got[rel].action == "keep" and got[rel].reason and isinstance(got[rel], FileChange)


def test_writers_touch_no_file(tmp_path):
    root, inv = sprawl(tmp_path)
    before = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts}
    plan(inv, opts("claude-code", "codex", "copilot-instructions-only", "cursor", "gemini-cli", "antigravity", "zed"))
    after = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts}
    assert before == after


def test_lf_mirror_next_to_crlf_canonical_is_not_kept(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "# T\r\n\r\n- Run `pnpm test`.\r\n"})
    inv0 = do_scan(root, tmp_path)
    text = render_canonical(fixed_draft(inv0), [], inv0)
    assert "\r\n" in text
    root = build(tmp_path / "b", {"AGENTS.md": "# T\r\n", ".github/copilot-instructions.md": text.replace("\r\n", "\n")})
    inv = do_scan(root, tmp_path)
    got = by_path(plan_changes(fixed_draft(inv), inv, opts("copilot-instructions-only"), text))
    assert got[".github/copilot-instructions.md"].action == "write"
