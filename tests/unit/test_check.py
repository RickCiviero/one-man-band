"""check: drift lint against the lock, with no model and no run directory. Exit 6 on any failure."""

import os
import shutil
import sys

from fs_support import put
from onemanband import cli, lock, paths
from onemanband.check import check
from route_support import applied

MIRRORS = "copilot-instructions-only,codex"
MIRROR = ".github/copilot-instructions.md"


def fails(problems, code=None):
    return [p for p in problems if p.severity == "fail" and (code is None or p.code == code)]


def test_check_ok_after_apply(home, tmp_path, monkeypatch):
    root, _ = applied(tmp_path, monkeypatch)
    assert not fails(check(root))


def test_check_missing_or_invalid_lock_fails(home, tmp_path, monkeypatch):
    root, _ = applied(tmp_path, monkeypatch)
    (root / lock.NAME).write_text('{"schema": 1, "bogus": 1}', encoding="utf-8")
    assert fails(check(root), "lock-invalid")
    (root / lock.NAME).unlink()
    assert fails(check(root), "lock-missing")


def test_check_new_instruction_file_fails(home, tmp_path, monkeypatch):
    root, _ = applied(tmp_path, monkeypatch)
    put(root, ".cursor/rules/new.mdc", "---\nalwaysApply: true\n---\n- brand new rule\n")
    got = fails(check(root), "new-instruction-file")
    assert [p.path for p in got] == [".cursor/rules/new.mdc"]


def test_check_new_on_demand_file_warns(home, tmp_path, monkeypatch):
    root, _ = applied(tmp_path, monkeypatch)
    put(root, ".cursor/rules/ask.mdc", "---\ndescription: when asked about releases\n---\n- release steps\n")
    got = check(root)
    assert not fails(got)
    assert [p.path for p in got if p.code == "new-on-demand-file" and p.severity == "warn"] == [".cursor/rules/ask.mdc"]


def test_check_glue_hash_change_fails(home, tmp_path, monkeypatch):
    root, _ = applied(tmp_path, monkeypatch, claude="import")
    put(root, "CLAUDE.md", "@AGENTS.md\n- sneaky\n")
    assert [p.path for p in fails(check(root), "glue-changed")] == ["CLAUDE.md"]


def test_check_mirror_drift_and_fix(home, tmp_path, monkeypatch):
    root, _ = applied(tmp_path, monkeypatch, surfaces=MIRRORS)
    assert not fails(check(root))
    put(root, MIRROR, "- drifted\n")
    assert [p.path for p in fails(check(root), "mirror-drift")] == [MIRROR]
    fixed = check(root, fix_mirrors=True)
    assert fails(fixed, "mirror-drift")  # still a failure, so that pre-commit re-stages the file
    assert (root / MIRROR).read_bytes() == (root / "AGENTS.md").read_bytes()
    assert not fails(check(root))


def test_check_ok_after_editing_canonical_and_fixing_mirror(home, tmp_path, monkeypatch):
    root, _ = applied(tmp_path, monkeypatch, surfaces=MIRRORS)
    canon = root / "AGENTS.md"
    canon.write_bytes(b"\xef\xbb\xbf" + canon.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n") + b"- an edit\r\n")
    assert fails(check(root), "mirror-drift")
    check(root, fix_mirrors=True)
    assert (root / MIRROR).read_bytes() == canon.read_bytes()  # BOM and CRLF stay byte-identical
    assert not fails(check(root))


def test_check_secret_and_hidden_unicode_fail(home, tmp_path, monkeypatch):
    from secrets_corpus import SECRETS

    root, _ = applied(tmp_path, monkeypatch)
    with (root / "AGENTS.md").open("ab") as f:
        f.write(f"- key {SECRETS['github-pat']} and zero​width\n".encode())
    codes = {p.code for p in fails(check(root))}
    assert "hidden-unicode" in codes and any(c.startswith("secret:") for c in codes)


def test_check_budget_exceeded_fails(home, tmp_path, monkeypatch):
    root, _ = applied(tmp_path, monkeypatch, surfaces="antigravity")
    with (root / "AGENTS.md").open("ab") as f:
        f.write(b"- filler line\n" * 3000)
    assert fails(check(root), "budget-exceeded")


def test_check_fixture_like_fails_unless_opted_out(home, tmp_path, monkeypatch):
    root, lk = applied(tmp_path, monkeypatch)
    put(root, "tests/fixtures/AGENTS.md", "- fixture text\n")
    assert fails(check(root), "fixture-like")
    lk.decisions.append({"signature": "tests/fixtures/AGENTS.md", "kind": "fixture-like", "choice": "keep"})
    (root / lock.NAME).write_text(lock.dump(lk), encoding="utf-8")
    assert not fails(check(root), "fixture-like")


def test_check_needs_no_run_dir(home, tmp_path, monkeypatch, capsys):
    root, _ = applied(tmp_path, monkeypatch)
    shutil.rmtree(paths.state_dir(os.environ, sys.platform))
    assert not fails(check(root))
    monkeypatch.chdir(root)
    assert cli.main(["check"]) == 0
    put(root, ".cursor/rules/new.mdc", "---\nalwaysApply: true\n---\n- x\n")
    assert cli.main(["check"]) == 6
    assert "new-instruction-file" in capsys.readouterr().out


def test_cli_verify_exit_codes(home, tmp_path, monkeypatch, capsys):
    root, _ = applied(tmp_path, monkeypatch)
    monkeypatch.chdir(root)
    assert cli.main(["verify"]) == 0
    put(root, ".cursorrules", (root / "AGENTS.md").read_bytes())
    assert cli.main(["verify"]) == 1
    assert "loaded once" in capsys.readouterr().out
