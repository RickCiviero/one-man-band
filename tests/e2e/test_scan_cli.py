"""The scan commands through the command line: the card, the run directory, the gates, preview and clean. Nothing is written in the project."""

import json
import os
import stat
import sys

import pytest
import repo_factory
from fs_support import build, put
from onemanband import cli, paths


@pytest.fixture
def sprawl(home, tmp_path, monkeypatch):
    root = repo_factory.make("sprawl", tmp_path / "repo")
    monkeypatch.chdir(root)
    return root


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def runs_dir():
    return paths.state_dir(os.environ, sys.platform) / "runs"


def the_run():
    (d,) = [p for p in runs_dir().iterdir() if p.is_dir()]
    return d


def snapshot(root):
    return {p.relative_to(root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(root.rglob("*")) if p.is_file()}


def set_config(text):
    put(paths.config_dir(os.environ, sys.platform), "config.toml", text)


# ---- scan ---------------------------------------------------------------------------------------------------------------------------------------


def test_scan_prints_the_card_and_writes_the_run_directory(sprawl, capsys):
    code, out, err = run(capsys, "scan")
    assert code == 0 and err == ""
    # the repository shows Claude Code, the Copilot files, Cursor, Gemini and Antigravity; the fake home has the folders of Codex and Copilot CLI
    assert out.startswith("Sound check... 16 instruction files, 8 surfaces in use,")
    assert "Surface" in out and "Always-on" in out and "Duplicates" in out and "claude-code" in out and "Analysis ~" in out
    assert out.isascii()  # any console prints the card
    d = the_run()
    assert sorted(p.name for p in d.iterdir()) == ["batch-001.txt", "inventory.json", "manifest.json"] and f"Run: {d.name}" in out
    inv = json.loads((d / "inventory.json").read_text(encoding="utf-8"))
    assert inv["run_id"] == d.name and len(inv["files"]) == 16
    assert inv["surfaces_selected"] == ["claude-code", "codex", "copilot-vscode", "copilot-cli", "copilot-github", "cursor", "gemini-cli", "antigravity"]
    if os.name == "posix":
        assert stat.S_IMODE(d.stat().st_mode) == 0o700  # a private directory
    pointer = json.loads((runs_dir().parent / "current-run.json").read_text(encoding="utf-8"))
    assert pointer == {"run_id": d.name, "dir": str(d)}
    for f in ("AGENTS.md", "CLAUDE.md", ".cursorrules"):  # no instruction text on the screen or in the inventory
        for line in (sprawl / f).read_text(encoding="utf-8").splitlines():
            assert len(line) < 12 or (line not in out and line not in json.dumps(inv)), line


def test_scan_writes_nothing_in_project(sprawl, capsys):
    before = snapshot(sprawl)
    code, _, _ = run(capsys, "scan", "--user-level", "analyze")
    assert code == 0 and snapshot(sprawl) == before  # content and modification times: not a byte in the project changed
    assert sprawl not in the_run().parents  # the run directory is in the state directory


def test_cost_gate_exit_3(home, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(repo_factory.make("huge", tmp_path / "repo"))
    code, out, _ = run(capsys, "scan")
    assert code == 3 and "--yes-expensive" in out and "Analysis ~ 2" in out  # est. tokens: 4 x about 56 000 + 6 000
    assert not runs_dir().exists()  # nothing is written when a gate stops the scan
    code, out, _ = run(capsys, "scan", "--yes-expensive")
    assert code == 0 and "Batches: 2" in out and sorted(p.name for p in the_run().iterdir()) == ["batch-001.txt", "batch-002.txt", "inventory.json", "manifest.json"]


def test_batches_gate_exit_4(home, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(repo_factory.make("huge", tmp_path / "repo"))
    set_config("max_batches = 1\n")  # the file needs two batches
    code, out, _ = run(capsys, "scan", "--yes-expensive")
    assert code == 4 and "max_batches (1)" in out and not runs_dir().exists()
    code, _, _ = run(capsys, "scan")  # the cost gate is not what stops it: too many batches stops first, and --yes-expensive cannot lift it
    assert code == 4 and not runs_dir().exists()


def test_json_output_has_the_inventory_and_no_card(sprawl, capsys):
    code, out, _ = run(capsys, "scan", "--json")
    doc = json.loads(out)
    assert code == 0 and "Sound check" not in out and set(doc) >= {"inventory", "analysis_tokens", "batches", "redacted", "run_id", "run_dir"}
    assert doc["batches"] == 1 and doc["inventory"]["schema"] == 1 and doc["run_id"] == the_run().name
    code, out, _ = run(capsys, "scan", "--json", "--surfaces", "codex", "--out", str(sprawl.parent / "elsewhere"))
    assert code == 0 and json.loads(out)["run_dir"] == str(sprawl.parent / "elsewhere")


def test_options(sprawl, capsys):
    code, out, _ = run(capsys, "scan", "--surfaces", "codex,zed", "--mode", "lean", "--keep-scoped", "--user-level", "off", "--claude-mode", "claude-md")
    assert code == 0 and "Surfaces: codex, zed" in out and "claude-code" not in out.split("Surface ")[1]
    inv = json.loads((the_run() / "inventory.json").read_text(encoding="utf-8"))
    assert inv["options"] == {"mode": "lean", "keep_scoped": True, "user_level": "off", "claude_mode": "claude-md", "excludes": [], "denied_by_policy": []}
    code, out, _ = run(capsys, "scan", "--exclude", "packages/legacy/**", "--exclude", "**/*.mdc")
    assert code == 0 and "excluded 5" in out  # the folder and the four .mdc files
    target = sprawl.parent / "chosen"
    code, out, _ = run(capsys, "scan", "--out", str(target))
    assert code == 0 and (target / "inventory.json").is_file() and (target / "batch-001.txt").is_file()
    code, out, _ = run(capsys, "scan", "--out", str(target))  # not empty now
    assert code == 2 and "not empty" in out


@pytest.mark.parametrize("argv", [["--surfaces", "emacs"], ["--exclude", "a\\b"], ["--mode", "heavy"], ["--user-level", "all"], ["--claude-mode", "both"]])
def test_bad_options_exit_2_and_write_nothing(sprawl, capsys, argv):
    code, out, err = run(capsys, "scan", *argv)
    assert code == 2 and (out + err).strip() != "" and not runs_dir().exists()


def test_scan_from_a_subfolder_scans_the_whole_project(sprawl, monkeypatch, capsys):
    monkeypatch.chdir(sprawl / "packages" / "legacy")
    code, out, _ = run(capsys, "scan", "--json")
    assert code == 0 and json.loads(out)["inventory"]["root"] == sprawl.as_posix() and len(json.loads(out)["inventory"]["files"]) == 16


def test_a_project_with_no_instruction_files(home, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(build(tmp_path, {"README.md": "Nothing here.\n"}))
    code, out, _ = run(capsys, "scan")
    assert code == 0 and "no instruction files" in out and not runs_dir().exists()


def test_secrets_reach_neither_the_screen_nor_the_run_directory(home, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(repo_factory.make("secrets", tmp_path / "repo"))
    code, out, _ = run(capsys, "scan")
    assert code == 0 and "6 secrets." in out and "[fail] AGENTS.md:9 secret:private-key-block" in out  # reported by rule and place: 5 in AGENTS.md, 1 in the .mdc
    S = repo_factory.SECRETS
    values = [S["github-pat"], S["aws-access-key"], S["generic-secret"].split("=")[1], S["url-credentials"].split(":")[2].split("@")[0], *S["private-key-block"].split("\n")[1:-1]]
    blob = out + "".join(p.read_text(encoding="utf-8") for p in the_run().iterdir())
    assert [v for v in values if v in blob] == [] and "[REDACTED:github-pat]" in blob


# ---- preview and clean -------------------------------------------------------------------------------------------------------------------------


def test_preview_prints_the_batch_and_refuses_what_is_not_there(sprawl, capsys):
    assert run(capsys, "preview", "1")[0] == 2  # nothing scanned yet
    run(capsys, "scan")
    code, out, _ = run(capsys, "preview", "1")
    assert code == 0 and out == (the_run() / "batch-001.txt").read_text(encoding="utf-8") and out.startswith("<<<OMB-DATA ")
    for bad in ("2", "0", "analysis", "x"):
        code, out, _ = run(capsys, "preview", bad)
        assert code == 2 and "<<<OMB-DATA" not in out


def test_clean_deletes_the_batches_and_nothing_else(sprawl, capsys):
    run(capsys, "scan")
    d = the_run()
    code, out, _ = run(capsys, "clean")
    assert code == 0 and "2 file(s)" in out and sorted(p.name for p in d.iterdir()) == ["inventory.json"]
    assert run(capsys, "preview", "1")[0] == 2
    assert run(capsys, "clean")[0] == 0  # nothing left to delete is not an error


def test_clean_deletes_only_in_a_folder_a_scan_wrote(home, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(build(tmp_path, {}))
    other = tmp_path / "somewhere-else"
    put(other, "batch-001.txt", "not a batch of ours\n")
    put(other, "manifest.json", "{}")
    put(paths.state_dir(os.environ, sys.platform), "current-run.json", json.dumps({"run_id": "x", "dir": str(other)}))  # a pointer to a foreign folder
    code, out, _ = run(capsys, "clean")
    assert code == 0 and "nothing to clean" in out.lower() and sorted(p.name for p in other.iterdir()) == ["batch-001.txt", "manifest.json"]


def test_clean_without_a_scan_is_not_an_error(home, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(build(tmp_path, {}))
    code, out, _ = run(capsys, "clean")
    assert code == 0 and "nothing to clean" in out.lower()


# ---- doctor and the rest ---------------------------------------------------------------------------------------------------------------------


def test_doctor_prints_the_checks_and_exits_0(sprawl, capsys):
    code, out, _ = run(capsys, "doctor")
    assert code == 0 and "[ok  ] python" in out and "[warn] surfaces" in out and "detected here: claude-code" in out and "[ok  ] lock" in out


def test_doctor_exits_1_when_a_check_fails(sprawl, capsys):
    set_config("no_such_key = 1\n")
    code, out, _ = run(capsys, "doctor")
    assert code == 1 and "[fail] settings" in out


def test_usage_errors(capsys):
    code, out, err = run(capsys)
    assert code == 2 and "usage" in (out + err).lower()
    assert run(capsys, "nope")[0] == 2
    assert run(capsys, "--version")[0] == 0


def test_a_block_too_big_for_any_batch_exits_4_naming_the_block(sprawl, capsys, monkeypatch):
    from onemanband.batch import BlockTooBig

    def too_big(inv, *a, **k):
        raise BlockTooBig("F1:B1", "AGENTS.md", 1, 2002, 4079, 1000)

    monkeypatch.setattr(cli, "make_batches", too_big)
    code, out, err = run(capsys, "scan", "--json")
    doc = json.loads(out)
    assert code == 4 and doc["exit"] == 4 and "F1:B1" in doc["error"] and "inventory" in doc
    assert not runs_dir().exists() or not any(runs_dir().iterdir())  # nothing written
