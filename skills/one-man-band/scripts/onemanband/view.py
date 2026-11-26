"""ProjectView: what resolvers see. Built from disk or from a virtual tree of pending changes (Task 16)."""

import hashlib
import os
import posixpath
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import frontmatter
from .model import Finding
from .safe_io import UnsafePathError, has_link_below, read_instruction, walk_tree
from .scope import glob_match

VENDORED = frozenset("node_modules vendor third_party third-party external bower_components Pods".split())  # someone else's code
DEFAULT_EXCLUDES = VENDORED | frozenset(".git dist build out target .venv venv __pycache__ .tox .next .nuxt coverage .terraform .gradle".split())
CLAUDE_NAMES = ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md")
SETTINGS = (".claude/settings.json", ".claude/settings.local.json")
_PATH = re.compile(r"^\s*path\s*=\s*(.+?)\s*$", re.M)
_WHY = {
    "link": "symlink or junction, never followed",
    "oversized": "over 1 MiB, or a line over 100,000 characters: skipped",
    "unreadable": "exists but is not a readable file",
}


@dataclass(frozen=True)
class ViewFile:
    path: str
    size: int
    sha256: str
    frontmatter: dict
    broken: bool  # frontmatter unclosed or unparsable
    empty: bool  # whitespace only


def is_candidate(rel: str) -> bool:
    return rel.lower().endswith((".md", ".mdc")) or rel in SETTINGS


def excluded(rel: str, patterns: Sequence[str]) -> bool:
    """True when the repo-relative path `rel` (a file or a folder) matches a user `--exclude` glob. On a disk that ignores case, so do the globs."""
    case = not sys.platform.startswith(("win", "darwin"))
    return any(glob_match(p, rel, case_sensitive=case) for p in patterns)


def check_excludes(patterns: Sequence[str]) -> None:
    """Raise ValueError, once and before any file is looked at, for a glob the matcher refuses (a backslash, `..`, too many alternatives)."""
    for p in patterns:
        try:
            glob_match(p, "x", case_sensitive=True)
        except ValueError as e:
            raise ValueError(f"bad --exclude pattern: {e}") from None


def gitmodule_paths(root: Path) -> tuple[str, ...]:
    """The folders `.gitmodules` lists: other people's repositories, never scanned."""
    try:
        got = read_instruction(Path(root) / ".gitmodules", root=root)
    except (UnsafePathError, OSError):
        return ()
    return tuple(m.strip("/") for m in _PATH.findall(got[0])) if got else ()


def _never(rel: str) -> str | None:
    return None


