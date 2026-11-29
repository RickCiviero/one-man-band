"""Canary probe (spec 8.4) and the equivalence probe (spec 8.3).

`make` writes a throwaway repository with one canary token per registry location; the owner asks each tool which tokens it can see. `record`
stores that answer (tokens and fixed case names, never instruction text); `predict` is what the resolvers say; a recorded probe is a test oracle.
`questions` and `grade` turn the keyed rules of a run into questions and mark the answers, exactly and without a model.
"""

import hashlib
import json
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from . import paths, registry, textutil
from .batch import model_text
from .safe_io import atomic_write, atomic_write_bytes, read_text, sha256_file
from .scope import scope_of
from .surfaces import RESOLVERS, ResolveContext, matches_touched
from .view import ProjectView

QUESTION = (
    "List every token that starts with OMB-CANARY- that is present in your instructions or context right now. Do not open, search or read any file."
)
_PAD = "- filler line\n"
_SRC = '"src/**"'
_COPILOT = ("copilot-vscode", "copilot-cli", "copilot-github", "copilot-instructions-only")
# location -> (files that hold its token, the surfaces that read it; () for every surface)
LOCATIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "ROOT": (("AGENTS.md", ".github/copilot-instructions.md"), ()),  # the identical mirror pair
    "GEMINIMD": (("GEMINI.md",), ("gemini-cli", "antigravity", "copilot-cli")),
    "CURSORRULES": ((".cursorrules",), ("cursor",)),
    "NEST1": (("packages/a/AGENTS.md",), ()),
    "NEST2": (("packages/a/b/AGENTS.md",), ()),
    "SCOPEDCLAUDE": ((".claude/rules/scoped.md",), ("claude-code",)),
    "SCOPEDCURSOR": ((".cursor/rules/scoped.mdc",), ("cursor",)),
    "SCOPEDCOPILOT": ((".github/instructions/scoped.instructions.md",), _COPILOT),
    "SCOPEDAGY": ((".agents/rules/scoped.md",), ("antigravity",)),
    **{f"IMPORT{n}": ((f"imp/d{n}.md",), ("claude-code",)) for n in range(1, 6)},
    "COMMENT": (("comment/CLAUDE.md",), ("claude-code", "copilot-cli")),
    "VARIANTAGENTS": (("variant/AGENTS.md",), ("claude-code",)),
    "VARIANTLOCAL": (("variant/CLAUDE.local.md",), ("claude-code",)),
    "CHAIN": (("chain/AGENTS.md",), ("codex",)),
    "AGY": (("agy/AGENTS.md",), ("antigravity",)),
}
# case -> (working directory, files touched), both relative to the probe repository
CASES: dict[str, tuple[str, tuple[str, ...]]] = {
    "root": ("", ()), "nested1": ("packages/a", ()), "nested2": ("packages/a/b", ()), "scoped": ("", ("src/app.ts",)), "imports": ("imp", ()),
    "comment": ("comment", ()), "variant": ("variant", ()), "chain": ("chain", ()), "agy": ("agy", ()),
}
TRUNCATED = {"truncated:antigravity": 24_000}  # finding code -> the byte offset where the tool cuts the file
_FRONT = {
    "SCOPEDCLAUDE": f"---\npaths: {_SRC}\n---\n", "SCOPEDCURSOR": f"---\nalwaysApply: false\nglobs: {_SRC}\n---\n",
    "SCOPEDCOPILOT": f"---\napplyTo: {_SRC}\n---\n", "SCOPEDAGY": f"---\ntrigger: glob\nglobs: {_SRC}\n---\n",
}


def token(loc: str) -> str:
    """Fixed per location, so a recorded probe stays comparable from one `make` to the next."""
    return f"OMB-CANARY-{loc}-{hashlib.sha256(loc.encode()).hexdigest()[:6]}"


