"""The generic resolver, for every surface without one of its own: OpenCode, Amp, Kiro, Junie and all of Tier 3.

It is driven by the registry's `pattern`, `walk` and `activation` (and by `kind` for one thing: `fallback`). Nothing it resolves is verified,
so every activation it returns carries the reason `unverified`.

- A pattern without glob characters is a file name. It is looked up at the root, or for `root-to-cwd` and `ancestors` in each directory from the
  root down to the working directory (and on the way to touched files); the same name anywhere else is `on-demand`. A name that is not Markdown
  (`.goosehints`) is not in the view, so it is read by name: a link, an oversized or an unreadable one gives a finding and no activation.
- A glob is matched against the view's files from the root, whatever the walk.
- `first-match` entries are alternatives in registry order: the first one found loads and the others are `shadowed`.
- A `fallback` entry is `shadowed` in a directory where another entry matched (OpenCode and Amp read CLAUDE.md only where there is no AGENTS.md).
- Not read: `user` and `managed` entries, imports and frontmatter. Those surfaces get more than this only from a resolver of their own.
"""

from functools import lru_cache
from posixpath import dirname

from ..registry import TIER3, Registry, load_registry
from ..scope import glob_match
from ..view import ProjectView, is_candidate
from . import Activation, Collector, ResolveContext, read_noting, where

IDS = ("opencode", "amp", "kiro", "junie", *TIER3)  # Tier 2 without a resolver of its own, and Tier 3


@lru_cache(maxsize=1)
def _shipped() -> Registry:
    return load_registry()


def _found(view: ProjectView, f: str) -> bool:
    return f in view.files or (not is_candidate(f) and read_noting(view, f) is not None)


def resolve(view: ProjectView, ctx: ResolveContext, *, surface: str, registry: Registry | None = None) -> list[Activation]:
    """`registry` is for tests; the shipped one is used otherwise."""
    entries = (registry or _shipped()).surface(surface).get("project", [])
    out = Collector(surface)
    w = where(view, ctx)
    case = not ctx.platform.startswith(("win", "darwin"))
    hits: list[tuple[str, str, str, str]] = []  # file, state, kind, walk
    seen: set[str] = set()
    for e in entries:
        pattern, walk = e["pattern"], e["walk"]
        chain = walk in ("root-to-cwd", "ancestors")
        if any(c in pattern for c in "*?[{"):
            found = [(f, e["activation"]) for f in sorted(view.files) if glob_match(pattern, f, case_sensitive=case)]
        else:
            names = [f"{d}/{pattern}" if d else pattern for d in (w.active if chain else [""])]
            found = [(f, e["activation"]) for f in names if _found(view, f)]
            if chain:
                found += [(f, "on-demand") for f in sorted(view.files) if f.endswith("/" + pattern) and f not in names]
        for f, state in found:
            if f not in seen:
                seen.add(f)
                hits.append((f, state, e["kind"], walk))
    primary = {dirname(f) for f, _, kind, _ in hits if kind != "fallback"}
    won = False
    for f, state, kind, walk in hits:
        if walk == "first-match":
            if won:
                state = "shadowed"
            won = True
        elif kind == "fallback" and dirname(f) in primary:
            state = "shadowed"
        out.add(f, state, reason="unverified")
    return out.items
