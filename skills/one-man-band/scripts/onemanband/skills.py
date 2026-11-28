"""The installed-skill inventory (spec 5.6): which installed skills name an instruction file and carry a write signal.

Read-only: nothing is executed, nothing is written. Files go through the capped, link-checked readers of `safe_io`. Matching is plain string
handling, linear in the text. The output carries names and paths, never skill text (the one matched paragraph appears only in `preview`).
"""

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from . import frontmatter, paths
from .model import Finding
from .safe_io import UnsafePathError, read_instruction, walk_tree

# The only source of instruction-file names (spec 5.6). `*.instructions.md` needs at least one name character before the dot.
INSTRUCTION_NAMES = (
    "CLAUDE.md", "AGENTS.md", "GEMINI.md", "copilot-instructions.md", "*.instructions.md", ".cursorrules", ".cursor/rules", ".windsurfrules",
    ".clinerules", ".roo/rules", ".kilocode/rules", ".agents/rules", ".claude/rules", "CONVENTIONS.md",
)
WRITE_VERBS = ("write", "create", "update", "edit", "append", "overwrite", "generate", "init", "add", "modify", "replace", "rewrite")
WRITE_TOOLS = ("Write", "Edit", "MultiEdit")
MAX_DEPTH = 5  # folders below a root
_NAME = re.compile(r"[a-z0-9][a-z0-9:._-]{0,63}")
_USER_PATHS = ("~/", "~\\", "$home", "${home}", "%userprofile%", "%appdata%", "$xdg_config_home", "$env:userprofile")
_PREVIEW_CAP = 4000


def _forms() -> dict[str, str]:
    out: dict[str, str] = {}
    for v in WRITE_VERBS:
        stem = v[:-1] if v.endswith("e") else v
        for f in (v, v + "s", v + "es", v + "ed", v + "d", v + "ing", stem + "ing", stem + "ed"):
            out.setdefault(f, v)
    for f, v in (("wrote", "write"), ("written", "write"), ("overwrote", "overwrite"), ("overwritten", "overwrite"),
                 ("rewrote", "rewrite"), ("rewritten", "rewrite")):
        out[f] = v
    return out


_FORMS = _forms()


def valid_name(name: str) -> bool:
    return _NAME.fullmatch(name) is not None


@dataclass(frozen=True)
class SkillCandidate:
    n: int
    name: str | None  # None: the name failed the check, the skill is shown by path only
    root: str  # user | project | plugin
    path: str
    matched: tuple[str, ...]  # names from INSTRUCTION_NAMES, in table order
    signal: str  # `verb:<verb>` or `tool:<Write|Edit|MultiEdit>`
    user_level_write: bool


def _alnum(c: str) -> bool:
    return c.isalnum() or c == "_"


def _names_in(par: str) -> list[str]:
    """The table names `par` mentions, case-insensitive, on word boundaries."""
    low, hits = par.lower(), []
    for entry in INSTRUCTION_NAMES:
        star = entry.startswith("*")
        needle = (entry[1:] if star else entry).lower()
        at = low.find(needle)
        while at != -1:
            before, after = low[at - 1] if at else "", low[at + len(needle) : at + len(needle) + 1]
            if (_alnum(before) if star else not (_alnum(before) or before == "-")) and not _alnum(after):
                hits.append(entry)
                break
            at = low.find(needle, at + 1)
    return hits


def _verb(par: str) -> str | None:
    word = ""
    for c in par.lower() + " ":
        if "a" <= c <= "z":
            word += c
            continue
        if word in _FORMS:
            return _FORMS[word]
        word = ""
    return None


def _tool(fm: dict) -> str | None:
    raw = fm.get("allowed-tools", "")
    text = " ".join(raw) if isinstance(raw, list) else raw if isinstance(raw, str) else ""
    words = "".join(c if c.isalnum() else " " for c in text).split()
    return next((t for t in WRITE_TOOLS if t in words), None)


def _paragraphs(text: str) -> list[str]:
    out, cur = [], []
    for line in text.splitlines():
        if line.strip():
            cur.append(line)
        elif cur:
            out.append("\n".join(cur))
            cur = []
    return out + (["\n".join(cur)] if cur else [])


