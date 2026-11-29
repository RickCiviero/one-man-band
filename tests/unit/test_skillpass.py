"""Skill selection, snapshot, undo and the skill_run policy (spec 5.6). The pass runs no skill: it only records files before and after."""

import json
import os
import stat
import sys

import pytest
from onemanband import cli, paths, skillpass
from onemanband.settings import load_settings
from onemanband.skills import SkillCandidate

POSIX = os.name == "posix"


def cand(n: int) -> SkillCandidate:
    return SkillCandidate(n, f"skill{n}", "user", f"/x/skill{n}/SKILL.md", ("AGENTS.md",), "verb:write", False)


@pytest.fixture
def proj(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    (p / "AGENTS.md").write_text("one\r\ntwo\r\n", encoding="utf-8", newline="")
    (p / "CLAUDE.md").write_text("claude\n", encoding="utf-8", newline="")
    return p


@pytest.fixture
def files(proj):
    return [proj / "AGENTS.md", proj / "CLAUDE.md", proj / "GEMINI.md"]  # GEMINI.md is absent


def sel(runs, files, selection="all", interactive=False):
    return skillpass.select(runs, candidates=[cand(1), cand(2)], selection=selection, instruction_files=files, interactive=interactive)


def write_record(runs, run_id, **over):
    d = runs / f"skills-{run_id}"
    d.mkdir(parents=True)
    rec = {"run_id": run_id, "created": "2026-01-01T00:00:00.000000+00:00", "selected": [1], "snapshot": {}, "sizes": {}, "after": None} | over
    (d / "skills-pass.json").write_text(json.dumps(rec), encoding="utf-8")
    return d


def test_select_rejects_unknown_number(tmp_path, files):
    for bad in ("3", "0", "1,9", "x", ""):
        with pytest.raises(ValueError):
            sel(tmp_path / "runs", files, bad)
    assert not (tmp_path / "runs").exists()


def test_noninteractive_without_selection_exit_5(tmp_path, home, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["skills", "--select"]) == 5
    assert "none" in capsys.readouterr().out
    with pytest.raises(skillpass.NoSelection):
        sel(tmp_path / "runs", [], None)


def test_skills_run_has_own_directory(tmp_path, files):
    runs = tmp_path / "runs"
    (runs / "20260101T000000Z-aaaaaa").mkdir(parents=True)  # a scan run
    rec = sel(runs, files)
    d = runs / f"skills-{rec.run_id}"
    assert d.is_dir() and (d / "skills-pass.json").is_file()
    assert sorted(p.name for p in runs.iterdir()) == ["20260101T000000Z-aaaaaa", d.name]
    if POSIX:
        assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_cli_select_prints_bare_id(home, tmp_path, monkeypatch, capsys):
    proj = tmp_path / "p"
    proj.mkdir()
    sk = proj / ".claude" / "skills" / "writer"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: writer\ndescription: d\n---\n\nUpdate the AGENTS.md file.\n", encoding="utf-8")
    monkeypatch.chdir(proj)
    assert cli.main(["skills", "--select", "1"]) == 0
    out = capsys.readouterr().out.strip()
    runs = paths.state_dir(os.environ, sys.platform) / "runs"
    assert (runs / f"skills-{out}" / "skills-pass.json").is_file()
    assert cli.main(["skills", "--after", "--run", out]) == 0
    assert cli.main(["skills", "--undo", "--run", out]) == 0
    assert cli.main(["skills", "--select", "7"]) == 2


def test_newest_run_by_created_and_tie_refused(tmp_path, capsys):
    runs = tmp_path / "runs"
    old = write_record(runs, "old", created="2026-01-01T00:00:00.000000+00:00")
    new = write_record(runs, "new", created="2026-02-01T00:00:00.000000+00:00")
    os.utime(old / "skills-pass.json", (9e9, 9e9))  # a newer mtime must not matter
    got, bad = skillpass.find_run(runs)
    assert got == new and bad == []
    write_record(runs, "tie", created="2026-02-01T00:00:00.000000+00:00")
    before = sorted(p.name for p in runs.rglob("*"))
    with pytest.raises(skillpass.RunLookup) as e:
        skillpass.find_run(runs)
    assert "new" in str(e.value) and "tie" in str(e.value) and "old" not in str(e.value)
    assert sorted(p.name for p in runs.rglob("*")) == before


def test_invalid_skills_pass_record_excluded(tmp_path):
    runs = tmp_path / "runs"
    good = write_record(runs, "good")
    write_record(runs, "schema", snapshot="not a dict")
    big = write_record(runs, "big")
    (big / "skills-pass.json").write_text(" " * (1024 * 1024 + 1), encoding="utf-8")
    (runs / "skills-gone").mkdir()
    got, bad = skillpass.find_run(runs)
    assert got == good
    assert {f.code for f in bad} == {"skills-run-invalid"} and len(bad) == 3
    before = sorted(p.name for p in runs.rglob("*"))
    with pytest.raises(skillpass.RunLookup):
        skillpass.find_run(runs, "big")
    assert sorted(p.name for p in runs.rglob("*")) == before


def test_none_takes_no_snapshot(tmp_path, home, monkeypatch, capsys):
    runs = tmp_path / "runs"
    assert skillpass.select(runs, candidates=[cand(1)], selection="none", instruction_files=[tmp_path / "AGENTS.md"], interactive=False) is None
    assert not runs.exists()
    monkeypatch.chdir(tmp_path)
    assert cli.main(["skills", "--select", "none"]) == 0
    assert "no skills selected" in capsys.readouterr().out
    assert not (paths.state_dir(os.environ, sys.platform) / "runs").exists()


def test_snapshot_copies_every_instruction_file(tmp_path, files, proj):
    rec = sel(tmp_path / "runs", files)
    d = tmp_path / "runs" / f"skills-{rec.run_id}"
    assert set(rec.snapshot) == {str(f) for f in files}
    assert rec.snapshot[str(proj / "GEMINI.md")] == "absent"
    assert rec.sizes[str(proj / "AGENTS.md")] == 10
    copies = [p for p in (d / "snapshot").iterdir()]
    assert len(copies) == 2 and {p.read_bytes() for p in copies} == {b"one\r\ntwo\r\n", b"claude\n"}
    if POSIX:
        assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in copies)