def _body(loc: str) -> str:
    t = token(loc)
    if loc == "COMMENT":
        return f"<!--\n{t}\n-->\n"
    if loc in ("CHAIN", "AGY"):
        return _PAD * ((33_000 if loc == "CHAIN" else 24_500) // len(_PAD) + 1) + f"- {t}\n"
    if loc.startswith("IMPORT"):
        n = int(loc[6:])
        return f"- {t}\n" + (f"@d{n + 1}.md\n" if n < 5 else "")
    return _FRONT.get(loc, "") + f"- {t}\n"


def _files(surfaces: set[str] | None = None) -> dict[str, bytes]:
    out = {"src/app.ts": b"export {};\n", "imp/CLAUDE.md": b"@d1.md\n"}
    for loc, (files, who) in LOCATIONS.items():
        if surfaces is None or not who or surfaces & set(who):
            out.update({f: _body(loc).encode("utf-8") for f in files})
    return out


def steps() -> list[str]:
    """What the owner does in each case, in plain words."""
    out = []
    for case, (cwd, touched) in CASES.items():
        go = f"start a session in the probe repository at {cwd or '.'}" + (f", then touch {', '.join(touched)}" if touched else "")
        out.append(f"case {case}: {go}; ask the question; note the tokens it lists.")
    return out


def make(target: Path | str, surfaces: list[str] | None = None) -> Path:
    """Write the probe repository into a new or empty directory."""
    root = Path(target).absolute()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError(f"{root} is not empty: give probe make a new or an empty folder")
    wanted = set(surfaces) if surfaces else None
    if wanted and (bad := wanted - registry.SURFACE_IDS):
        raise ValueError(f"unknown surface: {sorted(bad)[0]}")
    (root / ".git").mkdir(parents=True)  # the marker Codex and the other tools take for the project root
    for rel, data in _files(wanted).items():
        atomic_write_bytes(root / rel, data, root=root, expect_sha256=None)
    return root


def _loaded(acts, view, touched: list[str]) -> set[str]:
    out = set()
    for a in acts:
        if a.state == "always":
            out.add(a.file)
        elif a.state == "scoped" and a.file in view.files:
            globs = scope_of(a.file, view.files[a.file].frontmatter, "rule").globs
            if matches_touched(globs, touched, "linux"):
                out.add(a.file)
    return out


def predict(surface: str) -> dict[str, list[str]]:
    """The tokens the resolver says `surface` shows, per case."""
    if surface not in RESOLVERS:
        raise ValueError(f"unknown surface: {surface}")
    files = _files()
    with tempfile.TemporaryDirectory(prefix="omb-probe-") as tmp:
        root = make(Path(tmp) / "repo")
        base = ProjectView.from_disk(root, home=root.parent)
        out = {}
        for case, (cwd, touched) in CASES.items():
            view = base.fresh()
            env = {"HOME": str(root.parent / "nohome")}
            ctx = ResolveContext(cwd=root / cwd, touched=tuple(root / t for t in touched), env=env, platform="linux")
            loaded = _loaded(RESOLVERS[surface](view, ctx), view, list(touched))
            cut = {f.path: TRUNCATED[f.code] for f in view.findings if f.code in TRUNCATED}
            seen = []
            for loc, (fs, _) in LOCATIONS.items():
                here = [f for f in fs if f in loaded]
                if loc == "COMMENT" and surface == "claude-code":
                    continue  # Claude Code strips block-level HTML comments
                if here and any(files[f].index(token(loc).encode()) < cut.get(f, 1 << 60) for f in here):
                    seen.append(token(loc))
            out[case] = sorted(seen)
    return out


def record(root: Path, surface: str, tool_version: str, case: str, seen: list[str], notes: str | None = None) -> Path:
    """Store what a tool listed for one case. Only known tokens and fixed case names are accepted, so no instruction text can get in."""
    if surface not in registry.TIER1:
        raise ValueError(f"{surface} is not a Tier-1 surface: {', '.join(registry.TIER1)}")
    if case not in CASES:
        raise ValueError(f"unknown case {case!r}: {', '.join(CASES)}")
    if not re.fullmatch(r"[A-Za-z0-9._+-]{1,40}", tool_version):
        raise ValueError("tool version: 1 to 40 letters, digits and . _ + -")
    known = {token(loc) for loc in LOCATIONS}
    if bad := [t for t in seen if t not in known]:
        raise ValueError(f"not a token of this probe: {bad[0][:60]!r}")
    if notes is not None and not re.fullmatch(r"[ -~]{1,200}", notes):
        raise ValueError("notes: 1 to 200 printable ASCII characters")
    path = root / "tests" / "fixtures" / "probes" / f"{surface}.json"
    try:
        doc = json.loads(read_text(path))
    except FileNotFoundError:
        doc = {}
    if doc.get("tool_version") != tool_version:  # a new version starts a new record
        doc = {"surface": surface, "tool_version": tool_version, "recorded": "", "cases": {}}
    doc["recorded"] = datetime.now(UTC).date().isoformat()
    doc["cases"][case] = sorted(set(seen))
    if notes:
        doc["notes"] = notes
    atomic_write(path, json.dumps(doc, indent=1) + "\n", root=root, expect_sha256=sha256_file(path))
    return path


# --------------------------------------------------------------------------------------------------------------------- equivalence probe (8.3)


def _run_dir(run: str, env, platform: str) -> Path:
    d = Path(run) if Path(run).is_dir() else paths.state_dir(env, platform) / "runs" / run
    if not (d / "rules.json").is_file():
        raise ValueError(f"{run}: no rules.json there (give a run id or a run directory that has the validated rules)")
    return d


def questions(run: str, env, platform: str) -> list[str]:
    """One question per keyed rule and scope (equal ones once). Saved in the run; the return value is the text to show."""
    d = _run_dir(run, env, platform)
    seen, qs = set(), []
    for r in json.loads(read_text(d / "rules.json", 5_000_000)).get("rules", []):
        scope = sorted(r.get("scope") or [])
        for key, value in sorted(r.get("keys", {}).items()):
            sig = (key, tuple(scope), textutil.normalize(value))
            if sig not in seen:
                seen.add(sig)
                qs.append({"id": f"Q{len(qs) + 1}", "key": key, "scope": scope, "answer": value})
    path = d / "probe-questions.json"
    atomic_write(path, json.dumps({"questions": qs}, indent=1) + "\n", root=d, expect_sha256=sha256_file(path))
    where = lambda q: f"for files matching {', '.join(q['scope'])}" if q["scope"] else "in the project"  # noqa: E731
    return [model_text(f"{q['id']}. What is the value of '{q['key']}' {where(q)}?") for q in qs]


def grade(run: str, answers: str, env, platform: str) -> tuple[int, int]:
    """(matching, total): an answer counts when it equals the key's value after `textutil.normalize`. Advisory, never a gate."""
    d = _run_dir(run, env, platform)
    try:
        qs = json.loads(read_text(d / "probe-questions.json"))["questions"]
    except (OSError, ValueError, KeyError):
        raise ValueError("no questions yet: run `probe questions` first") from None
    # The owner's answers file, not model output: it is read as data only.
    given = json.loads(read_text(Path(answers), 1_000_000))  # nosemgrep: one-man-band-json-loads-on-model-files-only-in-schema
    if not isinstance(given, dict):
        raise ValueError('answers must be a JSON object: {"Q1": "value"}')
    ok = sum(isinstance(given.get(q["id"]), str) and textutil.normalize(given[q["id"]]) == textutil.normalize(q["answer"]) for q in qs)
    return ok, len(qs)
