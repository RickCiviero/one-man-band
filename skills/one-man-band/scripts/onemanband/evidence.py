"""Repository evidence (spec 7.3): what the repo itself says about package manager, versions, tools and style. Deterministic and read-only.

Only the files named in `READ_FILES` are opened, each through the capped, link-checked reader of `safe_io`. Lockfiles and config files that
only need to exist are never opened. No subprocess. Parsing is JSON, TOML (`tomllib`) or plain line handling.
"""

import functools
import json
import os
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .model import Finding
from .safe_io import UnsafePathError, is_link, load_json, read_instruction

Strength = Literal["strong", "medium", "weak"]
_TOPICS = Path(__file__).with_name("topics.json")


@dataclass(frozen=True)
class Evidence:
    id: str
    key: str
    value: str
    strength: Strength
    path: str  # repo-relative, `/`-separated
    detail: str


@functools.lru_cache(maxsize=1)
def topics() -> dict:
    data = load_json(_TOPICS)
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise RuntimeError("topics.json is missing or has an unknown schema")
    return data


def valid(key: str, value: str) -> bool:
    """True when `key` is in the catalog (or is a custom `x-` key) and `value` fits it. A custom key takes any value."""
    cat = topics()
    if re.fullmatch(cat["custom_key_pattern"], key):
        return True
    spec = cat["keys"].get(key)
    if spec is None:
        return False
    return value in spec["values"] if "values" in spec else re.fullmatch(spec["pattern"], value) is not None


def _names(base: str, exts: str) -> list[str]:
    return [base + e for e in exts.split(" ")]


# File name -> (key, value). Its presence is strong evidence; nothing is read.
EXISTS: dict[str, tuple[str, str]] = {
    **{n: ("package-manager", v) for n, v in {
        "pnpm-lock.yaml": "pnpm", "package-lock.json": "npm", "yarn.lock": "yarn", "bun.lock": "bun", "bun.lockb": "bun",
        "uv.lock": "uv", "poetry.lock": "poetry", "pdm.lock": "pdm", "Cargo.lock": "cargo", "go.sum": "go"}.items()},
    **{n: ("test-runner", "vitest") for n in _names("vitest.config", ".ts .js .mts .mjs .cjs")},
    **{n: ("test-runner", "jest") for n in _names("jest.config", ".js .ts .mjs .cjs .json")},
    **{n: ("test-runner", "mocha") for n in _names(".mocharc", ".json .js .cjs .yml .yaml")},
    "pytest.ini": ("test-runner", "pytest"),
    **{n: ("e2e-runner", "playwright") for n in _names("playwright.config", ".ts .js .mjs .cjs")},
    **{n: ("e2e-runner", "cypress") for n in [*_names("cypress.config", ".ts .js .mjs .cjs"), "cypress.json"]},
    **{n: ("formatter", "prettier") for n in [*_names(".prettierrc", " .json .yml .yaml .json5 .js .cjs .mjs .toml"),
                                              *_names("prettier.config", ".js .cjs .mjs .ts")]},
    **{n: ("linter", "eslint") for n in [*_names("eslint.config", ".js .mjs .cjs .ts"), *_names(".eslintrc", " .json .js .cjs .yml .yaml")]},
    "ruff.toml": ("linter", "ruff"), ".ruff.toml": ("linter", "ruff"), ".flake8": ("linter", "flake8"), ".pylintrc": ("linter", "pylint"),
    "tsconfig.json": ("type-checker", "tsc"), "mypy.ini": ("type-checker", "mypy"), ".mypy.ini": ("type-checker", "mypy"),
    "pyrightconfig.json": ("type-checker", "pyright"),
    **{n: ("commit-style", "conventional") for n in [*_names("commitlint.config", ".js .cjs .mjs .ts"),
                                                     *_names(".commitlintrc", " .json .yml .yaml .js .cjs")]},
}
# Dependency name in package.json -> what it speaks for. Medium: a dependency is weaker than a config file.
DEPS: dict[str, tuple[tuple[str, str], ...]] = {
    "vitest": (("test-runner", "vitest"),), "jest": (("test-runner", "jest"),), "mocha": (("test-runner", "mocha"),),
    "@playwright/test": (("e2e-runner", "playwright"),), "cypress": (("e2e-runner", "cypress"),),
    "prettier": (("formatter", "prettier"),), "eslint": (("linter", "eslint"),), "typescript": (("type-checker", "tsc"),),
    "@biomejs/biome": (("formatter", "biome"), ("linter", "biome")),
}
PRETTIER_JSON = (".prettierrc", ".prettierrc.json")
# Every file that `gather` and `scripts` may open. tests/unit/test_evidence.py compares the opened paths with this.
READ_FILES = frozenset({
    "package.json", "pyproject.toml", "Makefile", ".editorconfig", ".nvmrc", ".node-version", ".python-version", ".tool-versions", *PRETTIER_JSON,
})


