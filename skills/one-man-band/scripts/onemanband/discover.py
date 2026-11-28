"""Discovery: the instruction files of a project, found by the registry's names. Read-only, contained, never through a link.

Nothing is skipped in silence. A skip is listed with its reason in `skipped`, and wherever something is wrong with a file there is a finding too.
`kind` is the registry's kind for the file's place: `rule`, `mdc`, `scoped` and `legacy` come from a rules folder (`.cursor/rules/`), the rest
(`root`, `local`, `override`, `review`, `fallback`) from a plain name, and a plain name found below the root is `nested`.
"""

import os
import posixpath
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import frontmatter, imports, markdown
from .imports import ImportEdge
from .model import Finding, SourceFile
from .registry import RULE_KINDS, Match, Registry, RuleDir, classify, file_names, rule_dirs
from .safe_io import FileMeta, UnsafePathError, has_link_below, read_instruction, walk_tree
from .scope import Scope
from .surfaces import safe_scope
from .view import DEFAULT_EXCLUDES, VENDORED, check_excludes, excluded, gitmodule_paths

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


def _in_rules_folder(rel: str, dirs: Sequence[RuleDir]) -> bool:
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
    names, rules = file_names(registry), rule_dirs(registry)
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
                if how == "file" and name.lower().endswith(".txt") and _in_rules_folder(rel, rules):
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
