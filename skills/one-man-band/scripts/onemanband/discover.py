"""Discovery: the instruction files of a project, found by the registry's names. Read-only, contained, never through a link.

Nothing is skipped in silence. A skip is listed with its reason in `skipped`, and wherever something is wrong with a file there is a finding too.
`kind` is the registry's kind for the file's place: `rule`, `mdc`, `scoped` and `legacy` come from a rules folder (`.cursor/rules/`), the rest
(`root`, `local`, `override`, `review`, `fallback`) from a plain name, and a plain name found below the root is `nested`.
"""

import os
import posixpath
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import frontmatter, imports, markdown
from .imports import ImportEdge
from .model import Finding, SourceFile
from .registry import Registry
from .safe_io import FileMeta, UnsafePathError, has_link_below, read_instruction, walk_tree
from .scope import Scope, glob_match
from .surfaces import safe_scope
from .view import DEFAULT_EXCLUDES, VENDORED, check_excludes, excluded, gitmodule_paths

_GLOB = frozenset("*?[{")
RULE_KINDS = ("legacy", "mdc", "scoped", "rule")  # the kinds a rules folder gives, in the order that wins
NAME_KINDS = ("local", "override", "review", "root", "fallback", "nested")  # the kinds a plain name gives, in the order that wins
UNINTERPRETED = ("inclusion", "fileMatchPattern")  # how Kiro scopes a steering file: a key `scope_of` does not read
UNUSABLE = Scope(frozenset())  # a scope no path is in: where the scope cannot be read, the file is never taken for a root file


@dataclass
class DiscoveryResult:
    files: list[SourceFile] = field(default_factory=list)
    # (path, reason): excluded, submodule, vendored, link-outside, link-inside, oversized, unreadable, too-many
    skipped: list[tuple[str, str]] = field(default_factory=list)
    case_variants: list[tuple[str, str]] = field(default_factory=list)  # (the known name, the name found) when they differ only in case
    links: list[tuple[str, str]] = field(default_factory=list)  # (path, outside | inside): a symlink or junction, never followed
    findings: list[Finding] = field(default_factory=list)  # what the walk saw: links, oversized, unreadable, case variants, unscanned names, ...
    texts: dict[str, str] = field(default_factory=dict)  # path -> the text of every file in `files`, for the checks that need all of it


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
class _Dir:  # a registry pattern that is a folder of rules: `.cursor/rules/**/*.mdc`
    prefix: str
    sub: str
    kind: str
    keys: tuple[str, ...]


@lru_cache(maxsize=4)
def _index(registry: Registry) -> tuple[dict[str, tuple[_Name, ...]], dict[str, tuple[_Name, ...]], tuple[_Dir, ...]]:
    """The names by file name, the same with the case folded, and the rules folders, from every surface's project patterns."""
    names: dict[str, dict[_Name, None]] = {}
    folded: dict[str, dict[_Name, None]] = {}
    dirs: dict[_Dir, None] = {}
    for sid in registry.ids():
        for e in registry.surface(sid).get("project", []):
            pattern = e["pattern"]
            deep = pattern.startswith("**/")
            pattern = pattern[3:] if deep else pattern
            segs, keys = pattern.split("/"), tuple(e.get("frontmatter", []))
            glob_at = next((i for i, s in enumerate(segs) if _GLOB & set(s)), None)
            if glob_at is None:
                nestable = deep or e["walk"] in ("ancestors", "root-to-cwd", "recursive") or (len(segs) > 1 and pattern.startswith("."))
                n = _Name(pattern, e["kind"], nestable, keys)
                names.setdefault(segs[-1], {})[n] = None
                folded.setdefault(segs[-1].lower(), {})[n] = None
            elif glob_at > 0:
                dirs[_Dir("/".join(segs[:glob_at]), "/".join(segs[glob_at:]), e["kind"], keys)] = None
    return {k: tuple(v) for k, v in names.items()}, {k: tuple(v) for k, v in folded.items()}, tuple(dirs)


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


