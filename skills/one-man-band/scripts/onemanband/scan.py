"""scan: the inventory of a project. Discover its instruction files, resolve what every selected surface loads, measure it in est. tokens and
collect the findings. Read-only: the project is never written, and nothing in the result is instruction text (ids, counts, paths and codes)."""

import hashlib
import os
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import discover, frontmatter, markdown, paths, textutil
from .model import Block, Finding, SourceFile
from .redact import redact, redact_spans
from .registry import TIER1, Registry, load_registry
from .safe_io import FileMeta, UnsafePathError, read_instruction
from .settings import USER_LEVELS, load_settings
from .surfaces import LOADING as LOADING_STATES
from .surfaces import RESOLVERS, Activation, ResolveContext
from .view import ProjectView, check_excludes

MODES = ("lossless", "lean")
CLAUDE_MODES = ("claude-md-or-agents-md", "claude-md-and-agents-md", "claude-md")
COST_GATE = 150_000  # est. analysis tokens above which `scan` wants --yes-expensive
FIXTURE_WORDS = frozenset("test tests testing testdata fixture fixtures golden goldens example examples".split())
UNVERIFIED = ("unverified", "frontmatter-broken")  # the reasons an activation carries when what the tool does is a guess or a fail-open

# What the repository shows about the tools in use (spec 6.4): paths relative to the project root; the user's home adds a few more (see
# `detect_surfaces`). A hit pre-selects the surface and the owner confirms. `copilot-instructions-only` is never detected: it is chosen,
# because it needs a mirror.
_COPILOT = (".github/copilot-instructions.md", ".github/instructions")
_PROJECT = {
    "claude-code": (".claude", "CLAUDE.md", "CLAUDE.local.md"), "codex": (".codex",), "copilot-vscode": _COPILOT, "copilot-github": _COPILOT,
    "cursor": (".cursor", ".cursorrules"), "gemini-cli": (".gemini", "GEMINI.md"), "antigravity": (".agents", ".agent"),
    "windsurf": (".windsurf", ".devin", ".windsurfrules"), "zed": (".zed", ".rules"), "cline": (".clinerules", ".cline"),
    "opencode": (".opencode", "opencode.json"), "kiro": (".kiro",), "junie": (".junie",), "roo": (".roo", ".roorules"), "kilo": (".kilocode",),
    "aider": (".aider.conf.yml",), "continue": (".continue",), "goose": (".goosehints",), "warp": ("WARP.md",), "droid": (".factory",),
    "augment": (".augment",), "qwen-code": (".qwen", "QWEN.md"),
}


@dataclass(frozen=True)
class SurfaceMetrics:
    """Est. tokens (`ceil(chars / 4)`) a surface loads at the project root with nothing touched. `always`: files read at the start of every
    session. `scoped`: files read when a matching file is touched. `on_demand_index`: what the surface keeps in view to find on-demand rules
    (their descriptions). `duplicate`: tokens loaded more than once, inside `always`. `files`: files the surface can read."""

    always: int
    scoped: int
    on_demand_index: int
    duplicate: int
    files: int


@dataclass
class Inventory:
    root: Path
    files: list[SourceFile]
    activations: dict[str, list[Activation]]
    metrics: dict[str, SurfaceMetrics]
    findings: list[Finding]
    surfaces_detected: list[str]
    surfaces_selected: list[str]
    blocks_total: int
    est_tokens_total: int
    # not in the Task 9 brief, all defaulted: what a later task needs to know about the run
    tokens: dict[str, int] = field(default_factory=dict)  # est. tokens of every file some surface reads, imports included
    skipped: list[tuple[str, str]] = field(default_factory=list)
    case_variants: list[tuple[str, str]] = field(default_factory=list)
    links: list[tuple[str, str]] = field(default_factory=list)
    options: dict = field(default_factory=dict)


def project_root(start: Path) -> Path:
    """The git root of `start` (the nearest folder that holds `.git`, a folder or a file), else `start` itself."""
    start = Path(os.path.abspath(start))
    return next((d for d in (start, *start.parents) if (d / ".git").exists()), start)


def detect_surfaces(root: Path, env: Mapping[str, str], registry: Registry) -> list[str]:
    home = paths.home_dir(env)
    user = {
        "claude-code": Path(env.get("CLAUDE_CONFIG_DIR") or home / ".claude"), "codex": Path(env.get("CODEX_HOME") or home / ".codex"),
        "copilot-cli": Path(env.get("COPILOT_HOME") or home / ".copilot"), "cursor": home / ".cursor", "gemini-cli": home / ".gemini",
        "windsurf": home / ".devin", "cline": home / ".cline",
    }
    return [
        sid for sid in registry.ids()
        if any((Path(root) / m).exists() for m in _PROJECT.get(sid, ())) or (sid in user and user[sid].is_dir())
    ]


