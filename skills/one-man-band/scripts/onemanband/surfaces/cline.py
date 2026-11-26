"""Cline resolver (spec 6.1): `.clinerules/`, `.cline/rules/`, `AGENTS.md`, the auto-detected `.cursorrules` and `.windsurfrules`, then global rules.

Workspace rules win over global ones, so they come first. A rule without frontmatter is always active; `paths` (a list of globs) makes it scoped
and `paths: []` never activates it (docs.cline.bot, Conditional Rules). From Cline's source (cline/cline, read 2026-11-26), not its docs:
only files directly inside a rules directory are rules, `disabled: true` (or `enabled: false`) switches a rule off, and a single `.clinerules`
file is still read.
"""

from .. import paths
from ..view import ProjectView
from . import Activation, Collector, ResolveContext, is_dir, matches_touched, parse_noting, read_noting, read_user, safe_scope, where

NAME = "cline"
RULE_DIRS = (".clinerules/", ".cline/rules/")
LEGACY = (".cursorrules", ".windsurfrules")  # other tools' files, detected automatically


def _state(view: ProjectView, f: str, fm: dict, broken: bool, touched: list[str], platform: str) -> tuple[str, str | None]:
    """(state, reason) of a rule: always, scoped by `paths`, or not-loaded when it is switched off. A malformed `paths` is never widened."""
    if broken:
        # Cline "fails open" on frontmatter it cannot parse: the rule is active and its raw content, frontmatter included, is read (docs, Conditional
        # Rules). So this malformed file is `always`. That is what Cline loads, not a widening on our side, and it is the one such case: the view has
        # already reported the `frontmatter-broken` finding.
        return "always", "frontmatter-broken"
    # `disabled` is the flag Cline's own rule toggle writes and `enabled` the older one; both come from the source, not the docs. `enabled` only
    # narrows: `enabled: false` switches a rule off whatever `disabled` says. A flag that is not a boolean is no switch to rely on: manual, never on.
    unsure = [k for k in ("disabled", "enabled") if k in fm and not isinstance(fm[k], bool)]
    for k in unsure:
        view.add("frontmatter-scope-unusable", f, "warn", f"{k} not a boolean")
    if fm.get("disabled") is True or fm.get("enabled") is False:
        return "not-loaded", "disabled"
    if unsure:
        return "manual", "frontmatter-scope-unusable"
    if "paths" not in fm:
        return "always", None
    value = fm["paths"]
    if value == []:
        return "not-loaded", "paths-empty"  # documented: it never activates, a way to switch a rule off
    if not isinstance(value, list):  # Cline wants a list; `safe_scope` would also take a string, so that case is ruled out here
        view.add("frontmatter-scope-unusable", f, "warn", "paths must be a list of globs; treated as scoped, never widened")
        return "scoped", "frontmatter-scope-unusable"
    scope = safe_scope(view, f, {"paths": value}, "cline-rule")
    if scope is None:
        return "scoped", "frontmatter-scope-unusable"
    return "scoped", "matches-touched" if matches_touched(scope.globs, touched, platform) else None


def resolve(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    out = Collector(NAME)
    w = where(view, ctx)
    for d in RULE_DIRS:
        for f in sorted(view.files):
            if not (f.startswith(d) and f.lower().endswith(".md")):
                continue
            if "/" in f[len(d) :]:  # workflows/, hooks/ and skills/ sit under .clinerules too; none of them is a rule
                out.add(f, "not-loaded", reason="nested-rule")
                continue
            vf = view.files[f]
            state, reason = _state(view, f, vf.frontmatter, vf.broken, w.touched, ctx.platform)
            out.add(f, state, reason=reason)
    if not is_dir(view, ".clinerules") and read_noting(view, ".clinerules") is not None:  # the single legacy file, never a directory
        out.add(".clinerules", "always", reason="unverified")
    if "AGENTS.md" in view.files:
        out.add("AGENTS.md", "always")
    for n in LEGACY:
        if read_noting(view, n) is not None:
            out.add(n, "always")

    # shortcut: a nested global rule is reported like a direct one (user files are report-only in v1), unlike workspace ones; upgrade when merged
    home = paths.home_dir(ctx.env)
    for u in paths.tool_user_files(ctx.env, ctx.platform).get(NAME, []):
        f = u.as_posix()
        if u == home / ".agents" / "AGENTS.md":
            out.add(f, "always", reason="user")
        elif (text := read_user(view, u)) is not None:
            fm, broken = parse_noting(view, f, text)
            state, reason = _state(view, f, fm, broken, w.touched, ctx.platform)
            out.add(f, state, reason=reason or "user")
    return out.items