def test_after_and_undo_without_a_run_exit_2(home, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for flag in ("--after", "--undo"):
        assert cli.main(["skills", flag]) == 2
        assert "no skills run" in capsys.readouterr().out
    assert not (paths.state_dir(os.environ, sys.platform) / "runs").exists()


def run_pass(tmp_path, files):
    rec = sel(tmp_path / "runs", files)
    return tmp_path / "runs" / f"skills-{rec.run_id}", rec


def test_undo_restores_snapshot(tmp_path, files, proj):
    d, _ = run_pass(tmp_path, files)
    (proj / "AGENTS.md").write_text("changed\n", encoding="utf-8", newline="")
    skillpass.after(d, files)
    restored = skillpass.undo(d, files)
    assert (proj / "AGENTS.md").read_bytes() == b"one\r\ntwo\r\n" or (proj / "AGENTS.md").read_text(encoding="utf-8") == "one\ntwo\n"
    assert proj / "AGENTS.md" in restored and proj / "CLAUDE.md" not in restored


def test_undo_refuses_if_changed_after(tmp_path, files, proj):
    d, _ = run_pass(tmp_path, files)
    (proj / "CLAUDE.md").write_text("by skill\n", encoding="utf-8", newline="")
    skillpass.after(d, files)
    (proj / "CLAUDE.md").write_text("by owner\n", encoding="utf-8", newline="")
    with pytest.raises(skillpass.UndoRefused) as e:
        skillpass.undo(d, files)
    assert "CLAUDE.md" in str(e.value)
    assert (proj / "CLAUDE.md").read_text(encoding="utf-8") == "by owner\n"


def test_undo_moves_created_files_to_backup(tmp_path, files, proj):
    d, _ = run_pass(tmp_path, files)
    (proj / "GEMINI.md").write_text("made\n", encoding="utf-8", newline="")
    skillpass.after(d, files)
    skillpass.undo(d, files)
    assert not (proj / "GEMINI.md").exists()
    assert [p.read_text(encoding="utf-8") for p in (d / "backup").iterdir()] == ["made\n"]


def test_policy_skill_run_upper_bound(tmp_path):
    pol = tmp_path / "p.toml"
    cfg = tmp_path / "c.toml"
    none = tmp_path / "none.toml"
    assert load_settings({}, "linux", policy=none, config=none).skill_run == "run"
    pol.write_text('skill_run = "list"\n')
    cfg.write_text('skill_run = "run"\n')
    assert load_settings({}, "linux", policy=pol, config=cfg).skill_run == "list"
    pol.write_text('skill_run = "off"\n')
    assert load_settings({}, "linux", policy=pol, config=cfg).skill_run == "off"
    cfg.write_text('skill_run = "bogus"\n')
    with pytest.raises(ValueError):
        load_settings({}, "linux", policy=none, config=cfg)


@pytest.mark.skipif(not POSIX, reason="file modes")
def test_pass_record_mode_0600(tmp_path, files):
    d, _ = run_pass(tmp_path, files)
    skillpass.after(d, files)
    assert stat.S_IMODE((d / "skills-pass.json").stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "snap",
    [b"\xef\xbb\xbfone\r\ntwo\r\n", b"one\ntwo\n", b"one\r\ntwo\nthree\r\n", b"\xef\xbb\xbf", b"\xef\xbb\xbfone\n"],
    ids=["bom-crlf", "lf", "mixed", "bom-only", "bom-lf"],
)
def test_undo_is_byte_exact(tmp_path, proj, snap):
    f = proj / "AGENTS.md"
    f.write_bytes(snap)
    d, _ = run_pass(tmp_path, [f])
    f.write_bytes(b"changed\r\nby skill\n")
    skillpass.after(d, [f])
    assert skillpass.undo(d, [f]) == [f]
    assert f.read_bytes() == snap


def _refused(tmp_path, files, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runs = tmp_path / "runs"
    with pytest.raises(ValueError, match="cannot snapshot"):
        sel(runs, files)
    assert not runs.exists() or list(runs.iterdir()) == []


def test_snapshot_refuses_oversized(tmp_path, proj, capsys, monkeypatch):
    (proj / "AGENTS.md").write_bytes(b"a" * (skillpass.MAX_FILE + 1))
    _refused(tmp_path, [proj / "AGENTS.md"], capsys, monkeypatch)


def test_snapshot_refuses_non_utf8(tmp_path, proj, capsys, monkeypatch):
    (proj / "AGENTS.md").write_bytes(b"\xff\xfe bad")
    _refused(tmp_path, [proj / "AGENTS.md"], capsys, monkeypatch)


def test_snapshot_refuses_symlink(tmp_path, proj, capsys, monkeypatch):
    (tmp_path / "real.md").write_text("x", encoding="utf-8")
    try:
        os.symlink(tmp_path / "real.md", proj / "LINK.md")
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")
    _refused(tmp_path, [proj / "LINK.md"], capsys, monkeypatch)


def test_cli_refusals_exit_2_no_run_dir(home, tmp_path, monkeypatch, capsys):
    proj = tmp_path / "p"
    sk = proj / ".claude" / "skills" / "writer"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: writer\ndescription: d\n---\n\nUpdate the AGENTS.md file.\n", encoding="utf-8")
    (proj / "AGENTS.md").write_bytes(b"\xff\xfe bad")
    monkeypatch.chdir(proj)
    runs = paths.state_dir(os.environ, sys.platform) / "runs"
    assert cli.main(["skills", "--select", "1"]) == 2
    assert not runs.exists() or list(runs.iterdir()) == []


def test_off_blocks_select_only(home, tmp_path, monkeypatch, capsys):
    proj = tmp_path / "p"
    sk = proj / ".claude" / "skills" / "writer"
    sk.mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: writer\ndescription: d\n---\n\nUpdate the AGENTS.md file.\n", encoding="utf-8")
    (proj / "AGENTS.md").write_text("a\n", encoding="utf-8")
    monkeypatch.chdir(proj)
    assert cli.main(["skills", "--select", "1"]) == 0
    rid = capsys.readouterr().out.strip()
    off = tmp_path / "off.toml"
    off.write_text('skill_run = "off"\n')
    monkeypatch.setattr(cli, "load_settings", lambda *a, **k: load_settings({}, "linux", policy=off, config=tmp_path / "none.toml"))
    assert cli.main(["skills", "--select", "1"]) == 2
    assert cli.main(["skills", "--after", "--run", rid]) == 0
    (proj / "AGENTS.md").write_text("b\n", encoding="utf-8")
    assert cli.main(["skills", "--undo", "--run", rid]) == 1  # changed since --after