# ------------------------------------------------------------------------------------------------------------------------------ text findings


def _lines(lines: Sequence[int]) -> str:
    return ", ".join(map(str, lines[:10])) + (", ..." if len(lines) > 10 else "")


def text_findings(path: str, text: str) -> list[Finding]:
    """Hidden Unicode and secrets in one file: the rule and the places, never the characters or the value. One pass over the text, and a
    bisection per hit for its line, so a file made of hits costs no more than any other."""
    newlines: list[int] = []
    i = text.find("\n")
    while i != -1:
        newlines.append(i)
        i = text.find("\n", i + 1)

    def line_of(offset: int) -> int:
        return bisect_right(newlines, offset - 1) + 1  # the number of newlines before `offset`, plus one

    out: list[Finding] = []
    if hidden := textutil.hidden_unicode(text):
        lines = sorted({line_of(i) for i, _ in hidden})
        names = sorted({n for _, n in hidden})
        detail = f"{len(hidden)} hidden character(s) on line(s) {_lines(lines)}: {', '.join(names[:5])}"
        out.append(Finding("hidden-unicode", path, lines[0], "warn", detail))
    found: dict[str, list[int]] = {}
    for start, _, rule in redact_spans(text):  # a match that spans lines starts on one
        found.setdefault(rule, []).append(line_of(start))
    for rule in sorted(found):
        at = found[rule]
        detail = f"{len(at)} secret(s) found by the {rule} rule on line(s) {_lines(at)}; the value is not shown"
        out.append(Finding(f"secret:{rule}", path, at[0], "fail", detail))
    return out


def _fixture_like(path: str) -> bool:
    return any(t in FIXTURE_WORDS for seg in path.split("/")[:-1] for t in seg.lower().replace("-", "_").replace(".", "_").split("_"))


def aggregate(findings: Iterable[Finding]) -> list[Finding]:
    """One finding per (code, path), whatever the number of resolvers or walks that saw it. The first one stays; a later one that says something
    different (another surface, say) adds its detail to it."""
    at: dict[tuple[str, str], int] = {}
    out: list[Finding] = []
    for f in findings:
        k = (f.code, f.path)
        if k not in at:
            at[k] = len(out)
            out.append(f)
        elif f.detail not in out[at[k]].detail:
            out[at[k]] = replace(out[at[k]], detail=f"{out[at[k]].detail} | {f.detail}"[:600])
    return out


# --------------------------------------------------------------------------------------------------------------------------------------- metrics


def _description(fm: dict) -> str:
    d = fm.get("description")
    return d if isinstance(d, str) else ""


def surface_metrics(
    acts: Sequence[Activation],
    text_of: Callable[[str], str | None],
    blocks_of: Callable[[str], Sequence[Block]],
    description_of: Callable[[str], str],
) -> SurfaceMetrics:
    """The est. tokens one surface loads. A copy the tool de-duplicates (`dup_of`) is read once and costs nothing here. A file loaded a second
    time (an import plus a native load) or a whole-file copy is a duplicate, as is a block equal (after normalising) to one loaded before."""
    always = scoped = index = dup = 0
    reads: set[str] = set()
    seen_files: set[str] = set()
    seen_blocks: set[str] = set()
    for a in acts:
        if a.dup_of:
            continue
        text = text_of(a.file)
        n = textutil.est_tokens(text) if text is not None else 0
        if a.state in LOADING_STATES:
            reads.add(a.file)
        if a.state == "scoped":
            scoped += n
        elif a.state == "on-demand":
            index += textutil.est_tokens(description_of(a.file))
        elif a.state == "always":
            always += n
            if text is None:
                continue
            digest = hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8", "replace")).hexdigest()
            if digest in seen_files:
                dup += n
                continue
            seen_files.add(digest)
            for b in blocks_of(a.file):
                key = textutil.normalize(b.text)
                if not key:
                    continue
                if key in seen_blocks:
                    dup += textutil.est_tokens(b.text)
                else:
                    seen_blocks.add(key)
    return SurfaceMetrics(always, scoped, index, min(dup, always), len(reads))


# ------------------------------------------------------------------------------------------------------------------------------------------ scan


