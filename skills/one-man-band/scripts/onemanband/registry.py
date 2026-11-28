"""The tool registry: which files each surface loads. `load_registry` validates strictly (unknown keys, ids, enums, duplicates, date)."""

import json
import posixpath
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from .safe_io import read_text
from .scope import glob_match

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
_SURFACE = {"tier", "tool", "project", "user", "managed", "limits", "dedupe_identical", "precedence", "verified", "sources", "notes", "skills"}
_ENTRY = {"pattern", "kind", "walk", "activation", "frontmatter", "imports"}
_SKILL = {"scope", "path", "verified"}
SKILL_SCOPES = ("user", "project", "plugin")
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


def _skills(lst: object, where: str) -> None:
    """The folders that hold `skills/*/SKILL.md` files: `~/` is the home folder, else relative to the project; never absolute or `..`."""
    if not isinstance(lst, list):
        raise ValueError(f"{where}: expected a list")
    seen: set[tuple[str, str]] = set()
    for i, e in enumerate(lst):
        w = f"{where}[{i}]"
        _check_keys(e, _SKILL, w, _SKILL)
        _enum(e["scope"], SKILL_SCOPES, w + ".scope")
        path = e["path"]
        if not (isinstance(path, str) and path and isinstance(e["verified"], bool)):
            raise ValueError(f"{w}: bad path or verified")
        rel = path[2:] if path.startswith("~/") else path
        if not rel or rel.startswith("/") or "\\" in path or ":" in path or ".." in rel.split("/"):
            raise ValueError(f"{w}: path must be relative to the project or to ~/")
        if (e["scope"], path) in seen:
            raise ValueError(f"{w}: duplicate path {path!r}")
        seen.add((e["scope"], path))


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
        _skills(s.get("skills", []), f"{w}.skills")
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


@lru_cache(maxsize=1)
def shipped() -> Registry:
    """The registry that ships with the package, loaded once."""
    return load_registry()


# ---- which registry entry names a path ----------------------------------------------------------------------------------------------------------

_GLOB = frozenset("*?[{")
RULE_KINDS = ("legacy", "mdc", "scoped", "rule")  # the kinds a rules folder gives, in the order that wins
NAME_KINDS = ("local", "override", "review", "root", "fallback", "nested")  # the kinds a plain name gives, in the order that wins


@dataclass(frozen=True)
class Match:
    kind: str
    base: str  # the folder the file belongs to; "" for the project root
    keys: tuple[str, ...]  # the frontmatter keys the registry names for this kind of file
    variant_of: str | None = None  # a name that differs from a known one only in case: the known path


@dataclass(frozen=True)
class _Name:  # a registry pattern that is a file name: `AGENTS.md`, `.github/copilot-instructions.md`, `**/CLAUDE.md`
    path: str
    kind: str
    nestable: bool  # the registry says tools look for it below the root too (or it sits in a dot folder, which is the tool's own)
    keys: tuple[str, ...]


@dataclass(frozen=True)
class RuleDir:  # a registry pattern that is a folder of rules: `.cursor/rules/**/*.mdc`
    prefix: str
    sub: str
    kind: str
    keys: tuple[str, ...]


@lru_cache(maxsize=4)
def _index(registry: Registry) -> tuple[dict[str, tuple[_Name, ...]], dict[str, tuple[_Name, ...]], tuple[RuleDir, ...]]:
    """The names by file name, the same with the case folded, and the rules folders, from every surface's project patterns."""
    names: dict[str, dict[_Name, None]] = {}
    folded: dict[str, dict[_Name, None]] = {}
    dirs: dict[RuleDir, None] = {}
    for sid in registry.ids():
        for e in registry.surface(sid).get("project", []):
            pattern = e["pattern"]
            deep = pattern.startswith("**/")
            pattern = pattern[3:] if deep else pattern
            segs, keys = pattern.split("/"), tuple(e.get("frontmatter", []))
            glob_at = next((i for i, s in enumerate(segs) if _GLOB & set(s)), None)
            if glob_at is not None:
                glob_match(pattern, "x", case_sensitive=True)  # a bad glob in a registry is a bug in it: it fails here, loudly, not once per file
            if glob_at is None:
                nestable = deep or e["walk"] in ("ancestors", "root-to-cwd", "recursive") or (len(segs) > 1 and pattern.startswith("."))
                n = _Name(pattern, e["kind"], nestable, keys)
                names.setdefault(segs[-1], {})[n] = None
                folded.setdefault(segs[-1].lower(), {})[n] = None
            elif glob_at > 0:
                dirs[RuleDir("/".join(segs[:glob_at]), "/".join(segs[glob_at:]), e["kind"], keys)] = None
    return {k: tuple(v) for k, v in names.items()}, {k: tuple(v) for k, v in folded.items()}, tuple(dirs)


