"""Cursor resolver (spec 6.1): AGENTS.md, `.cursor/rules/**/*.mdc` by mode, and two legacy files whose loading is unverified.

Precedence is Team -> Project -> User, earlier wins, so activations come most specific first.
"""

import posixpath

from ..view import ProjectView
from . import Activation, Collector, ResolveContext, matches_touched, read_noting, safe_scope, where

NAME = "cursor"
RULES = ".cursor/rules/"


def _mode(view: ProjectView, f: str, touched: list[str], platform: str) -> tuple[str, str | None]:
    """always (`alwaysApply`), scoped (`globs`), on-demand (`description`), else manual. Malformed values never widen."""
    vf = view.files[f]
    fm = vf.frontmatter
    if vf.broken:
        return "manual", "frontmatter-broken"
    always = fm.get("alwaysApply")
    if always is True:
        return "always", None
    if always not in (None, False):  # "true" in quotes, a list: not the boolean
        view.add("frontmatter-scope-unusable", f, "warn", "alwaysApply must be true or false; the rule is not treated as always")
    globs = fm.get("globs")
    if globs not in (None, "", []):  # Cursor writes an empty `globs:` line into rules that only have a description
        scope = safe_scope(view, f, {"globs": globs}, "cursor-rule")
        if scope is None:
            return "scoped", "frontmatter-scope-unusable"
        return "scoped", "matches-touched" if matches_touched(scope.globs, touched, platform) else None
    desc = fm.get("description")
    return ("on-demand", None) if isinstance(desc, str) and desc.strip() else ("manual", None)


def resolve(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    out = Collector(NAME)
    w = where(view, ctx)
    active = set(w.active)
    for f in sorted((f for f in view.files if posixpath.basename(f) == "AGENTS.md"), key=lambda f: (-f.count("/"), f)):
        out.add(f, "always" if posixpath.dirname(f) in active else "on-demand")  # nested: the more specific file wins

    for f in sorted(view.files):
        if not (f.startswith(RULES) or "/" + RULES in f):
            continue
        if f.lower().endswith(".mdc"):
            state, reason = _mode(view, f, w.touched, ctx.platform)
            if state == "always" and not f.startswith(RULES):  # a rules directory below the root must not become global until the probe says so
                state, reason = "on-demand", "unverified"
            out.add(f, state, reason=reason)
        elif f.lower().endswith(".md"):
            out.add(f, "not-loaded", reason="mdc-ignored")
            view.add("mdc-ignored", f, "warn", "Cursor ignores a plain .md in .cursor/rules; the rule needs the .mdc extension")

    # the Cursor CLI reads the root CLAUDE.md (third-party report); .cursorrules is no longer documented and is not a view candidate
    if "CLAUDE.md" in view.files:
        out.add("CLAUDE.md", "always", reason="unverified")
    if read_noting(view, ".cursorrules") is not None:
        out.add(".cursorrules", "always", reason="unverified")
    return out.items