def _analyse(text: str, fm: dict) -> tuple[tuple[str, ...], str, bool, str] | None:
    """(matched names, signal, user-level write, the matched paragraph) when `text` makes a candidate, else None."""
    named = [(p, ns) for p in _paragraphs(text) if (ns := _names_in(p))]
    if not named:
        return None
    verbal = next(((p, v) for p, _ in named if (v := _verb(p))), None)
    tool = _tool(fm)
    if verbal:
        signal, para = f"verb:{verbal[1]}", verbal[0]
    elif tool:
        signal, para = f"tool:{tool}", named[0][0]
    else:
        return None
    matched = tuple(n for n in INSTRUCTION_NAMES if any(n in ns for _, ns in named))
    user = any(u in para.lower() for u in _USER_PATHS)  # only the paragraph that carries the write signal
    return matched, signal, user, para


def _read(md: Path, root: Path, max_bytes: int) -> tuple[str, dict] | str:
    """(text, frontmatter) or the finding code that says why not."""
    try:
        got = read_instruction(md, root=root, max_bytes=max_bytes)
    except (OSError, UnsafePathError):
        return "skill-unreadable"
    if got is None:
        return "skill-oversized"
    try:
        fm, body = frontmatter.parse(got[0])[:2]
    except ValueError:
        return got[0], {}  # a broken block: the whole text is still searched, the name comes from the folder
    desc = fm.get("description")  # the block itself is no text (`allowed-tools: Edit` is not a sentence), but the description is
    return (desc + "\n\n" + body if isinstance(desc, str) else body), fm


def _skill_files(root: Path, found: list[Finding], budget: int, max_dirs: int) -> tuple[list[Path], str]:
    """The `skills/<name>/SKILL.md` files below `root`, MAX_DEPTH folders deep, no link entered. Stops at `budget` files or `max_dirs` folders;
    the result says which cap stopped it ("" when none). `max_dirs` (10 x max_files) is an implementation bound, not in spec 5.6."""
    out: list[Path] = []

    def bad(rel: str, _e: OSError) -> None:
        found.append(Finding("skill-unreadable", str(root / rel), None, "warn", "folder cannot be listed"))

    for visited, (rel, dirs, files, links, _others) in enumerate(walk_tree(root, on_error=bad), 1):
        if visited > max_dirs:
            return out, "folders"
        parts = rel.split("/") if rel else []
        if len(parts) >= MAX_DEPTH:
            dirs.clear()
        in_skills = (parts[-1] if parts else root.name) == "skills"
        found += [
            Finding("skill-link", str(root / rel / name), None, "warn", "a link is never followed")
            for name in links if name == "SKILL.md" or in_skills
        ]
        if "SKILL.md" in files and parts and (parts[-2] if len(parts) > 1 else root.name) == "skills":
            if len(out) >= budget:
                return out, "skill files"
            out.append(root / rel / "SKILL.md")
    return out, ""


def inventory(cwd: Path, *, env, platform: str, max_files: int = 2000, max_bytes: int = 1_048_576) -> tuple[list[SkillCandidate], list[Finding]]:
    found: list[Finding] = []
    cands: list[SkillCandidate] = []
    seen: set[str] = set()
    for scope, root in paths.skill_roots(env, platform, cwd):
        files, short = _skill_files(root, found, max_files - len(seen), 10 * max_files)
        for md in files:
            key = os.path.normcase(os.path.realpath(md))
            if key in seen:  # the same file under two roots (the project folder is the home folder)
                continue
            seen.add(key)
            got = _read(md, root, max_bytes)
            if isinstance(got, str):
                found.append(Finding(got, str(md), None, "warn", "skipped"))
                continue
            text, fm = got
            raw = fm.get("name", md.parent.name)
            name = raw if isinstance(raw, str) and valid_name(raw) else None
            hit = _analyse(text, fm)
            if hit is None:
                continue
            if name is None:
                found.append(Finding("skill-name-invalid", str(md), None, "warn", "the name does not match the allowed pattern; shown by path only"))
            cands.append(SkillCandidate(0, name, scope, str(md), hit[0], hit[1], hit[2]))
        if short:
            cap = f"{max_files} skill files" if short == "skill files" else f"{10 * max_files} folders"
            found.append(Finding("skill-too-many", str(root), None, "warn", f"over the cap of {cap}: rest of this root not listed"))
    cands.sort(key=lambda c: (c.root, c.path))
    return [replace(c, n=i) for i, c in enumerate(cands, 1)], found


def preview_paragraph(c: SkillCandidate, *, max_bytes: int = 1_048_576) -> str | None:
    """The one paragraph that made `c` a candidate, capped. Re-read through the same readers."""
    md = Path(c.path)
    got = _read(md, md.parent.parent, max_bytes)
    if isinstance(got, str):
        return None
    hit = _analyse(*got)
    return None if hit is None else hit[3][:_PREVIEW_CAP]
