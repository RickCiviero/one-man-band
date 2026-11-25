from pathlib import Path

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
