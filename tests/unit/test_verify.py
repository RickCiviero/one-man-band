"""verify: after an apply, every selected surface loads the canonical content once, nothing consolidated is still active, the budgets hold."""

import os
import sys

import pytest
from fs_support import put
from onemanband.verify import verify
from route_support import applied


def run(root, lk):
    return verify(root, lk, env=os.environ, platform=sys.platform)


def levels(rows, text):
    return {lv for name, lv, detail in rows if text in name or text in detail}


def test_verify_sprawl_after_apply_all_ok(home, tmp_path, monkeypatch):
    root, lk = applied(tmp_path, monkeypatch)
    rows = run(root, lk)
    assert not [r for r in rows if r[1] == "fail"], rows
    for sid in lk.surfaces:  # (a CLAUDE.md in a parent folder of this machine only makes Claude Code warn)
        assert levels(rows, f"{sid}: loaded once") <= ({"ok", "warn"} if sid == "claude-code" else {"ok"})
    assert all(len(r) == 3 and r[1] in ("ok", "warn", "fail") for r in rows)
    assert "warn" in levels(rows, "claude-code")  # glue `none` relies on Claude Code >= 2.1.277


def test_verify_warns_claude_local_md(home, tmp_path, monkeypatch):
    root, lk = applied(tmp_path, monkeypatch)
    put(root, "CLAUDE.local.md", "- mine\n")
    rows = run(root, lk)
    assert "warn" in levels(rows, "CLAUDE.local.md")
    assert "claude-md-and-agents-md" in " ".join(d for _, lv, d in rows if lv == "warn")
    assert not [r for r in rows if r[1] == "fail" and "claude-code" in r[0]]


def test_verify_fails_on_double_load(home, tmp_path, monkeypatch):
    root, lk = applied(tmp_path, monkeypatch)
    put(root, ".cursorrules", (root / "AGENTS.md").read_bytes())
    rows = run(root, lk)
    assert "fail" in levels(rows, "cursor: loaded once")


def test_verify_flags_a_consolidated_file_still_active(home, tmp_path, monkeypatch):
    root, lk = applied(tmp_path, monkeypatch)
    put(root, ".cursorrules", "- something else\n")
    assert "fail" in levels(run(root, lk), "cursor: no consolidated file is still active")


def test_verify_flags_root_gemini_md_when_only_antigravity(home, tmp_path, monkeypatch):
    files = {"AGENTS.md": "- Always run `pnpm test`.\n", "GEMINI.md": "- Always keep the old gemini rule.\n"}
    root, lk = applied(tmp_path, monkeypatch, surfaces="antigravity", files=files)
    assert "fail" in levels(run(root, lk), "antigravity: no consolidated file is still active")


def test_verify_codex_chain_keeps_a_nested_agents_md(home, tmp_path, monkeypatch):
    root, lk = applied(tmp_path, monkeypatch, surfaces="codex", scan_args=("--keep-scoped",))
    put(root, "pkg/AGENTS.md", "- Always use `vitest` in pkg.\n")  # kept under --keep-scoped: part of the Codex chain, not a leftover
    lk.sources.append({"path": "pkg/AGENTS.md", "sha256": "0" * 64, "disposition": "kept"})
    assert lk.options["keep_scoped"] is True
    assert not [r for r in run(root, lk) if r[1] == "fail"]


@pytest.mark.parametrize("what", ["missing", "empty"])
def test_verify_fails_when_the_canonical_file_is_gone(home, tmp_path, monkeypatch, what):
    root, lk = applied(tmp_path, monkeypatch)
    if what == "missing":
        (root / "AGENTS.md").unlink()
    else:
        (root / "AGENTS.md").write_bytes(b"")
    assert [r for r in run(root, lk) if r[1] == "fail"]