def _in_rules_folder(rel: str, dirs: Sequence[_Dir]) -> bool:
    g = "/" + rel
    for d in dirs:
        at = g.find("/" + d.prefix + "/")
        if at != -1 and ("**" in d.sub or "/" not in g[at + len(d.prefix) + 2 :]):
            return True
    return False


class _Sink(list):
    """Stands in for the view where `safe_scope` records a finding. The finding names the real path, not the one the scope is worked out for."""

    def __init__(self, real: str) -> None:
        super().__init__()
        self.real = real

    def add(self, code: str, path: str, severity: str, detail: str, line: int | None = None) -> None:
        self.append(Finding(code, self.real, line, severity, detail))  # type: ignore[arg-type]


def scope_for(rel: str, m: Match, fm: dict, broken: bool) -> tuple[Scope, list[Finding]]:
    """Where the rules of a file apply. Never wider than the file says: a rules file whose frontmatter is broken, or scopes the file with a key we
    do not read (Kiro's `inclusion`), has no usable scope, and `safe_scope` gives none for a value it cannot use."""
    sink = _Sink(rel)
    if m.kind in RULE_KINDS:
        if broken:
            return UNUSABLE, []  # the view reports `frontmatter-broken`
        if any(k in fm for k in UNINTERPRETED):
            sink.add("frontmatter-scope-unusable", rel, "warn", "the scope is set with a key the scan does not read; never treated as a root file")
            return UNUSABLE, list(sink)
    # a file found below the root is scoped to its folder, a rules folder below the root to the folder that holds it
    scope = safe_scope(sink, f"{m.base}/{posixpath.basename(rel)}" if m.base else rel, fm, "nested" if m.base else m.kind)  # type: ignore[arg-type]
    return (UNUSABLE if scope is None else scope), list(sink)


def direct_imports(rel: str, text: str, root: Path) -> tuple[ImportEdge, ...]:
    """The `@` references the file itself contains, as Claude Code reads them and as Antigravity does (`@[label](path)`), with what each would
    resolve to. Which tool follows a reference is for the resolvers to say: the activations name the files that arrive through one.
    No target is read, so a file full of references costs a stat each: a target is `ok` when it is a file that no link leads to."""
    if "@" not in text:
        return ()

    def exists(target: str) -> str | None:
        p = root / target
        return "" if p.is_file() and not has_link_below(p, root) else None

    seen: dict[tuple[str, str], ImportEdge] = {}
    for dialect in ("claude", "antigravity"):
        for e in imports.resolve(rel, text, dialect=dialect, root=root, max_depth=1, read=exists):
            if e.src == rel:
                seen.setdefault((e.target, e.status), e)
    return tuple(sorted(seen.values(), key=lambda e: (e.target, e.status)))


