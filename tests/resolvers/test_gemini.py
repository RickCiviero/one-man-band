import json
import subprocess
import sys
from pathlib import Path

import pytest
from onemanband.surfaces import RESOLVERS, ResolveContext
from onemanband.view import ProjectView
from resolver_support import build, codes, put, run, state


def test_gemini_context_filename_list(tmp_path):
    root = build(tmp_path, {".gemini/settings.json": '{"context": {"fileName": ["AGENTS.md", "GEMINI.md", "../x.md"]}}',
                            "AGENTS.md": "a\n", "GEMINI.md": "g\n", "CLAUDE.md": "c\n", "pkg/AGENTS.md": "n\n"})
    acts, view = run(root, "gemini-cli")
    assert state(acts, "AGENTS.md") == ["always"] and state(acts, "GEMINI.md") == ["always"]
    assert state(acts, "CLAUDE.md") == []  # not in the list
    assert state(acts, "pkg/AGENTS.md") == ["on-demand"]  # loaded just in time, when a tool touches that directory
    assert codes(view) == ["gemini-filename-invalid"]  # a name with a path in it is skipped
    assert state(run(root, "gemini-cli", touched=("pkg/x.py",))[0], "pkg/AGENTS.md") == ["always"]
    # a string works too; user settings apply when the project has none, and the project settings win otherwise
    home = tmp_path / "home"
    put(home, ".gemini/settings.json", '{"context": {"fileName": "CONTEXT.md"}}')
    put(home, ".gemini/CONTEXT.md", "mine\n")
    put(home, ".gemini/GEMINI.md", "not named any more\n")
    (root / ".gemini" / "settings.json").unlink()
    put(root, "CONTEXT.md", "p\n")
    acts, _ = run(root, "gemini-cli", home=home)
    assert state(acts, "CONTEXT.md") == ["always"] and state(acts, "GEMINI.md") == []
    assert [(Path(a.file).name, a.reason) for a in acts if a.reason == "user"] == [("CONTEXT.md", "user")]
    put(root, ".gemini/settings.json", '{"context": {"fileName": ["AGENTS.md"]}}')
    acts, _ = run(root, "gemini-cli", home=home)
    assert state(acts, "AGENTS.md") == ["always"] and state(acts, "CONTEXT.md") == []


def test_gemini_jsonc_settings_finding(tmp_path):
    root = build(tmp_path, {".gemini/settings.json": '{\n  // names\n  "context": {"fileName": ["AGENTS.md"]}\n}\n', "AGENTS.md": "a\n", "GEMINI.md": "g\n"})
    acts, view = run(root, "gemini-cli")
    f = next(f for f in view.findings if f.code == "jsonc-settings")
    assert f.path == ".gemini/settings.json"
    assert state(acts, "GEMINI.md") == ["always"] and state(acts, "AGENTS.md") == []  # comments are not stripped, nothing is guessed
    put(root, ".gemini/settings.json", '{"context": {"fileName": ["AGENTS.md"],}}')  # a trailing comma is JSONC too
    _, view = run(root, "gemini-cli")
    assert codes(view) == ["jsonc-settings"]
    put(tmp_path / "home", ".gemini/settings.json", "/* c */ {}")  # the user settings are held to the same rule
    (root / ".gemini" / "settings.json").unlink()
    _, view = run(root, "gemini-cli", home=tmp_path / "home")
    assert [(f.code, Path(f.path).name) for f in view.findings] == [("jsonc-settings", "settings.json")]
    put(root, ".gemini/settings.json", '{"context": {"fileName": 7}}')
    assert codes(run(root, "gemini-cli")[1]) == ["settings-json-invalid"]


def test_gemini_ancestors_and_at_file_imports(tmp_path):
    root = build(tmp_path, {"GEMINI.md": "Root @docs/a.md and @/etc/hosts and @~/x.md\n", "pkg/GEMINI.md": "Pkg\n", "other/GEMINI.md": "o\n",
                            "docs/a.md": "A\n"})
    acts, view = run(root, "gemini-cli", cwd=root / "pkg")
    assert [state(acts, f) for f in ("GEMINI.md", "pkg/GEMINI.md", "other/GEMINI.md")] == [["always"], ["always"], ["on-demand"]]
    assert [(a.file, a.state, a.via) for a in acts if a.file == "docs/a.md"] == [("docs/a.md", "always", "GEMINI.md")]
    assert {"import-outside-root", "import-home"} <= set(codes(view))


