"""Dry run, apply and undo: the preview writes nothing, apply is all-or-nothing and hash-pinned, undo gives every byte back."""

import hashlib
import json
import os
import stat
import sys

import pytest
from fs_support import link_file
from onemanband import cli, lock, route, scan
from onemanband.route import RouteError, UndoRefused, apply, dry_run, undo
from onemanband.writers import GlueOptions
from route_support import snapshot, state_runs, validated_run

LOCK = ".one-man-band.lock.json"


def opts(*surfaces, claude="none", gemini="import", keep_scoped=False):
    return GlueOptions(list(surfaces or ["claude-code", "codex", "cursor"]), claude, gemini, keep_scoped)


@pytest.fixture
def world(home, tmp_path, monkeypatch):
    return validated_run(tmp_path, monkeypatch)


def dry(run, *surfaces, **kw):
    return dry_run(run, options=opts(*surfaces, **kw), env=os.environ, platform=sys.platform)


def _apply(rec, code=None, interactive=False):
    return apply(rec.run_id, rec.code if code is None and not interactive else code, interactive=interactive, env=os.environ, platform=sys.platform)


def test_dry_run_writes_nothing(world, capsys):
    root, run = world
    before = snapshot(root)
    rec = dry(run)
    assert snapshot(root) == before and not list(root.rglob(".omb-*"))  # the project is as it was
    out = capsys.readouterr().out
    assert f"Run id: {rec.run_id}" in out and f"Approval code: {rec.code}" in out and "Break-even:" in out
    assert len(rec.code) == 4 and rec.code.isalpha() and rec.code.isupper()
    assert "Surface" in out and "claude-code" in out and "Always run `pnpm test`" in out  # the diff and the token table
    kinds = {(os.path.basename(c["path"]), c["action"]) for c in rec.changes}
    assert {("AGENTS.md", "write"), ("CLAUDE.md", "move-to-backup"), (".cursorrules", "move-to-backup"), (LOCK, "write")} <= kinds
    assert (state_runs() / rec.run_id / "record.json").is_file() and (state_runs() / rec.run_id / "report.md").is_file()


def test_virtual_tree_metrics_match_post_apply_scan(world, capsys):
    root, run = world
    inv = json.loads((run / "inventory.json").read_text(encoding="utf-8"))
    rec = dry(run)
    rows = {line.split()[0]: line.split() for line in capsys.readouterr().out.splitlines() if line.split()[:1] and line.split()[0] in inv["metrics"]}
    _apply(rec)
    after = scan.scan(root, surfaces=inv["surfaces_selected"], mode="lossless", keep_scoped=False, user_level="off", excludes=[],
                      claude_mode="claude-md-or-agents-md", env=os.environ, platform=sys.platform)
    assert set(after.metrics) == set(rows) == {"claude-code", "codex", "cursor"}
    for sid, m in after.metrics.items():  # the table's "Before" and "After" columns
        assert rows[sid][1] == f"{inv['metrics'][sid]['always']:,}" and rows[sid][2] == f"{m.always:,}"
    assert after.metrics["codex"].always > 0  # (Claude Code may load nothing: a CLAUDE.md in a parent folder of this machine blocks AGENTS.md)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_record_file_mode_0600(world):
    _, run = world
    rec = dry(run)
    assert stat.S_IMODE((state_runs() / rec.run_id / "record.json").stat().st_mode) == 0o600


def test_apply_requires_code_on_tty(world, monkeypatch):
    root, run = world
    rec = dry(run)
    before = snapshot(root)
    monkeypatch.setattr("builtins.input", lambda prompt="": "NOPE")
    with pytest.raises(RouteError, match="approval code"):
        _apply(rec, interactive=True)
    assert snapshot(root) == before
    with pytest.raises(RouteError, match="approval code"):  # a wrong code stops a run without a terminal as well
        apply(rec.run_id, "ZZZZ" if rec.code != "ZZZZ" else "AAAA", interactive=False, env=os.environ, platform=sys.platform)
    monkeypatch.setattr("builtins.input", lambda prompt="": rec.code.lower())
    assert _apply(rec, interactive=True)
    with pytest.raises(RouteError, match="already applied"):
        _apply(rec)


def test_apply_writes_the_previewed_text_moves_the_rest_and_writes_the_lock(world):
    root, run = world
    rec = dry(run)
    old_agents = (root / "AGENTS.md").read_bytes()
    _apply(rec)
    assert (root / "AGENTS.md").read_text(encoding="utf-8") == next(c["new_text"] for c in rec.changes if c["path"].endswith("AGENTS.md"))
    assert not (root / "CLAUDE.md").exists() and not (root / ".cursorrules").exists()
    moved = list((state_runs() / rec.run_id / "backup" / "moved").rglob("CLAUDE.md"))
    assert len(moved) == 1 and moved[0].read_bytes() == b"- Always use `vitest` for tests.\n"
    lk = lock.load(root / LOCK)  # strict schema, and the hashes are the ones of the files on disk
    assert lk.canonical["sha256"] == hashlib.sha256((root / "AGENTS.md").read_bytes()).hexdigest() != hashlib.sha256(old_agents).hexdigest()
    assert {s["path"]: s["disposition"] for s in lk.sources} == {"AGENTS.md": "consolidated", "CLAUDE.md": "consolidated", ".cursorrules": "consolidated"}
    assert lk.surfaces == ["claude-code", "codex", "cursor"] and lk.options["claude_glue"] == "none"