def walk(root: Path, *, excludes: Sequence[str], registry: Registry, max_files: int = 2000) -> DiscoveryResult:
    """Every instruction file under `root`, read once. Vendored folders, submodules, default build folders and the user's `excludes` are not
    entered; a symlink or junction is listed and never followed; `max_files` instruction files are read and the rest are listed as `too-many`."""
    root = Path(os.path.abspath(root))
    check_excludes(excludes)
    res = DiscoveryResult()
    names, _, rule_dirs = _index(registry)
    mods = gitmodule_paths(root)
    real_root = Path(os.path.realpath(root))
    read: list[tuple[str, Match, str, FileMeta]] = []
    counted = 0
    capped = False

    def note(code: str, rel: str, detail: str) -> None:
        res.findings.append(Finding(code, rel, None, "warn", detail))

    def skip(rel: str, why: str) -> None:
        res.skipped.append((rel, why))

    def link(rel: str) -> None:
        where = "inside" if Path(os.path.realpath(root / rel)).is_relative_to(real_root) else "outside"
        res.links.append((rel, where))
        skip(rel, f"link-{where}")
        note("link", rel, f"a symlink or junction to a place {where} the project; never followed")

    def unlistable(rel: str, error: OSError) -> None:
        note("unreadable", rel or ".", "folder cannot be listed")

    for rel_dir, dirs, files, links, others in walk_tree(root, on_error=unlistable):
        at = {n: posixpath.join(rel_dir, n) for n in (*dirs, *files, *links, *others)}
        keep = []
        for d in dirs:
            why = None
            if at[d] in mods:
                why = "submodule"
            elif d in VENDORED:
                why = "vendored"
            elif d in DEFAULT_EXCLUDES or excluded(at[d], excludes):
                why = "excluded"
            if why is None:
                keep.append(d)
                if d in names and d.endswith(".md"):
                    note("unreadable", at[d], "a folder has the name of an instruction file; there is nothing to read")
            elif d != ".git":  # the repository itself is not skipped content
                skip(at[d], why)
        dirs[:] = keep
        for name, how in [*((n, "file") for n in files), *((n, "link") for n in links), *((n, "other") for n in others)]:
            rel = at[name]
            if how == "link" and (name in DEFAULT_EXCLUDES or rel in mods):
                continue
            try:
                m = classify(rel, registry)
            except ValueError:
                note("path-unsupported", rel, "the path has a backslash, which the glob matcher cannot take; it is not scanned")
                continue
            if m is None:
                if how == "file" and name.lower().endswith(".txt") and _in_rules_folder(rel, rule_dirs):
                    note("unscanned-name", rel, "a text file in a rules folder: the scan reads Markdown only (Cline, Roo and Kilo also read .txt)")
                elif how == "link" and not excluded(rel, excludes) and os.path.isdir(root / rel):
                    link(rel)  # a link to a folder: what is behind it is not scanned
                continue
            if excluded(rel, excludes):
                skip(rel, "excluded")
            elif how == "link":
                link(rel)
            elif how == "other":
                skip(rel, "unreadable")
                note("unreadable", rel, "not a regular file (a pipe, a socket or a device); never opened")
            elif counted >= max_files:
                skip(rel, "too-many")
                if not capped:
                    capped = True
                    note("too-many-files", rel, f"more than {max_files} instruction files; the rest are skipped")
            else:
                counted += 1
                try:
                    got = read_instruction(root / rel, root=root)
                except UnsafePathError:
                    link(rel)
                except OSError:
                    skip(rel, "unreadable")
                    note("unreadable", rel, "exists but is not a readable file")
                else:
                    if got is None:
                        skip(rel, "oversized")
                        note("oversized", rel, "over 1 MiB, or a line over 100,000 characters: skipped")
                    else:
                        read.append((rel, m, got[0], got[1]))

    for i, (rel, m, text, meta) in enumerate(sorted(read, key=lambda t: t[0]), 1):
        fid = f"F{i}"
        try:
            fm, body, start, broken = frontmatter.parse(text) if rel.lower().endswith((".md", ".mdc")) else ({}, text, 1, False)
        except frontmatter.FrontmatterError:
            fm, body, start, broken = {}, text, 1, True
        scope, found = scope_for(rel, m, fm, broken)
        res.findings += found
        blocks = markdown.segment(fid, body, first_line=start)
        res.files.append(SourceFile(fid, rel, m.kind, scope, fm, broken, meta, "project", blocks, direct_imports(rel, text, root)))
        res.texts[rel] = text
        if m.variant_of:
            res.case_variants.append((m.variant_of, rel))
    exact = {f.path for f in res.files} - {v for _, v in res.case_variants}
    for known, rel in res.case_variants:
        if known in exact:
            detail = f"differs only in case from {known}, which is also here: on a file system that ignores case, tools see one of the two"
        else:
            detail = f"differs only in case from {known}: tools on Windows and macOS read it, tools on Linux do not"
        note("case-variant", rel, detail)
    return res
