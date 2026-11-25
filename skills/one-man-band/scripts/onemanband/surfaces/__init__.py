"""Resolvers: which files a surface loads, when, and in which order. Types shared by every resolver live here."""

import posixpath
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from .. import imports
from ..scope import Scope, _split_commas, glob_match, scope_of
from ..view import ProjectView


@dataclass(frozen=True)
class Activation:
    file: str  # repo-relative, or absolute for user and managed files
    surface: str
    state: str  # always | scoped | on-demand | manual | shadowed | not-loaded
    via: str | None = None  # the importing file
    order: int = 0
    dup_of: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ResolveContext:
    cwd: Path
    touched: tuple[Path, ...] = ()
    claude_mode: Literal["claude-md-or-agents-md", "claude-md-and-agents-md", "claude-md"] = "claude-md-or-agents-md"
    codex_fallbacks: tuple[str, ...] = ()
    codex_max_bytes: int = 32768
    env: Mapping = field(default_factory=dict)
    platform: str = sys.platform


Resolver = Callable[[ProjectView, ResolveContext], list[Activation]]


class Collector:
    """Builds the activation list and numbers it in load order."""

    def __init__(self, surface: str) -> None:
        self.surface, self.items = surface, []

    def add(self, file: str, state: str, *, via: str | None = None, dup_of: str | None = None, reason: str | None = None) -> None:
        self.items.append(Activation(file, self.surface, state, via, len(self.items), dup_of, reason))


def safe_scope(view: ProjectView, path: str, fm: dict, kind: str) -> Scope | None:
    """scope_of, but a malformed value (wrong type, empty, dot-only, bad glob) records a finding and returns None, never ROOT."""
    try:
        if fm.get("alwaysApply") is not True:
            for key in ("applyTo", "globs", "paths"):
                if key not in fm:
                    continue
                v = fm[key]
                items = [v] if isinstance(v, str) else v
                if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
                    raise TypeError(key)
                parts = [p for i in items for p in _split_commas(i)]
                if not parts or any(not p.strip("./ ") for p in parts):
                    raise ValueError(key)
        return scope_of(path, fm, kind)
    except (ValueError, TypeError):
        view.add("frontmatter-scope-unusable", path, "warn", "scope in the frontmatter is malformed; treated as scoped, never widened")
        return None


@dataclass(frozen=True)
class Where:
    cwd_dirs: list[str]  # repo-relative directories from the root down to the working directory; "" is the root
    touched: list[str]  # repo-relative paths of the touched files that lie inside the root
    active: list[str]  # cwd_dirs plus the directories on the way to each touched file, root first, no repeats


def dirs_to(rel_dir: str) -> list[str]:
    parts = [] if rel_dir in ("", ".") else rel_dir.split("/")
    return ["/".join(parts[:i]) for i in range(len(parts) + 1)]


def where(view: ProjectView, ctx: ResolveContext) -> Where:
    """Working directory and touched files relative to the root. A `cwd` outside the root raises ValueError, as for Codex."""
    root = view.root.resolve()
    cwd_dirs = dirs_to(posixpath.normpath(ctx.cwd.resolve().relative_to(root).as_posix()))
    touched: list[str] = []
    for p in ctx.touched:
        p = Path(p) if Path(p).is_absolute() else view.root / p
        try:
            touched.append(posixpath.normpath(p.resolve().relative_to(root).as_posix()))
        except ValueError:
            continue  # outside the project: no instruction file of this project depends on it
    active = list(cwd_dirs)
    for t in touched:
        active += [d for d in dirs_to(posixpath.dirname(t)) if d not in active]
    return Where(cwd_dirs, touched, active)


def matches_touched(globs: Iterable[str], touched: list[str], platform: str) -> bool:
    case = not platform.startswith(("win", "darwin"))
    for g in globs:
        for t in touched:
            try:
                if glob_match(g, t, case_sensitive=case):
                    return True
            except ValueError:
                pass  # safe_scope vetted the globs; a path that cannot be matched is simply no match
    return False


def expand_imports(view: ProjectView, out: Collector, src: str, state: str, dialect: str, loaded: set[str]) -> list[str]:
    """Follow the `@` imports of `src` for a dialect other than Claude's: each target loads once, in its parent's state, via the parent.

    Returns every readable target (repeats included), so a caller can add up what was inlined.
    """
    text = view.read(src)
    if text is None:
        return []
    got: list[str] = []
    for e in imports.resolve(src, text, dialect=dialect, root=view.root, read=view.read):
        if e.status == "ok":
            got.append(e.target)
            if e.target not in loaded:
                loaded.add(e.target)
                out.add(e.target, state, via=e.src)
        elif e.status == "too-deep":
            view.add("import-too-deep", e.src, "warn", f"{e.target} is {e.depth} hops deep; the import is not followed")
            if e.target not in loaded:
                out.add(e.target, "not-loaded", via=e.src, reason="import-too-deep")
        elif e.status == "cycle":
            view.add("import-cycle", e.src, "warn", f"import of {e.target} closes a cycle")
        elif e.status == "home":
            view.add("import-home", e.src, "warn", "import from the home directory is not followed")
        elif e.status in ("outside-root", "absolute"):
            view.add("import-outside-root", e.src, "warn", f"import {e.target} points outside the project and is never read")
    return got


from . import antigravity, claude_code, codex, copilot, cursor, gemini  # noqa: E402  (after the types they import)

RESOLVERS: dict[str, Resolver] = {
    "claude-code": claude_code.resolve,
    "codex": codex.resolve,
    "copilot-vscode": copilot.resolve_vscode,
    "copilot-cli": copilot.resolve_cli,
    "copilot-github": copilot.resolve_github,
    "copilot-instructions-only": copilot.resolve_instructions_only,
    "cursor": cursor.resolve,
    "gemini-cli": gemini.resolve,
    "antigravity": antigravity.resolve,
}