def _read_outside(path: Path) -> tuple[str, FileMeta] | Finding | None:
    """A user or managed file, read with the project reader's caps and link check (its own folder is the root). A Finding says why not."""
    try:
        return read_instruction(path, root=path.parent)
    except UnsafePathError:
        return Finding("link", path.as_posix(), None, "warn", "symlink or junction, never followed")
    except OSError:
        return Finding("unreadable", path.as_posix(), None, "warn", "exists but is not a readable file")


def scan(
    root: Path,
    *,
    surfaces: list[str] | None,
    mode: str,
    keep_scoped: bool,
    user_level: str,
    excludes: list[str],
    claude_mode: str,
    env: Mapping,
    platform: str,
    home: Path | None = None,
    registry: Registry | None = None,
) -> Inventory:
    """`surfaces` None means auto: the surfaces the repository and the home show, else the Tier 1 surfaces that need no mirror. `user_level` is
    narrowed by the policy and the config (a policy value is an upper bound). `home` is for tests only: it bounds the upward search for a
    CLAUDE.md. The production scan leaves it out, so the search runs to the root of the file system."""
    root = Path(os.path.abspath(root))
    registry = registry or load_registry()
    for name, value, allowed in (("mode", mode, MODES), ("claude mode", claude_mode, CLAUDE_MODES), ("user level", user_level, USER_LEVELS)):
        if value not in allowed:
            raise ValueError(f"unknown {name} {value!r}; use one of: {', '.join(allowed)}")
    check_excludes(excludes)
    settings = load_settings(env, platform)
    level = min(user_level, settings.user_level, key=USER_LEVELS.index)
    if surfaces and (unknown := [s for s in surfaces if s not in registry.ids()]):
        raise ValueError(f"unknown surface {unknown[0]!r}")
    detected = detect_surfaces(root, env, registry)
    chosen = list(dict.fromkeys(surfaces)) if surfaces else detected or [s for s in TIER1 if s != "copilot-instructions-only"]
    denied = [s for s in chosen if s in settings.deny_surfaces]
    selected = [s for s in chosen if s not in denied]

    disc = discover.walk(root, excludes=excludes, registry=registry)
    base = ProjectView.from_disk(root, home=home, excludes=excludes)
    ctx = ResolveContext(cwd=root, claude_mode=claude_mode, env=env, platform=platform)  # type: ignore[arg-type]
    activations: dict[str, list[Activation]] = {}
    raw: list[Finding] = [*disc.findings]
    for sid in selected:
        view = base.fresh()  # a view for each resolver: what one adds is not seen by the next, and a run can never double a finding
        activations[sid] = RESOLVERS[sid](view, ctx)
        raw += view.findings

    outside = lambda p: Path(p).is_absolute()  # noqa: E731  (user and managed files are named by their absolute path)
    if level == "off":
        activations = {s: [replace(a, order=i) for i, a in enumerate(x for x in acts if not outside(x.file))] for s, acts in activations.items()}
        raw = [f for f in raw if not outside(f.path)]

    files = list(disc.files)
    texts = dict(disc.texts)
    managed = paths.managed_claude_md(platform).as_posix()
    user_paths = sorted({a.file for acts in activations.values() for a in acts if outside(a.file)})
    outside_text: dict[str, str | None] = {}
    for p in user_paths:
        got = _read_outside(Path(p))
        if isinstance(got, Finding):
            raw.append(got)
            outside_text[p] = None
            continue
        outside_text[p] = None if got is None else got[0]
        if level == "analyze" and got is not None:
            text, meta = got
            try:
                fm, body, start, broken = frontmatter.parse(text) if p.lower().endswith((".md", ".mdc")) else ({}, text, 1, False)
            except frontmatter.FrontmatterError:
                fm, body, start, broken = {}, text, 1, True
            fid = f"F{len(files) + 1}"
            scope, found = discover.scope_for(p, discover.Match("user", "", ()), fm, broken)
            raw += found
            files.append(SourceFile(fid, p, "managed" if p == managed else "user", scope, fm, broken, meta, "managed" if p == managed else "user",
                                    markdown.segment(fid, body, first_line=start)))
            texts[p] = text
        elif got is None:
            raw.append(Finding("oversized", p, None, "warn", "over 1 MiB, or a line over 100,000 characters: skipped"))

    by_path = {f.path: f for f in files}
    cache: dict[str, str | None] = {}

    def text_of(p: str) -> str | None:
        if p not in cache:
            cache[p] = outside_text.get(p) if outside(p) else base.read(p)
        return cache[p]

    def blocks_of(p: str) -> Sequence[Block]:
        if p in by_path:
            return by_path[p].blocks
        text = text_of(p)
        if text is None:
            return []
        try:
            body, start = frontmatter.parse(text)[1:3] if p.lower().endswith((".md", ".mdc")) else (text, 1)
        except frontmatter.FrontmatterError:
            body, start = text, 1
        return markdown.segment("X", body, first_line=start)

    def description_of(p: str) -> str:
        if p in by_path:
            return _description(by_path[p].frontmatter)
        if p in base.files:
            return _description(base.files[p].frontmatter)
        try:  # a user file in report mode: not a source, but its description is part of what the surface keeps in view
            return _description(frontmatter.parse(text_of(p) or "")[0])
        except frontmatter.FrontmatterError:
            return ""

    metrics = {sid: surface_metrics(acts, text_of, blocks_of, description_of) for sid, acts in activations.items()}
    tokens = {p: textutil.est_tokens(t) for p in sorted({a.file for acts in activations.values() for a in acts}) if (t := text_of(p)) is not None}

    for f in files:
        raw += text_findings(f.path, texts[f.path])
        if f.trust == "project" and f.kind == "legacy":
            raw.append(Finding("legacy-file", f.path, None, "info", "a legacy instruction file format"))
        if f.trust == "project" and _fixture_like(f.path):
            raw.append(Finding("fixture-like", f.path, None, "warn", "an instruction file under a test, fixture, golden or example folder"))
    for sid, acts in activations.items():
        raw += [Finding(f"shadowed:{sid}", a.file, None, "warn", f"not read by {sid}: {a.reason}") for a in acts if a.state == "shadowed"]

    # the target of an import is whatever follows an `@` in the file, so the details of the import findings are redacted like the batches are
    # (the others hold paths only, which a redaction rule for long tokens would mistake for secrets)
    findings = sorted(
        (replace(f, detail=redact(f.detail)[0]) if f.code.startswith("import-") else f for f in aggregate(raw)), key=lambda f: (f.path, f.code)
    )
    options = {
        "mode": mode, "keep_scoped": keep_scoped, "user_level": level, "claude_mode": claude_mode,
        "excludes": list(excludes), "denied_by_policy": denied,
    }
    return Inventory(
        root, files, activations, metrics, findings, detected, selected, sum(len(f.blocks) for f in files),
        sum(textutil.est_tokens(texts[f.path]) for f in files), tokens, disc.skipped, disc.case_variants, disc.links, options,
    )


