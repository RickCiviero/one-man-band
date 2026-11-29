"""Repository evidence (spec 7.3): strength rules, config parsing, stale references, and the list of files it may open."""

import os
from pathlib import Path

import pytest
from onemanband import evidence


def put(root: Path, name: str, text: str = "") -> None:
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def got(root: Path) -> dict[tuple[str, str], str]:
    return {(e.key, e.value): e.strength for e in evidence.gather(root)}


def test_lockfile_strong(tmp_path):
    put(tmp_path, "pnpm-lock.yaml")
    (ev,) = evidence.gather(tmp_path)
    assert (ev.key, ev.value, ev.strength, ev.path) == ("package-manager", "pnpm", "strong", "pnpm-lock.yaml")
    assert ev.id == "E1"


def test_two_lockfiles_demoted_to_medium(tmp_path):
    put(tmp_path, "pnpm-lock.yaml")
    put(tmp_path, "package-lock.json")
    assert got(tmp_path) == {("package-manager", "pnpm"): "medium", ("package-manager", "npm"): "medium"}
    put(tmp_path, "package.json", '{"packageManager": "pnpm@9.1.0"}')  # a third source that disagrees with one of them
    assert set(got(tmp_path).values()) == {"medium"}


def test_lockfile_and_package_manager_agree_stay_strong(tmp_path):
    put(tmp_path, "pnpm-lock.yaml")
    put(tmp_path, "package.json", '{"packageManager": "pnpm@9.1.0"}')
    assert {v for (k, _), v in got(tmp_path).items() if k == "package-manager"} == {"strong"}


@pytest.mark.parametrize("spec, want", [(">=3.11,<4", "3.11"), (">=3.9, <4", "3.9"), ("==3.11.*", "3.11"), ("~=3.11", "3.11"), ("<4,>=3.11", "3.11")])
def test_requires_python_ranges(tmp_path, spec, want):
    put(tmp_path, "pyproject.toml", f'[project]\nrequires-python = "{spec}"\n')
    assert ("python-version", want) in got(tmp_path)


def test_workspace_and_flag_commands_not_stale(tmp_path):
    put(tmp_path, "package.json", '{"scripts": {"build": "x"}}')
    text = "`pnpm --filter web build` `yarn workspace a build` `make -C sub all` `pnpm deploy`\n"
    assert evidence.stale_refs(text, tmp_path, evidence.scripts(tmp_path)) == []


def test_editorconfig_root_section_only(tmp_path):
    put(tmp_path, ".editorconfig", "root = true\n[*.py]\nindent_size = 8\nmax_line_length = 79\n[*]\nindent_style = space\nindent_size = 2\nmax_line_length = 100\n")
    assert got(tmp_path) == {("indent", "2"): "strong", ("line-length", "100"): "strong"}


def test_prettier_jsonc_ignored(tmp_path):
    put(tmp_path, ".prettierrc", '{\n  // single quotes\n  "singleQuote": true\n}\n')
    assert got(tmp_path) == {("formatter", "prettier"): "strong"}  # the file exists; its comments make it unreadable as JSON
    put(tmp_path, ".prettierrc.json", '{"singleQuote": true, "semi": false, "printWidth": 100, "tabWidth": 2}')
    g = got(tmp_path)
    assert g[("quotes", "single")] == "strong" and g[("semicolons", "never")] == "strong"
    assert g[("line-length", "100")] == "strong" and g[("indent", "2")] == "strong"


def test_pyproject_line_length(tmp_path):
    put(tmp_path, "pyproject.toml", '[project]\nrequires-python = ">=3.11"\n[tool.ruff]\nline-length = 120\n')
    g = got(tmp_path)
    assert g[("line-length", "120")] == "strong" and g[("python-version", "3.11")] == "medium" and g[("linter", "ruff")] == "strong"
    put(tmp_path, "pyproject.toml", "[tool.ruff]\nline-length = 120\n[tool.black]\nline-length = 88\n")
    g = got(tmp_path)
    assert g[("line-length", "120")] == "medium" and g[("line-length", "88")] == "medium"


def test_stale_script_and_path(tmp_path):
    put(tmp_path, "package.json", '{"scripts": {"build": "x", "test": "y"}}')
    put(tmp_path, "Makefile", "lint:\n\truff check .\n.PHONY: lint\nVAR := 1\n")
    put(tmp_path, "src/app.py")
    sc = evidence.scripts(tmp_path)
    assert sc == {"build", "test", "lint"}
    text = (
        "Run `npm run build` and `npm run deploy`.\n"
        "Use `pnpm test`, `pnpm install`, `pnpm lint2`, `make lint`, `make ship`, `yarn run nope`.\n"
        "See `src/app.py`, `src/gone.py`, `https://x.dev/a/b`, `a/../../etc`.\n"
    )
    found = evidence.stale_refs(text, tmp_path, sc)
    assert [(f.code, f.line) for f in found] == [
        ("stale-script", 1), ("stale-script", 2), ("stale-script", 2), ("stale-script", 2), ("stale-path", 3),
    ]
    assert "deploy" in found[0].detail and "gone.py" in found[-1].detail
    assert all(f.severity == "warn" for f in found)


ALLOW = {"package.json", "pyproject.toml", "Makefile", ".editorconfig", ".nvmrc", ".node-version", ".python-version", ".tool-versions", ".prettierrc", ".prettierrc.json"}


@pytest.fixture
def opened(monkeypatch):
    seen: list[str] = []
    real = os.open

    def spy(path, *a, **k):
        seen.append(str(path))
        return real(path, *a, **k)

    monkeypatch.setattr(os, "open", spy)
    return seen


def test_evidence_reads_only_known_files(tmp_path, opened):
    for name in ("pnpm-lock.yaml", "yarn.lock", "go.sum", "Cargo.lock", "tsconfig.json", "eslint.config.js", "vitest.config.ts", "commitlint.config.js",
                 "secret.txt", "CLAUDE.md", ".env"):
        put(tmp_path, name, "x")
    put(tmp_path, "package.json", '{"packageManager": "pnpm@9", "engines": {"node": ">=20"}, "scripts": {"a": "b"}, "devDependencies": {"jest": "1"}}')
    put(tmp_path, "pyproject.toml", "[tool.ruff]\nline-length = 100\n")
    for name in (".editorconfig", ".nvmrc", ".node-version", ".python-version", ".tool-versions", "Makefile", ".prettierrc", ".prettierrc.json"):
        put(tmp_path, name, "{}" if "prettier" in name else "node 20\n")
    evidence.gather(tmp_path)
    evidence.scripts(tmp_path)
    evidence.stale_refs("`src/x/y.py` `npm run zz`", tmp_path, set())
    rels = {Path(p).relative_to(tmp_path).as_posix() for p in opened if Path(p).is_absolute() and str(tmp_path) in p}
    assert rels and rels <= ALLOW, rels - ALLOW
    assert evidence.READ_FILES == ALLOW
