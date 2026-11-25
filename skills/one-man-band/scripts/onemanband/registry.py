"""The tool registry: which files each surface loads. `load_registry` validates strictly (unknown keys, ids, enums, duplicates, date)."""

import json
import re
from datetime import date
from pathlib import Path

from .safe_io import read_text

TIER1 = (
    "claude-code", "codex", "copilot-vscode", "copilot-cli", "copilot-github", "copilot-instructions-only", "cursor", "gemini-cli", "antigravity",
)
TIER2 = ("windsurf", "zed", "cline", "opencode", "amp", "kiro", "junie")
TIER3 = ("roo", "kilo", "aider", "continue", "goose", "warp", "droid", "augment", "qwen-code")
SURFACE_IDS = frozenset(TIER1 + TIER2 + TIER3)

WALKS = ("ancestors", "root-to-cwd", "root", "recursive", "first-match")
ACTIVATIONS = ("always", "scoped", "on-demand", "manual")
IMPORTS = ("at-path", "at-label", "none")
PRECEDENCE = ("later-wins", "earlier-wins", "none", "undefined")
_TOP = {"schema", "as_of", "surfaces"}
_SURFACE = {"tier", "tool", "project", "user", "managed", "limits", "dedupe_identical", "precedence", "verified", "sources", "notes"}
_ENTRY = {"pattern", "kind", "walk", "activation", "frontmatter", "imports"}
_LIMITS = {"max_chain_bytes", "max_file_bytes", "import_depth"}


def _check_keys(d: object, allowed: set[str], where: str, required: set[str] = frozenset()) -> dict:
    if not isinstance(d, dict):
        raise ValueError(f"{where}: expected an object")
    if extra := set(d) - allowed:
        raise ValueError(f"{where}: unknown key {sorted(extra)[0]!r}")
    if missing := required - set(d):
        raise ValueError(f"{where}: missing key {sorted(missing)[0]!r}")
    return d


def _enum(v: object, options: tuple, where: str) -> None:
    if v not in options:
        raise ValueError(f"{where}: bad value {v!r}")


def _entries(lst: object, where: str) -> None:
    if not isinstance(lst, list):
        raise ValueError(f"{where}: expected a list")
    seen: set[str] = set()
    for i, e in enumerate(lst):
        w = f"{where}[{i}]"
        _check_keys(e, _ENTRY, w, {"pattern", "kind", "walk", "activation"})
        if not (isinstance(e["pattern"], str) and e["pattern"] and isinstance(e["kind"], str) and e["kind"]):
            raise ValueError(f"{w}: pattern and kind must be non-empty strings")
        if e["pattern"] in seen:
            raise ValueError(f"{w}: duplicate pattern {e['pattern']!r}")
        seen.add(e["pattern"])
        _enum(e["walk"], WALKS, w + ".walk")
        _enum(e["activation"], ACTIVATIONS, w + ".activation")
        _enum(e.get("imports", "none"), IMPORTS, w + ".imports")
        fm = e.get("frontmatter", [])
        if not (isinstance(fm, list) and all(isinstance(x, str) for x in fm)):
            raise ValueError(f"{w}.frontmatter: expected a list of strings")


def _validate(data: object) -> None:
    _check_keys(data, _TOP, "registry", _TOP)
    assert isinstance(data, dict)
    if data["schema"] != 1:
        raise ValueError("registry: unsupported schema")
    if not (isinstance(data["as_of"], str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["as_of"])):
        raise ValueError("registry: bad as_of date")
    try:
        date.fromisoformat(data["as_of"])
    except ValueError:
        raise ValueError("registry: bad as_of date") from None
    if not isinstance(data["surfaces"], dict):
        raise ValueError("registry: surfaces must be an object")
    for sid, s in data["surfaces"].items():
        if sid not in SURFACE_IDS:
            raise ValueError(f"registry: unknown surface id {sid!r}")
        w = f"surface {sid}"
        _check_keys(s, _SURFACE, w, {"tier", "tool", "project", "verified"})
        _enum(s["tier"], (1, 2, 3), w + ".tier")
        if sid in TIER1 and s["tier"] != 1 or sid in TIER2 and s["tier"] != 2 or sid in TIER3 and s["tier"] != 3:
            raise ValueError(f"{w}: wrong tier")
        if not isinstance(s["tool"], str) or not isinstance(s["verified"], bool):
            raise ValueError(f"{w}: bad tool or verified")
        for part in ("project", "user", "managed"):
            _entries(s.get(part, []), f"{w}.{part}")
        lim = _check_keys(s.get("limits", {}), _LIMITS, w + ".limits")
        if not all(v is None or (isinstance(v, int) and not isinstance(v, bool) and v >= 0) for v in lim.values()):
            raise ValueError(f"{w}.limits: values must be null or non-negative integers")
        if s.get("dedupe_identical") not in (True, False, None):
            raise ValueError(f"{w}.dedupe_identical: bad value")
        _enum(s.get("precedence", "undefined"), PRECEDENCE, w + ".precedence")
        for key in ("sources", "notes"):
            v = s.get(key, [])
            if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                raise ValueError(f"{w}.{key}: expected a list of strings")


class Registry:
    def __init__(self, data: dict) -> None:
        self._data = data

    @property
    def as_of(self) -> str:
        return self._data["as_of"]

    def surface(self, sid: str) -> dict:
        return self._data["surfaces"][sid]

    def ids(self, tier: int | None = None) -> list[str]:
        return [k for k, v in self._data["surfaces"].items() if tier is None or v["tier"] == tier]

    def kinds(self) -> set[str]:
        return {e["kind"] for s in self._data["surfaces"].values() for part in ("project", "user", "managed") for e in s.get(part, [])}


def load_registry(path: Path | None = None) -> Registry:
    try:
        data = json.loads(read_text(path or Path(__file__).with_name("registry.json")))
    except (OSError, RecursionError) as e:
        raise ValueError(f"registry: cannot read {path}") from e
    except json.JSONDecodeError as e:
        raise ValueError("registry: invalid JSON") from e
    _validate(data)
    return Registry(data)