# ------------------------------------------------------------------------------------------------------------------------------------ reports


def analysis_tokens(inv: Inventory) -> int:
    """What the analysis will cost the invoking model, in est. tokens: it reads the batches, writes the rules and plans, and reads them again."""
    return 4 * inv.est_tokens_total + 6000


def inventory_json(inv: Inventory) -> dict:
    """The inventory as JSON-able data, with no instruction text: ids, paths, hashes, counts, codes and block positions."""
    return {
        "schema": 1,
        "root": inv.root.as_posix(),
        "options": inv.options,
        "surfaces_detected": inv.surfaces_detected,
        "surfaces_selected": inv.surfaces_selected,
        "blocks_total": inv.blocks_total,
        "est_tokens_total": inv.est_tokens_total,
        "files": [
            {
                "id": f.id, "path": f.path, "kind": f.kind, "trust": f.trust, "scope": sorted(f.scope.globs), "scope_usable": bool(f.scope.globs),
                "sha256": f.meta.sha256, "bytes": f.meta.bytes, "eol": f.meta.eol, "bom": f.meta.bom, "frontmatter_broken": f.frontmatter_broken,
                "blocks": [{"id": b.id, "type": b.type, "start": b.start, "end": b.end} for b in f.blocks],
                "imports": [{"target": redact(e.target)[0][:200], "status": e.status} for e in f.imports],
            }
            for f in inv.files
        ],
        "activations": {
            sid: [{"file": a.file, "state": a.state, "via": a.via, "order": a.order, "dup_of": a.dup_of, "reason": a.reason} for a in acts]
            for sid, acts in inv.activations.items()
        },
        "metrics": {sid: {"always": m.always, "scoped": m.scoped, "on_demand_index": m.on_demand_index, "duplicate": m.duplicate, "files": m.files}
                    for sid, m in inv.metrics.items()},
        "findings": [{"code": f.code, "path": f.path, "line": f.line, "severity": f.severity, "detail": f.detail} for f in inv.findings],
        "tokens": inv.tokens,
        "skipped": [list(s) for s in inv.skipped],
        "case_variants": [list(c) for c in inv.case_variants],
        "links": [list(x) for x in inv.links],
    }


