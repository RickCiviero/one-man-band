"""ProjectView: what resolvers see. Built from disk or from a virtual tree of pending changes (Task 16)."""

import hashlib
import os
import posixpath
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import frontmatter
from .model import Finding
from .safe_io import UnsafePathError, read_instruction

DEFAULT_EXCLUDES = frozenset(
    ".git node_modules vendor third_party third-party external dist build out target .venv venv __pycache__ .tox .next .nuxt coverage "
    "bower_components Pods .terraform .gradle".split()
)
CLAUDE_NAMES = ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md")
SETTINGS = (".claude/settings.json", ".claude/settings.local.json")
_PATH = re.compile(r"^\s*path\s*=\s*(.+?)\s*$", re.M)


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
    ) -> "ProjectView":
        view = cls(Path(root), {}, lambda rel: texts.get(rel) if rel in texts else (fallback(rel) if fallback else None),
                   tuple(gitmodules), tuple(parent_claude_files), list(findings or []), unread)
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
    def from_disk(cls, root: Path, *, max_files: int = 2000, home: Path | None = None) -> "ProjectView":
        root = Path(os.path.abspath(root))
        findings: list[Finding] = []
        mods: tuple[str, ...] = ()
        try:
            got = read_instruction(root / ".gitmodules", root=root)
            mods = tuple(m.strip("/") for m in _PATH.findall(got[0])) if got else ()
        except (UnsafePathError, OSError):
            pass
        texts: dict[str, str] = {}
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            rel_dir = Path(dirpath).relative_to(root).as_posix()
            rel_dir = "" if rel_dir == "." else rel_dir
            dirnames[:] = sorted(
                d for d in dirnames if d not in DEFAULT_EXCLUDES and posixpath.join(rel_dir, d) not in mods
            )
            for name in sorted(filenames):
                rel = posixpath.join(rel_dir, name)
                if not is_candidate(rel):
                    continue
                if len(texts) >= max_files:
                    findings.append(Finding("too-many-files", rel, None, "warn", f"more than {max_files} candidate files; the rest are skipped"))
                    break
                try:
                    got = read_instruction(root / rel, root=root)
                except (UnsafePathError, OSError):
                    findings.append(Finding("link", rel, None, "warn", "symlink or unreadable file skipped"))
                    continue
                if got is None:
                    findings.append(Finding("oversized", rel, None, "warn", "file is over 1 MiB and is skipped"))
                    continue
                texts[rel] = got[0]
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
