import os
from datetime import date

import repo_factory
from fs_support import build, put
from onemanband import doctor as doctor_mod
from onemanband import lock as lockmod
from onemanband.doctor import doctor, render_doctor
from onemanband.registry import load_registry


def rows_of(tmp_path, root=None, **kw):
    env = {"HOME": str(tmp_path / "home")}
    return {name: (status, detail) for name, status, detail in doctor(env, "linux", root=root or tmp_path, **kw)}


def test_doctor_reports_python_registry_surfaces_tools_targets_settings_and_lock(tmp_path):
    root = repo_factory.make("sprawl", tmp_path / "repo")
    rows = doctor({"HOME": str(tmp_path / "home")}, "linux", root=root, today=date(2026, 11, 26))
    assert [r[0] for r in rows] == ["python", "registry", "surfaces", "tools", "settings", "write:project", "write:state", "lock"]
    got = {name: (status, detail) for name, status, detail in rows}
    assert got["python"][0] == "ok"
    assert got["registry"] == ("ok", "as of 2026-11-25 (1 days old)")
    reg = load_registry()
    status, detail = got["surfaces"]
    assert status == "warn" and detail.startswith(f"{len(reg.ids())} of {len(reg.ids())} unverified") and "claude-code" in detail and "qwen-code" in detail
    assert got["tools"] == ("ok", "detected here: claude-code, copilot-vscode, copilot-github, cursor, gemini-cli, antigravity")
    assert got["settings"][0] == "ok" and "max_batches=10 (default)" in got["settings"][1] and "user_level=analyze (default)" in got["settings"][1]
    assert got["write:project"][0] == "ok" and got["write:state"][0] == "ok" and "(will be created)" in got["write:state"][1]
    assert got["lock"] == ("ok", "no .one-man-band.lock.json yet: the first run writes it")


def test_the_registry_goes_stale_after_ninety_days(tmp_path):
    assert rows_of(tmp_path, today=date(2027, 2, 23))["registry"][0] == "ok"  # 90 days
    status, detail = rows_of(tmp_path, today=date(2027, 2, 24))["registry"]  # 91 days
    assert status == "warn" and "91 days old" in detail and "older than 90 days" in detail


def test_the_lock_is_validated(tmp_path):
    lk = lockmod.Lock(["codex"], {}, {"path": "AGENTS.md", "sha256": "a" * 64}, [], [], [], [], [], [])
    root = build(tmp_path, {".one-man-band.lock.json": lockmod.dump(lk)})
    status, detail = rows_of(tmp_path, root)["lock"]
    assert status == "ok" and "is valid" in detail
    (root / ".one-man-band.lock.json").write_text("{}", encoding="utf-8")
    status, detail = rows_of(tmp_path, root)["lock"]
    assert status == "fail" and "not valid" in detail


def test_a_bad_config_file_is_a_failed_check_and_a_missing_target_a_warning(tmp_path, monkeypatch):
    put(tmp_path / "home" / ".config" / "onemanband", "config.toml", "no_such_key = 1\n")
    rows = rows_of(tmp_path)
    assert rows["settings"][0] == "fail" and "unknown key" in rows["settings"][1]
    monkeypatch.setattr(os, "access", lambda p, mode: False)
    assert rows_of(tmp_path)["write:project"][0] == "warn"
    assert hasattr(doctor_mod, "render_doctor")


def test_render_is_one_line_per_check():
    text = render_doctor([("python", "ok", "3.11.9"), ("settings", "fail", "bad")])
    assert text == "[ok  ] python         3.11.9\n[fail] settings       bad\n"