def rule_dirs(registry: Registry) -> tuple[RuleDir, ...]:
    return _index(registry)[2]


def file_names(registry: Registry) -> frozenset[str]:
    """The last segments of the registry's file-name patterns: `AGENTS.md`, `.cursorrules`, `copilot-instructions.md`, ..."""
    return frozenset(_index(registry)[0])


def _pick(hits: list[tuple[str, str, tuple[str, ...], str | None]]) -> Match:
    """One kind for a file that several registry entries name. The entry that fits where the file really is wins: `.agents/AGENTS.md` is the
    antigravity file, not an `AGENTS.md` inside a folder called `.agents`."""
    shortest = min(len(b) for _, b, _, _ in hits)
    hits = [h for h in hits if len(h[1]) == shortest]
    kinds = {k for k, _, _, _ in hits}
    keys = tuple(dict.fromkeys(key for _, _, ks, _ in hits for key in ks))
    for k in RULE_KINDS:
        if k in kinds:
            _, base, _, variant = next(h for h in hits if h[0] == k)
            return Match(k, base, keys, variant)
    kind = next(k for k in NAME_KINDS if k in kinds)
    _, base, _, variant = next(h for h in hits if h[0] == kind)
    return Match("nested" if base and kind in ("root", "fallback") else kind, base, keys, variant)


def classify(rel: str, registry: Registry) -> Match | None:
    """What the registry makes of the repo-relative path `rel`, or None when it is no instruction file. A name that differs from a known one only
    in case is a match too (it is read on Windows and macOS), with `variant_of` set. Raises ValueError for a path the glob matcher cannot take."""
    names, folded, dirs = _index(registry)
    hits: list[tuple[str, str, tuple[str, ...], str | None]] = []
    for n in names.get(posixpath.basename(rel), ()):
        if rel == n.path:
            hits.append((n.kind, "", n.keys, None))
        elif n.nestable and rel.endswith("/" + n.path):
            hits.append((n.kind, rel[: -len(n.path) - 1], n.keys, None))
    g = "/" + rel
    for d in dirs:
        at = g.find("/" + d.prefix + "/")
        if at != -1 and glob_match(d.sub, g[at + len(d.prefix) + 2 :], case_sensitive=True):
            hits.append((d.kind, g[1:at], d.keys, None))
    if hits:
        return _pick(hits)
    low = rel.lower()
    for n in folded.get(posixpath.basename(low), ()):
        p = n.path.lower()
        if low == p:
            hits.append((n.kind, "", n.keys, n.path))
        elif n.nestable and low.endswith("/" + p):
            base = rel[: -len(p) - 1]
            hits.append((n.kind, base, n.keys, f"{base}/{n.path}"))
    return _pick(hits) if hits else None


def under_rules_folder(rel: str, registry: Registry) -> bool:
    """True when `rel` lies below a rules folder of the registry (`.cursor/rules/`, `.clinerules/`, ...), at the root or in a folder, at any depth."""
    g = "/" + rel
    return any(g.find("/" + d.prefix + "/") != -1 for d in rule_dirs(registry))


def known_name(name: str, registry: Registry) -> bool:
    """True when a bare file name is an instruction file wherever it lies: at the root and in a folder. A name a tool is configured with
    (Gemini's `context.fileName`, Codex's fallback names) is usually not one of these."""
    try:
        return classify(name, registry) is not None and classify(f"x/{name}", registry) is not None
    except ValueError:  # a backslash: the glob matcher cannot take it
        return False