def _read(root: Path, name: str) -> str | None:
    try:
        got = read_instruction(root / name, root=root)
    except (OSError, UnsafePathError):
        return None
    return got[0] if got else None


def _json(root: Path, name: str) -> dict | None:
    text = _read(root, name)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _toml(root: Path, name: str) -> dict:
    text = _read(root, name)
    try:
        return tomllib.loads(text) if text else {}
    except (tomllib.TOMLDecodeError, RecursionError):
        return {}


def _dict(v: object) -> dict:
    return v if isinstance(v, dict) else {}


def _range_floor(spec: str) -> str:
    """`>=18 <21` -> `18`; `^3.11` -> `3.11`. Empty when nothing usable is left."""
    for tok in re.split(r"[,\s]+", re.sub(r"([<>=!~^]+)\s+", r"\g<1>", spec.strip())):
        if tok and tok[0] not in "<!|":
            return re.sub(r"(\.[*xX])+$", "", tok.lstrip(">=^~v"))
    return ""


def _editorconfig(text: str) -> dict[str, str]:
    """The keys of the `[*]` section only."""
    out, in_star = {}, False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            in_star = line == "[*]"
        elif in_star and "=" in line:
            k, _, v = line.partition("=")
            out[k.strip().lower()] = v.strip().lower()
    return out


def _prettier(cfg: dict, path: str, add: Callable[[str, str, Strength, str, str], None]) -> None:
    if isinstance(cfg.get("singleQuote"), bool):
        add("quotes", "single" if cfg["singleQuote"] else "double", "strong", path, "singleQuote")
    if isinstance(cfg.get("semi"), bool):
        add("semicolons", "always" if cfg["semi"] else "never", "strong", path, "semi")
    if isinstance(cfg.get("printWidth"), int):
        add("line-length", str(cfg["printWidth"]), "strong", path, "printWidth")
    if cfg.get("useTabs") is True:
        add("indent", "tab", "strong", path, "useTabs")
    elif isinstance(cfg.get("tabWidth"), int):
        add("indent", str(cfg["tabWidth"]), "strong", path, "tabWidth")


def gather(root: Path) -> list[Evidence]:
    root = Path(root)
    raw: list[tuple[str, str, Strength, str, str]] = []

    def add(key: str, value: str, strength: Strength, path: str, detail: str) -> None:
        if valid(key, value):
            raw.append((key, value, strength, path, detail))

    try:
        listing = os.listdir(root)
    except OSError:
        return []
    present = {n for n in listing if (root / n).is_file() and not is_link(root / n)}

    for name, (key, value) in EXISTS.items():
        if name in present:
            add(key, value, "strong", name, f"{name} exists")

    pkg = _json(root, "package.json") if "package.json" in present else None
    if pkg is not None:
        pm = pkg.get("packageManager")
        if isinstance(pm, str) and pm.partition("@")[0]:
            add("package-manager", pm.partition("@")[0], "strong", "package.json", "packageManager")
        node = _dict(pkg.get("engines")).get("node")
        if isinstance(node, str):
            add("node-version", _range_floor(node), "medium", "package.json", "engines.node")
        for dep in {**_dict(pkg.get("dependencies")), **_dict(pkg.get("devDependencies"))}:
            for key, value in DEPS.get(dep, ()):
                add(key, value, "medium", "package.json", f"dependency {dep}")
        if "commitlint" in pkg:
            add("commit-style", "conventional", "strong", "package.json", "commitlint key")
        if isinstance(pkg.get("prettier"), dict):
            add("formatter", "prettier", "strong", "package.json", "prettier key")
            _prettier(pkg["prettier"], "package.json", add)

    for name in PRETTIER_JSON:  # strict JSON only; a file with comments is not understood and gives no style evidence
        cfg = _json(root, name) if name in present else None
        if cfg is not None:
            _prettier(cfg, name, add)

    if "pyproject.toml" in present:
        py = _toml(root, "pyproject.toml")
        req = _dict(py.get("project")).get("requires-python")
        if isinstance(req, str):
            add("python-version", _range_floor(req), "medium", "pyproject.toml", "requires-python")
        tool = _dict(py.get("tool"))
        for tname, key, value in (("ruff", "linter", "ruff"), ("black", "formatter", "black"), ("pytest", "test-runner", "pytest"),
                                  ("mypy", "type-checker", "mypy"), ("pyright", "type-checker", "pyright")):
            if tname in tool:
                add(key, value, "strong", "pyproject.toml", f"[tool.{tname}]")
        for tname in ("ruff", "black"):
            width = _dict(tool.get(tname)).get("line-length")
            if isinstance(width, int):
                add("line-length", str(width), "strong", "pyproject.toml", f"[tool.{tname}] line-length")
        # shortcut: Python dev-dependency groups are not read, only [tool.*]; add them when a repo needs it

    for name, key in ((".nvmrc", "node-version"), (".node-version", "node-version"), (".python-version", "python-version")):
        text = _read(root, name) if name in present else None
        if text and text.split():
            add(key, text.split()[0].lstrip("v"), "strong", name, f"{name} says so")
    tv = _read(root, ".tool-versions") if ".tool-versions" in present else None
    for line in (tv or "").splitlines():
        parts = line.split("#")[0].split()
        if len(parts) >= 2 and parts[0] in ("nodejs", "node", "python"):
            add("python-version" if parts[0] == "python" else "node-version", parts[1].lstrip("v"), "strong", ".tool-versions", f"{parts[0]} line")

    ec = _read(root, ".editorconfig") if ".editorconfig" in present else None
    if ec is not None:
        cfg = _editorconfig(ec)
        style, size = cfg.get("indent_style"), cfg.get("indent_size") or cfg.get("tab_width")
        if style == "tab" or size == "tab":
            add("indent", "tab", "strong", ".editorconfig", "indent_style")
        elif size:
            add("indent", size, "strong", ".editorconfig", "indent_size")
        if "max_line_length" in cfg:
            add("line-length", cfg["max_line_length"], "strong", ".editorconfig", "max_line_length")

    # Two strong sources that disagree are both only a hint. Sources that agree stay strong.
    strong: dict[str, set[str]] = {}
    for key, value, strength, _, _ in raw:
        if strength == "strong":
            strong.setdefault(key, set()).add(value)
    return [
        Evidence(f"E{i}", key, value, "medium" if strength == "strong" and len(strong[key]) > 1 else strength, path, detail)
        for i, (key, value, strength, path, detail) in enumerate(raw, 1)
    ]


