"""Windsurf (Devin Local) resolver (spec 6.1). Read from docs.devin.ai, customizations, on 2026-11-26.

`AGENTS.md`, `AGENTS.local.md` and `AGENT.md` are always on, at the root and in each directory down to the working directory. Rule files in
`.devin/rules/` and in the legacy `.windsurf/rules/` both load (the `.md` files in them), and `trigger` says when. Of the two `global_rules.md`
files only `.devin/global_rules.md` loads when both exist. The docs give no precedence between files, so the order here is only a reading order.
"""

from .. import paths
from ..view import ProjectView
from . import Activation, Collector, ResolveContext, exists, matches_touched, parse_noting, read_noting, read_user, safe_scope, where

NAME = "windsurf"
CHAIN = ("AGENTS.md", "AGENTS.local.md", "AGENT.md")
RULE_DIRS = (".devin/rules/", ".windsurf/rules/")  # the second is the legacy folder; both load
GLOBAL, LEGACY_GLOBAL = ".devin/global_rules.md", ".windsurf/global_rules.md"
TRIGGERS = {"always_on": "always", "glob": "scoped", "model_decision": "on-demand", "manual": "manual"}


def _rule(view: ProjectView, f: str, fm: dict, broken: bool, touched: list[str], platform: str) -> tuple[str, str | None]:
    """(state, reason) of a rule file from its `trigger`. The docs do not say what a missing or unknown trigger does, so the narrowest state is used,
    never `always`: a rule that says nothing is manual, a bad value is manual with a finding, a `glob` rule without usable globs is scoped."""
    if broken:
        return "manual", "frontmatter-broken"  # the finding is the view's
    trigger = fm.get("trigger")
    if trigger is None:
        return "manual", "no-trigger"
    state = TRIGGERS.get(trigger) if isinstance(trigger, str) else None
    if state is None:
        view.add("frontmatter-scope-unusable", f, "warn", "trigger is not always_on, glob, model_decision or manual; treated as manual")
        return "manual", "frontmatter-scope-unusable"
    if state == "scoped":
        scope = safe_scope(view, f, {"globs": fm.get("globs")}, "windsurf-rule")  # a missing or empty `globs` is malformed there too
        if scope is None:
            return "scoped", "frontmatter-scope-unusable"
        return "scoped", "matches-touched" if matches_touched(scope.globs, touched, platform) else None
    return state, None


def resolve(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    out = Collector(NAME)
    w = where(view, ctx)
    devin = paths.home_dir(ctx.env) / ".devin"
    for u in paths.tool_user_files(ctx.env, ctx.platform).get(NAME, []):  # user level first: `~/.devin/global_rules.md`, `~/.devin/rules/*.md`
        f = u.as_posix()
        if u == devin / "global_rules.md":
            out.add(f, "always", reason="user")
        elif u.parent != devin / "rules":  # the rules folder is flat
            out.add(f, "not-loaded", reason="nested-rule")
        elif (text := read_user(view, u)) is not None:
            fm, broken = parse_noting(view, f, text)
            state, reason = _rule(view, f, fm, broken, w.touched, ctx.platform)
            out.add(f, state, reason=reason or "user")

    for d in w.active:
        for n in CHAIN:
            f = f"{d}/{n}" if d else n
            if f in view.files:
                out.add(f, "always")
    if GLOBAL in view.files:
        out.add(GLOBAL, "always")
    if LEGACY_GLOBAL in view.files:
        if exists(view, GLOBAL):  # "when both exist": existence decides, so a winner we cannot read (oversized, a link) still hides the legacy file
            out.add(LEGACY_GLOBAL, "shadowed", reason=f"overridden-by:{GLOBAL}")
        else:
            out.add(LEGACY_GLOBAL, "always")
    for d in RULE_DIRS:
        for f in sorted(view.files):
            if not (f.startswith(d) and f.lower().endswith(".md")):  # only .md files are rules, as in the registry and the spec
                continue
            if "/" in f[len(d) :]:
                out.add(f, "not-loaded", reason="nested-rule")
                continue
            vf = view.files[f]
            state, reason = _rule(view, f, vf.frontmatter, vf.broken, w.touched, ctx.platform)
            out.add(f, state, reason=reason)
    if read_noting(view, ".windsurfrules") is not None:  # legacy
        out.add(".windsurfrules", "always")
    for f in sorted(view.files):  # in a directory the work has not reached: read when it does
        if f.rsplit("/", 1)[-1] in CHAIN and not out.has(f):
            out.add(f, "on-demand")
    return out.items
