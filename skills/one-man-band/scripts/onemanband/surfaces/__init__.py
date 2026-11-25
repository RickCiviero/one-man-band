"""Resolvers: which files a surface loads, when, and in which order. Types shared by every resolver live here."""

import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from ..scope import Scope, _split_commas, scope_of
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


from . import claude_code, codex  # noqa: E402  (after the types they import)

RESOLVERS: dict[str, Resolver] = {"claude-code": claude_code.resolve, "codex": codex.resolve}