def _make_targets(text: str) -> set[str]:
    out = set()
    for line in text.splitlines():
        if not line or line[0] in "\t #.":
            continue
        head, sep, rest = line.partition(":")
        if not sep or rest.startswith("=") or "=" in head:
            continue
        out.update(t for t in head.split() if not any(c in t for c in "%$()"))
    return out


def scripts(root: Path) -> set[str]:
    """`package.json` scripts, `Makefile` targets and `[project.scripts]` names."""
    root, out = Path(root), set()
    pkg = _json(root, "package.json")
    if pkg is not None:
        out.update(_dict(pkg.get("scripts")))
    out.update(_make_targets(_read(root, "Makefile") or ""))
    out.update(_dict(_dict(_toml(root, "pyproject.toml").get("project")).get("scripts")))
    return out


# `pnpm <word>` and `yarn <word>` where the word is the tool's own command, not a script
_BUILTIN = frozenset(
    "install i add remove rm update up upgrade exec dlx run create init link unlink publish pack audit outdated list ls why config store "
    "help version import prune rebuild fetch patch dedupe cache global info deploy env setup login licenses workspaces node set bin".split()
)


def _command_script(tokens: list[str]) -> str | None:
    """The script or target a command line names, or None when it names none."""
    tool, args = tokens[0], [t for t in tokens[1:] if not t.startswith("-") and "=" not in t]
    if not args or any(t in ("--filter", "-F", "-C") for t in tokens):
        return None
    if tool in ("pnpm", "yarn") and args[0] == "workspace":
        return None
    if tool in ("npm", "pnpm", "yarn") and args[0] == "run":
        return args[1] if len(args) > 1 else None
    if tool in ("pnpm", "yarn") and args[0] not in _BUILTIN:
        return args[0]
    if tool == "make":
        return args[0]
    return None


def stale_refs(text: str, root: Path, scripts: set[str]) -> list[Finding]:
    """Backticked repo paths that do not exist and backticked commands naming a script or target that does not exist. `path` is left empty:
    the caller knows the file. Nothing is read, only `lexists` is asked."""
    root, out = Path(root), []
    for n, line in enumerate(text.splitlines(), 1):
        parts = line.split("`")
        for span in parts[1 : len(parts) - 1 + len(parts) % 2 : 2]:  # an unclosed last backtick pairs with nothing
            tokens = span.split()
            if not tokens:
                continue
            script = _command_script(tokens)
            if script is not None:
                if script not in scripts:
                    out.append(Finding("stale-script", "", n, "warn", f"`{span.strip()}`: no script or target named {script}"))
                continue
            ref = span.strip()
            plain = "://" not in ref and not ref.startswith(("/", "~", "$", "@", "-")) and not any(c in ref for c in "*?{}<>|:\\")
            if len(tokens) == 1 and "/" in ref and plain:
                rel = ref[2:] if ref.startswith("./") else ref
                if ".." not in rel.split("/") and not os.path.lexists(root / rel):
                    out.append(Finding("stale-path", "", n, "warn", f"{ref} does not exist"))
    return out