def test_apply_aborts_if_target_changed(world):
    root, run = world
    rec = dry(run)
    (root / "AGENTS.md").write_bytes(b"- edited after the preview\n")
    before = snapshot(root)
    with pytest.raises(RouteError, match="changed since"):
        _apply(rec)
    assert snapshot(root) == before  # nothing was moved or written


def test_apply_aborts_if_moved_file_changed(world):
    root, run = world
    rec = dry(run)
    (root / "CLAUDE.md").write_bytes(b"- my own new line\n")
    before = snapshot(root)
    with pytest.raises(RouteError, match="changed since"):
        _apply(rec)
    assert snapshot(root) == before


def test_apply_aborts_if_the_validated_inputs_changed(world):
    root, run = world
    rec = dry(run)
    (run / "draft.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RouteError, match="draft.json"):
        _apply(rec)
    assert not (root / LOCK).exists()


def test_apply_rolls_back_on_midway_failure(world, monkeypatch):
    root, run = world
    rec = dry(run)
    before = snapshot(root)
    real = route.atomic_write_bytes

    def flaky(path, data, **kw):
        if path.name == LOCK:  # the last step: the files before it were already written and moved
            raise OSError("disk full")
        return real(path, data, **kw)

    monkeypatch.setattr(route, "atomic_write_bytes", flaky)
    with pytest.raises(OSError, match="disk full"):
        _apply(rec)
    assert snapshot(root) == before  # the moves came back, AGENTS.md has its bytes again
    assert not (root / LOCK).exists()


def test_undo_restores_moves_and_writes(home, tmp_path, monkeypatch):
    files = {"AGENTS.md": b"\xef\xbb\xbf- Always run `pnpm test` before pushing.\r\n", "CLAUDE.md": b"- Always use `vitest` for tests.\r\n"}
    root, run = validated_run(tmp_path, monkeypatch, files=files, surfaces="claude-code,codex")
    before = snapshot(root)
    rec = dry(run, "claude-code", "codex")
    written = _apply(rec)
    assert (root / LOCK).is_file() and not (root / "CLAUDE.md").exists() and snapshot(root) != before
    restored = undo(None, os.environ, sys.platform)
    assert restored == written and snapshot(root) == before  # byte for byte, BOM and CRLF included; the lock is gone
    assert list((state_runs() / rec.run_id / "undone").rglob(LOCK))  # moved aside, never deleted
    with pytest.raises(RouteError, match="already undone|nothing to undo"):
        undo(rec.run_id, os.environ, sys.platform)


def test_undo_refuses_if_edited_after(world, capsys):
    root, run = world
    rec = dry(run)
    _apply(rec)
    (root / "AGENTS.md").write_bytes((root / "AGENTS.md").read_bytes() + b"- my own tweak\n")
    with pytest.raises(UndoRefused, match="edited since"):
        undo(rec.run_id, os.environ, sys.platform)
    assert b"my own tweak" in (root / "AGENTS.md").read_bytes() and not (root / "CLAUDE.md").exists()
    capsys.readouterr()
    assert cli.main(["undo", rec.run_id]) == 1  # the same exit code as `skills --undo`
    assert "edited since" in capsys.readouterr().out


def test_undo_refuses_if_something_took_the_place_of_a_moved_file(world):
    root, run = world
    rec = dry(run)
    _apply(rec)
    (root / "CLAUDE.md").write_bytes(b"- a new file\n")
    with pytest.raises(UndoRefused, match="CLAUDE.md"):
        undo(rec.run_id, os.environ, sys.platform)


def test_a_mirror_is_written_byte_identical(home, tmp_path, monkeypatch):
    files = {"AGENTS.md": b"- Always run `pnpm test` before pushing.\r\n", ".github/copilot-instructions.md": b"\xef\xbb\xbf- Always say hi.\r\n"}
    root, run = validated_run(tmp_path, monkeypatch, files=files, surfaces="copilot-instructions-only")
    rec = dry(run, "copilot-instructions-only")
    _apply(rec)
    assert (root / ".github" / "copilot-instructions.md").read_bytes() == (root / "AGENTS.md").read_bytes()
    assert b"\r\n" in (root / "AGENTS.md").read_bytes()
    assert lock.load(root / LOCK).mirrors == [{"path": ".github/copilot-instructions.md", "of": "AGENTS.md"}]


def test_cli_render_apply_report_undo(world, capsys):
    root, run = world
    assert cli.main(["render"]) == 2  # --dry-run is required
    assert cli.main(["render", "--dry-run"]) == 0
    out = capsys.readouterr().out
    run_id = next(line.split(": ")[1] for line in out.splitlines() if line.startswith("Run id: "))
    code = next(line.split(": ")[1] for line in out.splitlines() if line.startswith("Approval code: "))
    assert cli.main(["apply", run_id, "--code", "ZZZZ" if code != "ZZZZ" else "AAAA"]) == 2
    assert cli.main(["apply", run_id, "--code", code]) == 0
    capsys.readouterr()
    assert cli.main(["report", run_id]) == 0 and "AGENTS.md" in capsys.readouterr().out
    assert cli.main(["undo", run_id]) == 0 and (root / "CLAUDE.md").is_file()
    assert cli.main(["undo", "nonsense"]) == 2


def test_a_tampered_record_cannot_reach_outside_the_project(world, tmp_path):
    root, run = world
    rec = dry(run)
    f = state_runs() / rec.run_id / "record.json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    doc["changes"][0]["path"] = str(tmp_path / "evil.md")
    f.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(RouteError):
        _apply(rec)
    assert not (tmp_path / "evil.md").exists()


def test_a_link_is_moved_as_a_link_and_comes_back_as_one(home, tmp_path, monkeypatch):
    files = {"AGENTS.md": "- Always run `pnpm test` before pushing.\n", "real.md": "- other\n"}
    root, run = validated_run(tmp_path, monkeypatch, files=files, surfaces="claude-code,codex", setup=lambda r: link_file(r / "CLAUDE.md", r / "real.md"))
    rec = dry(run, "claude-code", "codex")
    assert any(c["link"] and c["path"].endswith("CLAUDE.md") for c in rec.changes)
    _apply(rec)
    assert not os.path.lexists(root / "CLAUDE.md") and (root / "real.md").read_bytes() == b"- other\n"  # the target was never touched
    undo(rec.run_id, os.environ, sys.platform)
    assert (root / "CLAUDE.md").is_symlink() and (root / "real.md").read_bytes() == b"- other\n" and not (root / LOCK).exists()


def _tamper(rec, edit):
    f = state_runs() / rec.run_id / "record.json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    edit(doc)
    f.write_text(json.dumps(doc), encoding="utf-8")


def test_undo_rejects_a_backup_path_outside_the_run(world, tmp_path):
    root, run = world
    rec = dry(run)
    _apply(rec)
    moved = next(i for i, c in enumerate(rec.changes) if c["action"] == "move-to-backup")
    after = snapshot(root)
    _tamper(rec, lambda d: d["changes"][moved].__setitem__("backup", "../../x"))
    with pytest.raises(RouteError, match="damaged"):
        undo(rec.run_id, os.environ, sys.platform)
    assert snapshot(root) == after


def test_undo_rejects_a_missing_backup_and_a_bad_written_hash(world):
    root, run = world
    rec = dry(run)
    _apply(rec)
    moved = next(i for i, c in enumerate(rec.changes) if c["action"] == "move-to-backup")
    after = snapshot(root)
    _tamper(rec, lambda d: d["changes"][moved].pop("backup"))
    with pytest.raises(RouteError, match="damaged"):
        undo(rec.run_id, os.environ, sys.platform)
    _tamper(rec, lambda d: (d["changes"][moved].__setitem__("backup", "backup/moved/0/x"), d["changes"][0].__setitem__("written_sha256", 5)))
    with pytest.raises(RouteError, match="damaged"):
        undo(rec.run_id, os.environ, sys.platform)
    assert snapshot(root) == after


def test_apply_rejects_a_tampered_lock_record_and_writes_nothing(world):
    root, run = world
    rec = dry(run)
    before = snapshot(root)
    _tamper(rec, lambda d: d.__setitem__("lock_text", "{}"))
    with pytest.raises(RouteError, match="damaged"):
        _apply(rec)
    assert snapshot(root) == before
    assert cli.main(["apply", rec.run_id, rec.code]) == 2


def test_render_prints_a_clean_error_for_a_non_validation_value_error(world, monkeypatch, capsys):
    root, run = world
    monkeypatch.setattr(route, "dry_run", lambda *a, **k: (_ for _ in ()).throw(ValueError("boom")))
    assert cli.main(["render", "--dry-run"]) == 2
    assert "boom" in capsys.readouterr().out


def test_the_diff_does_not_show_a_secret_of_the_file_it_rewrites(tmp_path):
    from onemanband.writers import FileChange
    from repo_factory import SECRETS

    f = tmp_path / "AGENTS.md"
    shown = route.render_diff([FileChange(f, tmp_path, f"- key {SECRETS['github-pat']}\n- keep\n", "- keep\n", "write", "")])
    assert SECRETS["github-pat"] not in shown and "[REDACTED:github-pat]" in shown and "-- keep" not in shown