@dataclass
class ProjectView:
    root: Path
    files: dict[str, ViewFile]
    read: Callable[[str], str | None]  # repo-relative path -> text; never raises, never leaves the root
    gitmodules: tuple[str, ...] = ()
    parent_claude_files: tuple[str, ...] = ()  # CLAUDE files strictly above the root (absolute, `/`-separated)
    findings: list[Finding] = field(default_factory=list)
    unread: Callable[[str], str | None] = _never  # why `read` gave None: "link", "oversized" or "unreadable"; None for a missing file
    probe_dir: Callable[[str], bool] | None = None  # a virtual tree answers `is_dir` for itself; None: the disk is asked
    probe_exists: Callable[[str], bool] | None = None  # the same for `exists`

    def is_dir(self, rel: str) -> bool:
        """True when `rel` is a directory of the project, not a link to one: a view file lies under it, or the disk says so (a directory holding no
        .md file, say only `.txt` rules, shows nothing in the view). A stat, not a read, and a symlink or junction is never followed: it is not a
        directory here, so `read_noting` reports it as a `link` and the name counts as present but skipped.
        A virtual view (Task 16) answers through `probe_dir` instead of the disk."""
        if self.probe_dir:
            return self.probe_dir(rel)
        if any(f.startswith(rel + "/") for f in self.files):
            return True
        target = self.root / rel
        try:
            return target.is_dir() and not has_link_below(target, self.root)
        except OSError:  # `is_dir` swallows only some errnos; a name the file system cannot look up is not a directory of ours
            return False

    def exists(self, rel: str) -> bool:
        """True when something is at `rel`: a view file, or any entry on disk (a link, an oversized or an unreadable file, which the view does not
        hold). A stat, not a read. A virtual view answers through `probe_exists`."""
        if self.probe_exists:
            return self.probe_exists(rel)
        return rel in self.files or os.path.lexists(self.root / rel)

    def fresh(self) -> "ProjectView":
        """A copy for one resolver run: it has its own findings (the ones found so far, plus what that run adds) and shares the rest, which no
        resolver changes. A resolver run twice on one view would double its findings; a fresh copy per run cannot."""
        return replace(self, findings=list(self.findings))

    @classmethod
    def from_texts(
        cls,
        root: Path,
        texts: Mapping[str, str],
        *,
        gitmodules: tuple[str, ...] = (),
        parent_claude_files: tuple[str, ...] = (),
        findings: list[Finding] | None = None,
        fallback: Callable[[str], str | None] | None = None,
        unread: Callable[[str], str | None] = _never,
        is_dir: Callable[[str], bool] | None = None,
        exists: Callable[[str], bool] | None = None,
    ) -> "ProjectView":
        view = cls(Path(root), {}, lambda rel: texts.get(rel) if rel in texts else (fallback(rel) if fallback else None),
                   tuple(gitmodules), tuple(parent_claude_files), list(findings or []), unread, is_dir, exists)
        for rel, text in texts.items():
            fm, broken = {}, False
            if rel.lower().endswith((".md", ".mdc")):
                try:
                    fm, _, _, broken = frontmatter.parse(text)
                except frontmatter.FrontmatterError:
                    broken = True
                if broken:
                    view.findings.append(Finding("frontmatter-broken", rel, None, "warn", "frontmatter is unclosed or unsupported"))
            raw = text.encode("utf-8")
            view.files[rel] = ViewFile(rel, len(raw), hashlib.sha256(raw).hexdigest(), fm, broken, not text.strip())
        return view

    @classmethod
    def from_disk(cls, root: Path, *, max_files: int = 2000, home: Path | None = None, excludes: Sequence[str] = ()) -> "ProjectView":
        """The project as it is on disk. Never goes through a link (a junction included). A candidate it cannot read gets a finding: `link` for a
        symlink or junction, `oversized` over a cap, `unreadable` for any other error. `excludes` are the user's globs: those paths are not here."""
        root = Path(os.path.abspath(root))
        findings: list[Finding] = []
        mods = gitmodule_paths(root)
        texts: dict[str, str] = {}
        skipped: dict[str, str] = {}  # the exact names the walk could not read -> why; `unread` answers for these and for nothing else

        def skip(rel: str, why: str) -> None:
            skipped[rel] = why
            findings.append(Finding(why, rel, None, "warn", _WHY[why]))

        def unlistable(rel: str, error: OSError) -> None:
            findings.append(Finding("unreadable", rel or ".", None, "warn", "folder cannot be listed"))

        done = False
        for rel_dir, dirs, files, links, others in walk_tree(root, on_error=unlistable):
            at = {n: posixpath.join(rel_dir, n) for n in (*dirs, *files, *links, *others)}
            dirs[:] = [d for d in dirs if d not in DEFAULT_EXCLUDES and at[d] not in mods and not excluded(at[d], excludes)]
            # A link to a folder is not walked and not reported here: resolvers find the folders they need by name, and discovery reports the rest.
            for name in links:
                if is_candidate(at[name]) and not excluded(at[name], excludes):
                    skip(at[name], "link")
            for name in others:  # a pipe or a socket with a candidate name must not be opened (a read would wait for a writer)
                if is_candidate(at[name]) and not excluded(at[name], excludes):
                    skip(at[name], "unreadable")
            for name in files:
                rel = at[name]
                if not is_candidate(rel) or excluded(rel, excludes):
                    continue
                if len(texts) >= max_files:
                    findings.append(Finding("too-many-files", rel, None, "warn", f"more than {max_files} candidate files; the rest are skipped"))
                    done = True
                    break
                try:
                    got = read_instruction(root / rel, root=root)
                except UnsafePathError:
                    skip(rel, "link")
                except OSError:
                    skip(rel, "unreadable")
                else:
                    if got is None:
                        skip(rel, "oversized")
                    else:
                        texts[rel] = got[0]
            if done:
                break
        # Spec 6.1: a CLAUDE.md, .claude/CLAUDE.md or CLAUDE.local.md in ANY ancestor (the home directory included) blocks AGENTS.md.
        # The canary probe (Task 18) must confirm whether the user-level ~/.claude/CLAUDE.md counts.
        # `home` only bounds the upward scan (inclusive) so tests do not depend on the machine; default: scan to the filesystem root.
        stop = Path(os.path.abspath(home)) if home else None
        above = []
        for d in root.parents:
            above.append(d)
            if d == stop:
                break
        outside = tuple(p.as_posix() for d in above for n in CLAUDE_NAMES if (p := d / n).is_file())

        def disk(rel: str) -> str | None:  # imports may point at non-candidate files (json, txt)
            try:
                got = read_instruction(root / rel, root=root)
            except (UnsafePathError, OSError):
                return None
            return got[0] if got else None

        def unread(rel: str) -> str | None:  # for a path `disk` could not read: the finding code, or None when the file is just missing
            if rel in skipped:
                return skipped[rel]
            if is_candidate(rel):  # not skipped by the walk, so absent: a probe on a disk that ignores case would answer for another name's file
                return None
            try:
                got = read_instruction(root / rel, root=root)
            except UnsafePathError:
                return "link"
            except OSError:
                return "unreadable" if os.path.lexists(root / rel) else None
            return "oversized" if got is None else None

        return cls.from_texts(root, texts, gitmodules=mods, parent_claude_files=outside, findings=findings, fallback=disk, unread=unread)

    def add(self, code: str, path: str, severity: str, detail: str, line: int | None = None) -> None:
        self.findings.append(Finding(code, path, line, severity, detail))  # type: ignore[arg-type]