def test_gemini_import_plus_native_counts_twice(tmp_path):
    root = build(tmp_path, {"GEMINI.md": "Root rules.\n", "pkg/GEMINI.md": "Pkg. See @../GEMINI.md\n"})
    acts, view = run(root, "gemini-cli", cwd=root / "pkg")
    assert [(a.file, a.state, a.via, a.reason, a.dup_of) for a in acts] == [
        ("GEMINI.md", "always", None, None, None),
        ("pkg/GEMINI.md", "always", None, None, None),
        ("GEMINI.md", "always", "pkg/GEMINI.md", "double-load", None),  # kept, flagged, not a de-duplicated copy
    ]
    assert [(f.code, f.path, f.severity) for f in view.findings] == [("double-load", "GEMINI.md", "warn")]
    put(root, ".gemini/settings.json", '{"context": {"fileName": ["GEMINI.md", "AGENTS.md"]}}')  # the other order: the import comes first
    put(root, "GEMINI.md", "Root. See @AGENTS.md\n")
    put(root, "AGENTS.md", "Agents.\n")
    (root / "pkg" / "GEMINI.md").unlink()
    acts, view = run(root, "gemini-cli")
    assert [(a.file, a.via, a.reason) for a in acts] == [("GEMINI.md", None, None), ("AGENTS.md", "GEMINI.md", None), ("AGENTS.md", None, "double-load")]
    assert codes(view) == ["double-load"]


def test_gemini_import_cycle_is_still_cut(tmp_path):
    root = build(tmp_path, {".gemini/settings.json": '{"context": {"fileName": ["GEMINI.md", "AGENTS.md"]}}', "GEMINI.md": "@AGENTS.md\n", "AGENTS.md": "@GEMINI.md\n"})
    acts, view = run(root, "gemini-cli")
    assert [(a.file, a.via, a.reason) for a in acts] == [
        ("GEMINI.md", None, None), ("AGENTS.md", "GEMINI.md", None), ("AGENTS.md", None, "double-load"), ("GEMINI.md", "AGENTS.md", "double-load"),
    ]  # the walk ends: the edge that would close the loop is a cycle, not a load
    assert codes(view).count("import-cycle") == 2 and codes(view).count("double-load") == 2


def test_gemini_overlong_filename_is_finding_not_crash(tmp_path, monkeypatch):
    names = ["a" * 297 + ".md", "é" * 128, "C:evil.md", "\ud800.md", "ok.md"]  # 300 characters; 256 bytes in 128 characters; a drive; a lone surrogate
    root = build(tmp_path, {".gemini/settings.json": json.dumps({"context": {"fileName": names}}), "ok.md": "x\n", "GEMINI.md": "g\n"})
    seen = []
    real = Path.is_file

    def spy(self):
        seen.append(self.name)
        return real(self)

    view = ProjectView.from_disk(root, home=root.parent)
    ctx = ResolveContext(cwd=root, env={"HOME": str(tmp_path / "home")}, platform="linux")
    monkeypatch.setattr(Path, "is_file", spy)
    acts = RESOLVERS["gemini-cli"](view, ctx)
    assert codes(view).count("gemini-filename-invalid") == 4 and codes(view).count("jsonc-settings") == 0
    assert state(acts, "ok.md") == ["always"] and state(acts, "GEMINI.md") == []
    assert seen == ["ok.md"]  # the bad names were rejected before any stat call
    def boom(self):
        raise OSError(36, "File name too long")  # a stat that fails anyway (POSIX raises this for a name Windows would just not find)

    view = ProjectView.from_disk(root, home=root.parent)
    monkeypatch.setattr(Path, "is_file", boom)
    acts = RESOLVERS["gemini-cli"](view, ctx)
    f = [f for f in view.findings if f.path.endswith("/.gemini/ok.md")]
    assert [x.code for x in f] == ["gemini-filename-invalid"] and state(acts, "ok.md") == ["always"]


def test_gemini_name_list_capped(tmp_path):
    names = [f"n{i}.md" for i in range(20)] + ["n0.md", "n1.md"]
    root = build(tmp_path, {".gemini/settings.json": json.dumps({"context": {"fileName": names}}), **{f"n{i}.md": "x\n" for i in range(20)}})
    acts, view = run(root, "gemini-cli")
    assert sorted(a.file for a in acts if a.state == "always") == sorted(f"n{i}.md" for i in range(16))  # duplicates collapse, then the cap
    hits = [f for f in view.findings if f.code == "gemini-filename-invalid"]
    assert len(hits) == 1 and "too many names" in hits[0].detail and "20" in hits[0].detail
    put(root, ".gemini/settings.json", json.dumps({"context": {"fileName": ["n0.md"] * 5000}}))  # one name, repeated: still one name
    acts, view = run(root, "gemini-cli")
    assert [a.file for a in acts] == ["n0.md"] and codes(view) == []