def _notes(inv: Inventory, sid: str) -> str:
    acts = inv.activations[sid]
    notes: list[str] = []
    shadowed = [a for a in acts if a.state == "shadowed"]
    if shadowed:
        winner = {a.reason.split(":", 1)[1] for a in shadowed if a.reason and a.reason.startswith("first-match:")}
        notes.append(f"first match is {winner.pop()}: shadows {len(shadowed)}" if len(winner) == 1 else f"{len(shadowed)} shadowed")
    if suppressed := [a for a in acts if a.reason == "claude-md-present"]:
        notes.append(f"{suppressed[0].file} skipped: a CLAUDE.md is present")
    if twice := {a.file for a in acts if a.reason == "double-load"}:
        notes.append(f"{len(twice)} file(s) loaded twice")
    big = max((a for a in acts if a.via and a.state == "always"), key=lambda a: inv.tokens.get(a.file, 0), default=None)
    if big and inv.tokens.get(big.file, 0) >= 1000:
        notes.append(f"imports {big.file} ({inv.tokens[big.file]:,} est.)")
    if unverified := [a for a in acts if a.reason in UNVERIFIED]:
        notes.append(f"{len(unverified)} unverified")
    return "; ".join(notes[:2])


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def card(inv: Inventory, *, batches: int | None = None) -> str:
    """The summary card (spec 9) as text: counts, paths and codes only. ASCII, so any console prints it."""
    secrets = len({(f.code, f.path) for f in inv.findings if f.code.startswith("secret:")})
    shadowed = len({a.file for acts in inv.activations.values() for a in acts if a.state == "shadowed"})
    denied = inv.options.get("denied_by_policy")
    out = [
        f"Sound check... {_count(len(inv.files), 'instruction file')}, {_count(len(inv.surfaces_selected), 'surface')} in use, "
        f"{shadowed} shadowed, {_count(secrets, 'secret')}.",
        f"Surfaces: {', '.join(inv.surfaces_selected) or 'none'}" + (f" (policy denied: {', '.join(denied)})" if denied else ""),
        "",
        f"{'Surface':<26}{'Always-on':>14}  {'Duplicates':>10}  Notes",
    ]
    for sid in inv.surfaces_selected:
        m = inv.metrics[sid]
        share = f"{round(100 * m.duplicate / m.always)}%" if m.always else "-"
        out.append(f"{sid:<26}{m.always:>9,} est.  {share:>10}  {_notes(inv, sid)}".rstrip())
    skipped = Counter(why for _, why in inv.skipped)
    if skipped:
        out.append("Skipped: " + ", ".join(f"{why} {n}" for why, n in sorted(skipped.items())))
    by = Counter(f.severity for f in inv.findings)
    more = " (details: inventory.json, or --json)" if inv.findings else ""
    out.append(f"Findings: {by['fail']} fail, {by['warn']} warn, {by['info']} info{more}")
    shown = [f for f in inv.findings if f.severity != "info"]
    for f in shown[:8]:
        out.append(f"  [{f.severity}] {f.path}{f':{f.line}' if f.line else ''} {f.code}")
    if len(shown) > 8:
        out.append(f"  ... and {len(shown) - 8} more")
    scoped_only = {a.file for acts in inv.activations.values() for a in acts if a.state == "scoped"} - {
        a.file for acts in inv.activations.values() for a in acts if a.state == "always"
    }
    inlined = sum(inv.tokens.get(f, 0) for f in scoped_only)
    biggest = max((m.always for m in inv.metrics.values()), default=0)
    if inlined and inlined > biggest and not inv.options.get("keep_scoped"):
        out.append(f"Scoped rules would cost {inlined:,} est. tokens always-on if inlined, more than the largest load today: consider --keep-scoped.")
    est = analysis_tokens(inv)
    worst = max(inv.metrics.items(), key=lambda kv: kv[1].duplicate, default=None)
    line = f"Analysis ~ {est:,} est. tokens" + (f" in {batches} batch(es)." if batches is not None else ".")
    if worst and worst[1].duplicate:
        line += f" Pays back after ~{-(-est // worst[1].duplicate)} sessions of {worst[0]} (the surface that loads the most twice)."
    else:
        line += " Nothing is loaded twice, so there is little to win from duplicates."
    out.append(line)
    return "\n".join(out)