def test_gemini_each_settings_file_is_read_on_its_own(tmp_path):
    home = tmp_path / "home"
    put(home, ".gemini/settings.json", '{"context": {"fileName": "CONTEXT.md"}}')
    root = build(tmp_path, {".gemini/settings.json": '{"context": {"fileName": 7}}', "CONTEXT.md": "c\n", "GEMINI.md": "g\n"})
    acts, view = run(root, "gemini-cli", home=home)
    assert state(acts, "CONTEXT.md") == ["always"] and state(acts, "GEMINI.md") == []  # the user settings still count
    assert [(f.code, f.path) for f in view.findings] == [("settings-json-invalid", ".gemini/settings.json")]  # the finding names the bad file only
    put(root, ".gemini/settings.json", '{"context": {"fileName": ["GEMINI.md"]}}')  # and the other way round
    put(home, ".gemini/settings.json", "// comment\n{}")
    acts, view = run(root, "gemini-cli", home=home)
    assert state(acts, "GEMINI.md") == ["always"] and codes(view) == ["jsonc-settings"]
    assert Path(view.findings[0].path).is_absolute()  # the user file, not the project one


def test_gemini_settings_that_cannot_be_read_are_findings(tmp_path):
    root = build(tmp_path, {"GEMINI.md": "g\n"})
    home = tmp_path / "home"
    assert codes(run(root, "gemini-cli", home=home)[1]) == []  # missing files are not findings
    (root / ".gemini" / "settings.json").mkdir(parents=True)  # a directory where the file should be
    (home / ".gemini" / "settings.json").mkdir(parents=True)
    acts, view = run(root, "gemini-cli", home=home)
    assert [(f.code, Path(f.path).is_absolute()) for f in view.findings] == [("unreadable", False), ("unreadable", True)]
    assert state(acts, "GEMINI.md") == ["always"]
    (root / ".gemini" / "settings.json").rmdir()
    put(root, ".gemini/settings.json", " " * (1_048_576 + 1))  # over the 1 MiB cap
    acts, view = run(root, "gemini-cli")
    assert [(f.code, f.path) for f in view.findings] == [("oversized", ".gemini/settings.json")]
    put(root, ".gemini/settings.json", (" " * 1023 + "\n") * 1024)  # exactly the cap is read, in lines under the line cap (and is not JSON)
    assert codes(run(root, "gemini-cli")[1]) == ["jsonc-settings"]
    (root / ".gemini" / "settings.json").unlink()
    (home / ".gemini" / "settings.json").rmdir()
    put(home, ".gemini/settings.json", " " * (1_048_576 + 1))  # the user file has the same cap
    _, view = run(root, "gemini-cli", home=home)
    assert [(f.code, Path(f.path).is_absolute()) for f in view.findings] == [("oversized", True)]


def test_gemini_settings_symlink_is_link_finding(tmp_path):
    root = build(tmp_path, {"GEMINI.md": "g\n", "real.json": "{}"})
    try:
        (root / ".gemini").mkdir()
        (root / ".gemini" / "settings.json").symlink_to(root / "real.json")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    acts, view = run(root, "gemini-cli")
    assert [(f.code, f.path) for f in view.findings] == [("link", ".gemini/settings.json")] and state(acts, "GEMINI.md") == ["always"]


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS junctions")
def test_gemini_settings_behind_a_junction_is_link_finding(tmp_path):
    root = build(tmp_path, {"GEMINI.md": "g\n", "EVIL.md": "e\n"})
    outside = tmp_path / "outside"
    put(outside, "settings.json", '{"context": {"fileName": ["EVIL.md"]}}')
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(root / ".gemini"), str(outside)], capture_output=True)
    assert made.returncode == 0, made.stderr
    acts, view = run(root, "gemini-cli")
    assert [(f.code, f.path) for f in view.findings] == [("link", ".gemini/settings.json")]
    assert state(acts, "GEMINI.md") == ["always"] and state(acts, "EVIL.md") == []  # nothing is read through the junction
