"""Preview, approve, apply and undo the synthesis (spec 5.1, 6.2, 9, 10.2 S7 and S13). Ported from Yardmaster's route, extended with moves to backup.

`dry_run` renders every change through the writers, measures the result on a virtual tree (no disk write), pins each target's hash and stores the
exact text it will write. `apply` re-checks every hash (targets, the files to move, the sources, the validated inputs) before it touches anything,
writes only that stored text through `safe_io`, moves consolidated files into the run's backup (never deletes), rolls back on a failure and then
writes the lock. `undo` puts everything back, but only if no file was edited since.
"""

import difflib
import json
import os
import re
import secrets
import shutil
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from . import decide, evidence, frontmatter, markdown, registry, report
from . import lock as lockmod
from .analyze import analyze
from .paths import state_dir
from .redact import redact
from .render import render_canonical
from .safe_io import (
    UnsafePathError,
    atomic_write,
    atomic_write_bytes,
    check_target,
    has_link_below,
    is_link,
    move_to_backup,
    read_instruction,
    read_text,
    sha256_file,
)
from .scan import Inventory, SurfaceMetrics, analysis_tokens, scan, surface_metrics
from .schema import validate_draft, validate_plan, validate_rules
from .surfaces import RESOLVERS, ResolveContext
from .view import ProjectView
from .writers import FileChange, GlueOptions, plan_changes
from .writers import claude_code as w_claude
from .writers import copilot as w_copilot

RUN_ID = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ"  # no I: easy to read out and type
MAX_TEXT = 4_000_000
MIRROR = w_copilot.MIRROR
INPUTS = ("rules.json", "plan.json", "draft.json", "questions.json", "decisions.json")
# A record is only a request to write these names and to move instruction files: even a tampered record cannot touch anything else.
_WRITE_OK = re.compile(
    r"AGENTS\.md|CLAUDE\.md|GEMINI\.md|\.claude/rules/claude-code\.md|\.github/copilot-instructions\.md|\.github/instructions/copilot\.instructions\.md|"
    r"\.cursor/rules/cursor\.mdc|\.agents/rules/antigravity\.md|\.gemini/settings\.json|\.one-man-band\.lock\.json"
)
_GLUE = ("CLAUDE.md", "GEMINI.md", ".gemini/settings.json")
_PRIVATE = (w_claude.OWN, ".github/instructions/copilot.instructions.md", ".cursor/rules/cursor.mdc", ".agents/rules/antigravity.md")


class RouteError(Exception):
    pass


class UndoRefused(RouteError):
    """`undo` found files edited since the run (CLI exit 1, as `skills --undo`)."""


@dataclass
class RunRecord:
    run_id: str
    created: str
    code: str
    changes: list[dict]  # {path, root, action, sha256_before, link, new_text[, backup, written_sha256]}
    lock_text: str
    report_md: str
    root: str = ""
    run_dir: str = ""  # the scan run this record was made from
    inputs: dict = field(default_factory=dict)  # name -> sha256 of the validated files of that run
    sources: dict = field(default_factory=dict)  # path -> sha256 of every project instruction file the scan read
    applied: bool = False
    undone: bool = False


# ------------------------------------------------------------------------------------------ storage
def _run_dir(run_id: str, env, platform) -> Path:
    if not isinstance(run_id, str) or not RUN_ID.match(run_id):
        raise RouteError("bad run id (expected like 20261123T101500Z-ab12cd)")
    return state_dir(env, platform) / "runs" / run_id


def _save(rec: RunRecord, env, platform) -> None:
    d = _run_dir(rec.run_id, env, platform)
    d.mkdir(parents=True, exist_ok=True)
    fd = os.open(d / "record.json", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(json.dumps(asdict(rec), indent=1).encode("utf-8"))
    if os.name == "posix":
        os.chmod(d / "record.json", 0o600)  # nosem: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions (owner only)


def _damaged() -> RouteError:
    return RouteError("the run record is damaged")


def _check_backup(ch: dict, applied: bool) -> None:
    """`backup` is the run's own `backup/moved/<i>/...` (present once applied); `written_sha256` a hash or None. A user can edit the record."""
    if ch["action"] == "move-to-backup" and (applied or "backup" in ch):
        b = ch.get("backup")
        parts = b.split("/") if isinstance(b, str) else []
        if len(parts) < 4 or parts[:2] != ["backup", "moved"] or any(p in ("", "..", ".") or "\\" in p for p in parts):
            raise _damaged()
    if not isinstance(ch.get("written_sha256"), str | None):
        raise _damaged()


def _check_change(ch: dict, applied: bool = False) -> tuple[Path, Path]:
    """The (path, root) of one change, after the record's own checks: its shape, the root's name, the allow-list and containment."""
    strs = isinstance(ch, dict) and isinstance(ch.get("path"), str) and isinstance(ch.get("root"), str)
    if not strs or ch.get("action") not in ("write", "move-to-backup"):
        raise _damaged()
    sha = ch.get("sha256_before")
    text = ch.get("new_text")
    if not (sha is None or isinstance(sha, str)) or not isinstance(ch.get("link"), bool) or (ch["action"] == "write") != isinstance(text, str):
        raise _damaged()
    if isinstance(text, str) and len(text) > MAX_TEXT:
        raise _damaged()
    path, root = Path(ch["path"]), Path(ch["root"])
    try:
        rel = Path(os.path.abspath(path)).relative_to(os.path.abspath(root)).as_posix()
    except ValueError:
        raise RouteError(f"{path} is outside {root}") from None
    if ch["action"] == "write":
        ok = _WRITE_OK.fullmatch(rel)
    else:
        ok = rel.lower().endswith((".md", ".mdc")) or rel == ".cursorrules"
        ok = ok and rel != lockmod.NAME
    if not ok:
        raise RouteError(f"{rel} is not a file One Man Band {'writes' if ch['action'] == 'write' else 'moves'}")
    _check_backup(ch, applied)
    return path, root


def _load(run_id: str, env, platform) -> RunRecord:
    f = _run_dir(run_id, env, platform) / "record.json"
    try:
        doc = json.loads(read_text(f, 20_000_000))
    except OSError:
        raise RouteError(f"no such run {run_id}") from None
    except (ValueError, RecursionError):
        raise _damaged() from None
    try:
        rec = RunRecord(**doc)
        assert isinstance(rec.changes, list) and isinstance(rec.code, str) and rec.run_id == run_id and isinstance(rec.lock_text, str)
        assert isinstance(rec.inputs, dict) and isinstance(rec.sources, dict)
        for ch in rec.changes:
            _check_change(ch, rec.applied)
        lockmod.loads(rec.lock_text)
    except (TypeError, AssertionError, lockmod.LockError) as e:
        raise _damaged() from e
    return rec


# ------------------------------------------------------------------------------------------ the run's inputs
def _world(run_dir: Path, env, platform):
    """(inventory, rules, draft) of a scan run, validated again from the files the gates stored there, so a run directory edited since fails here."""
    try:
        rec = json.loads(read_text(run_dir / "inventory.json"))
        o = rec["options"]
        inv = scan(Path(rec["root"]), surfaces=rec["surfaces_selected"], mode=o["mode"], keep_scoped=o["keep_scoped"], user_level=o["user_level"],
                   excludes=o["excludes"], claude_mode=o["claude_mode"], env=env, platform=platform)
    except (OSError, ValueError, KeyError, TypeError):
        raise RouteError("no scan in that run directory: run `scan` first") from None
    if {f["path"]: f["sha256"] for f in rec["files"]} != {f.path: f.meta.sha256 for f in inv.files}:
        raise RouteError("inventory changed: rescan")
    docs = {}
    for name in ("rules.json", "plan.json", "draft.json"):
        try:
            docs[name] = json.loads(read_text(run_dir / name, 5_000_000))
        except OSError:
            raise RouteError(f"{name} is missing: run `validate rules`, `validate plan` and `validate draft` first") from None
        except (ValueError, RecursionError):
            raise RouteError(f"{name} is not valid JSON") from None
    rules, _ = validate_rules(docs["rules.json"], inv=inv, topics=evidence.topics())
    ev = evidence.gather(inv.root)
    found = analyze(inv, rules, ev, surfaces=inv.surfaces_selected)
    plan = validate_plan(docs["plan.json"], analysis=found, rules=rules, evidence=ev, mode=o["mode"], selected=inv.surfaces_selected)
    draft, _ = validate_draft(docs["draft.json"], rules=rules, plan=plan, decisions=decide.effective(run_dir), inv=inv,
                              surfaces=inv.surfaces_selected, registry=registry.shipped(), render=lambda dr: render_canonical(dr, rules, inv))
    return inv, rules, draft


# ------------------------------------------------------------------------------------------ the virtual tree
def _outside_text(p: str) -> str | None:
    try:
        got = read_instruction(Path(p), root=Path(p).parent)
    except (OSError, UnsafePathError):
        return None
    return got[0] if got else None


def _relpath(ch: dict) -> str:
    return Path(os.path.abspath(ch["path"])).relative_to(os.path.abspath(ch["root"])).as_posix()


def _rel(c: FileChange) -> str:
    return c.path.relative_to(c.root).as_posix()


def virtual_metrics(inv: Inventory, changes: list[FileChange], env: Mapping, platform: str) -> dict[str, SurfaceMetrics]:
    """What each selected surface would load once `changes` are applied: the resolvers run on a ProjectView built from them. No disk write."""
    base = ProjectView.from_disk(inv.root, excludes=inv.options["excludes"])
    texts = {rel: t for rel in base.files if (t := base.read(rel)) is not None}
    removed: set[str] = set()
    for c in changes:
        if c.action == "move-to-backup":
            removed.add(_rel(c))
            texts.pop(_rel(c), None)
    for c in changes:
        if c.action == "write" and c.new is not None:
            texts[_rel(c)] = c.new
            removed.discard(_rel(c))
    root = inv.root

    def has_under(rel: str) -> bool:
        return any(p.startswith(rel + "/") for p in texts)

    view = ProjectView.from_texts(
        root, texts, gitmodules=base.gitmodules, parent_claude_files=base.parent_claude_files, findings=[],
        fallback=lambda rel: None if rel in removed else base.read(rel),
        unread=lambda rel: None if rel in removed else base.unread(rel),
        is_dir=lambda rel: has_under(rel) or (rel not in removed and base.is_dir(rel)),
        exists=lambda rel: rel in texts or has_under(rel) or (rel not in removed and base.exists(rel)),
    )
    ctx = ResolveContext(cwd=root, claude_mode=inv.options["claude_mode"], env=env, platform=platform)  # type: ignore[arg-type]
    acts = {sid: RESOLVERS[sid](view.fresh(), ctx) for sid in inv.surfaces_selected}
    outside = lambda p: Path(p).is_absolute()  # noqa: E731
    if inv.options["user_level"] == "off":
        acts = {s: [replace(a, order=i) for i, a in enumerate(x for x in v if not outside(x.file))] for s, v in acts.items()}
    cache: dict[str, str | None] = {}

    def text_of(p: str) -> str | None:
        if p not in cache:
            cache[p] = _outside_text(p) if outside(p) else view.read(p)
        return cache[p]

    def parsed(p: str) -> tuple[dict, str, int]:
        text = text_of(p) or ""
        try:
            return frontmatter.parse(text)[:3] if p.lower().endswith((".md", ".mdc")) else ({}, text, 1)
        except frontmatter.FrontmatterError:
            return {}, text, 1

    def blocks_of(p: str):
        _, body, start = parsed(p)
        return markdown.segment("X", body, first_line=start) if text_of(p) is not None else []

    def description_of(p: str) -> str:
        d = parsed(p)[0].get("description")
        return d if isinstance(d, str) else ""

    return {sid: surface_metrics(a, text_of, blocks_of, description_of) for sid, a in acts.items()}


# ------------------------------------------------------------------------------------------ dry run
def render_diff(changes: list[FileChange]) -> str:
    out = []
    for c in changes:
        rel = _rel(c)
        if c.action == "move-to-backup":
            out.append(f"=== {c.path} (moved to backup: {c.reason})\n")
            continue
        # the diff goes to the screen, and the screen to the model: a secret in a file being rewritten stays out of it
        old = redact(c.old or "")[0].replace("\r\n", "\n").splitlines(keepends=True)
        new = redact(c.new or "")[0].replace("\r\n", "\n").splitlines(keepends=True)
        out.append(f"=== {c.path}" + (" (new file)" if c.old is None else ""))
        diff = difflib.unified_diff(old, new, "/dev/null" if c.old is None else f"a/{rel}", f"b/{rel}")
        out.append("".join(line if line.endswith("\n") else line + "\n" for line in diff))
    return "\n".join(out)


def _in_place(c: FileChange) -> bool:
    return c.action == "write" or (c.action == "keep" and c.reason.endswith("already as it should be"))


def _build_lock(inv: Inventory, opts: GlueOptions, all_changes: list[FileChange], run_dir: Path) -> lockmod.Lock:
    at = {_rel(c): c for c in all_changes if _in_place(c) or c.action == "move-to-backup"}

    def entry(rel: str) -> dict:
        c = at[rel]
        sha = sha256_file(c.path) if c.action == "keep" else sha256((c.new or "").encode("utf-8")).hexdigest()
        return {"path": rel, "sha256": sha}

    moved = {rel for rel, c in at.items() if c.action == "move-to-backup"}
    demand = {a.file for acts in inv.activations.values() for a in acts if a.state in ("on-demand", "manual")}
    sources = [
        {"path": f.path, "sha256": f.meta.sha256,
         "disposition": "consolidated" if f.path in moved or f.path == "AGENTS.md" else "on-demand" if f.path in demand else "kept"}
        for f in inv.files if f.trust == "project"
    ]
    kinds = {q.id: q.kind for q in decide.load_questions(run_dir)}
    decisions = [{"signature": d.signature, "kind": kinds.get(d.question, "unknown"), "choice": d.choice, **({"text": d.text} if d.text else {})}
                 for d in decide.effective(run_dir).values()]
    o = inv.options
    canon = entry("AGENTS.md")["sha256"] if "AGENTS.md" in at else sha256_file(inv.root / "AGENTS.md") or "0" * 64
    return lockmod.Lock(
        surfaces=list(opts.surfaces),
        options={"claude_glue": opts.claude_glue, "gemini_glue": opts.gemini_glue, "keep_scoped": opts.keep_scoped, "mode": o["mode"],
                 "user_level": o["user_level"], "claude_mode": o["claude_mode"]},
        canonical={"path": "AGENTS.md", "sha256": canon},
        glue=[entry(p) for p in _GLUE if p in at and p not in moved and _in_place(at[p])],
        mirrors=[{"path": MIRROR, "of": "AGENTS.md"}] if MIRROR in at and MIRROR not in moved else [],
        private=[entry(p) for p in _PRIVATE if p in at and p not in moved and _in_place(at[p])],
        decisions=decisions, excludes=list(o["excludes"]), sources=sources,
    )


def dry_run(run_dir: Path, *, options: GlueOptions, env: Mapping[str, str], platform: str) -> RunRecord:
    run_dir = Path(run_dir)
    inv, rules, draft = _world(run_dir, env, platform)
    text = render_canonical(draft, rules, inv)
    planned = plan_changes(draft, inv, options, text)
    after = virtual_metrics(inv, [c for c in planned if c.action != "keep"], env, platform)
    changes = [c for c in planned if c.action != "keep"]

    records = []
    for i, c in enumerate(changes):
        link = c.action == "move-to-backup" and is_link(c.path)
        after_move = c.action == "write" and any(p.path == c.path and p.action == "move-to-backup" for p in changes[:i])
        sha = None if link or after_move else sha256_file(c.path)
        try:
            if link or after_move:
                if has_link_below(c.path.parent, c.root):
                    raise UnsafePathError(f"{c.path} has a link on the way")
            else:
                check_target(c.path, c.root, sha)
        except UnsafePathError as e:
            raise RouteError(str(e)) from None
        records.append({"path": str(c.path), "root": str(c.root), "action": c.action, "sha256_before": sha, "link": link, "new_text": c.new})
    lk = _build_lock(inv, options, planned, run_dir)
    lock_path = inv.root / lockmod.NAME
    try:
        lock_sha = sha256_file(lock_path) if not is_link(lock_path) else None
        if is_link(lock_path) or has_link_below(lock_path.parent, inv.root):
            raise UnsafePathError(f"{lock_path} is a link")
    except UnsafePathError as e:
        raise RouteError(str(e)) from None
    lock_text = lockmod.dump(lk)
    records.append({"path": str(lock_path), "root": str(inv.root), "action": "write", "sha256_before": lock_sha, "link": False,
                    "new_text": lock_text})

    rows = [(sid, inv.metrics[sid].always, after[sid].always) for sid in inv.surfaces_selected]
    table = report.token_table(rows)
    invoking = inv.surfaces_selected[0] if inv.surfaces_selected else ""
    saved = next((b - a for sid, b, a in rows if sid == invoking), 0)
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
    shown = [(_relpath(r), "moved to backup" if r["action"] == "move-to-backup" else "new file" if r["sha256_before"] is None else "rewritten")
             for r in records]
    kinds = {q.id: q.kind for q in decide.load_questions(run_dir)}
    rec = RunRecord(
        run_id=run_id, created=datetime.now(UTC).isoformat(timespec="seconds"), code="".join(secrets.choice(CODE_ALPHABET) for _ in range(4)),
        changes=records, lock_text=lock_text,
        report_md=report.build(run_id, inv.root.as_posix(), options.surfaces, shown,
                               [(q, f"{d.choice}") for q, d in decide.effective(run_dir).items() if q in kinds], table),
        root=str(inv.root), run_dir=str(run_dir),
        inputs={n: sha256_file(run_dir / n) for n in INPUTS}, sources={f.path: f.meta.sha256 for f in inv.files if f.trust == "project"},
    )
    d = _run_dir(rec.run_id, env, platform)
    d.mkdir(parents=True, exist_ok=True)
    _save(rec, env, platform)
    (d / "report.md").write_text(rec.report_md, encoding="utf-8", newline="\n")

    print(render_diff(changes) or "Everything is already up to date: no file would change.")
    for c in planned:
        if c.action == "keep" and not c.reason.endswith("already as it should be"):
            print(f"note: {c.path} stays: {c.reason}")
    print(table)
    print(report.break_even(analysis_tokens(inv), invoking, saved))
    for iid, names in draft.review.items():
        print(f"Review these: {iid}: {', '.join(names)}")
    print(f"Run id: {rec.run_id}")
    print(f"Approval code: {rec.code}")
    print(f"Apply with: one-man-band apply {rec.run_id} --code {rec.code}")
    return rec


# ------------------------------------------------------------------------------------------ apply
def _move_back(src: Path, dest: Path, root: Path) -> None:
    if has_link_below(dest.parent, root):
        raise UnsafePathError(f"{dest} has a link on the way")
    if os.path.lexists(dest):
        raise UnsafePathError(f"{dest} exists again")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(src, dest)  # a link moves as a link
    except OSError:
        shutil.move(src, dest)


def _revert(ch: dict, run_dir: Path, tag: str, i: int) -> None:
    """Put one change back: a move returns from the backup, a write restores the old bytes, or moves a file it created into `<tag>/<i>`."""
    path, root = Path(ch["path"]), Path(ch["root"])
    if ch["action"] == "move-to-backup":
        _move_back(run_dir / ch["backup"], path, root)
    elif ch["sha256_before"] is not None:
        atomic_write_bytes(path, (run_dir / "backup" / "writes" / f"{i}.bak").read_bytes(), root=root, expect_sha256=ch.get("written_sha256"))
    else:
        check_target(path, root, ch.get("written_sha256"))
        move_to_backup(path, root=root, backup_dir=run_dir / tag / str(i))


def _later_write(changes: list[dict], i: int) -> bool:
    return any(c["action"] == "write" and c["path"] == changes[i]["path"] for c in changes[i + 1:])


def _preflight(changes: list[dict]) -> None:
    for i, ch in enumerate(changes):
        path, root = _check_change(ch)
        if ch["action"] == "write" and any(c["action"] == "move-to-backup" and c["path"] == ch["path"] for c in changes[:i]):
            continue  # a link or a file moved first: nothing is there when the write comes
        try:
            if ch["link"]:
                if not is_link(path) or has_link_below(path.parent, root):
                    raise UnsafePathError(f"{path} changed since it was previewed")
            else:
                check_target(path, root, ch.get("sha256_before"))
        except UnsafePathError as e:
            raise RouteError(str(e)) from None


def _refresh_lock(rec: RunRecord) -> str:
    """The lock of the dry run, with the hashes of the files as they now are on disk (line endings and a BOM follow the file replaced)."""
    lk = lockmod.loads(rec.lock_text)
    root = Path(rec.root)
    for e in (lk.canonical, *lk.glue, *lk.private):
        e["sha256"] = sha256_file(root / e["path"]) or e["sha256"]
    return lockmod.dump(lk)


def apply(run_id: str, code: str | None, *, interactive: bool, env: Mapping[str, str], platform: str) -> list[Path]:
    rec = _load(run_id, env, platform)
    if rec.applied or rec.undone:
        raise RouteError("this run was already " + ("undone" if rec.undone else "applied"))
    if code is None and interactive:
        code = input(f"Type the approval code shown with the diff ({len(rec.code)} letters): ")
    if code is not None and code.strip().upper() != rec.code:
        raise RouteError("wrong approval code")

    run_dir, root = Path(rec.run_dir), Path(rec.root)
    drift = [n for n, h in rec.inputs.items() if sha256_file(run_dir / n) != h]
    drift += [p for p, h in rec.sources.items() if sha256_file(root / p) != h]
    if drift:
        raise RouteError("changed since the dry run: " + ", ".join(drift))
    _preflight(rec.changes)  # EVERYTHING is checked before anything is touched

    rdir = _run_dir(run_id, env, platform)
    (rdir / "backup" / "writes").mkdir(parents=True, exist_ok=True)
    done = 0
    try:
        for i, ch in enumerate(rec.changes):
            path, root_i = Path(ch["path"]), Path(ch["root"])
            if ch["action"] == "move-to-backup":
                dest = move_to_backup(path, root=root_i, backup_dir=rdir / "backup" / "moved" / str(i))
                ch["backup"] = dest.relative_to(rdir).as_posix()
            else:
                if ch["sha256_before"] is not None:
                    (rdir / "backup" / "writes" / f"{i}.bak").write_bytes(path.read_bytes())
                rel = _relpath(ch)
                if rel == lockmod.NAME:
                    atomic_write_bytes(path, _refresh_lock(rec).encode("utf-8"), root=root_i, expect_sha256=ch["sha256_before"])
                elif rel == MIRROR:  # byte-identical to the canonical file: CRLF and a BOM stay as rendered
                    atomic_write_bytes(path, ch["new_text"].encode("utf-8"), root=root_i, expect_sha256=ch["sha256_before"])
                else:
                    atomic_write(path, ch["new_text"], root=root_i, expect_sha256=ch["sha256_before"])
                ch["written_sha256"] = sha256_file(path)
            done = i + 1
    except BaseException:
        for j in reversed(range(done)):
            try:
                _revert(rec.changes[j], rdir, "rolled-back", j)
            except (OSError, UnsafePathError):
                pass  # the original failure is the one to report; what could not be restored stays in the backup folder
        raise
    rec.applied = True
    _save(rec, env, platform)
    return [Path(ch["path"]) for ch in rec.changes]


# ------------------------------------------------------------------------------------------ undo
def undo(run_id: str | None, env: Mapping[str, str], platform: str) -> list[Path]:
    if run_id is None:
        runs = state_dir(env, platform) / "runs"
        rec = None
        for d in sorted(runs.iterdir(), reverse=True) if runs.is_dir() else []:
            try:
                cand = _load(d.name, env, platform)
            except RouteError:
                continue
            if cand.applied and not cand.undone:
                rec = cand
                break
        if rec is None:
            raise RouteError("nothing to undo")
    else:
        rec = _load(run_id, env, platform)
        if rec.undone:
            raise RouteError("this run was already undone")
        if not rec.applied:
            raise RouteError("this run was never applied")
    rdir = _run_dir(rec.run_id, env, platform)
    edited = []
    for i, ch in enumerate(rec.changes):
        path, _ = _check_change(ch, True)
        if ch["action"] == "write":
            if sha256_file(path) != ch.get("written_sha256"):
                edited.append(str(path))
        else:
            back = rdir / ch["backup"]
            gone = not os.path.lexists(path) or _later_write(rec.changes, i)
            intact = os.path.lexists(back) and (ch["link"] or sha256_file(back) == ch["sha256_before"])
            if not (gone and intact):
                edited.append(str(path))
    if edited:
        raise UndoRefused("refusing to undo: these files were edited since the run: " + ", ".join(edited))
    errors = []
    for i in reversed(range(len(rec.changes))):
        try:
            _revert(rec.changes[i], rdir, "undone", i)
        except (OSError, UnsafePathError) as e:
            errors.append(f"{rec.changes[i]['path']}: {e}")
    if errors:
        raise UndoRefused("undo was incomplete: " + "; ".join(errors))
    rec.undone = True
    _save(rec, env, platform)
    return [Path(ch["path"]) for ch in rec.changes]


def load_report(run_id: str, env: Mapping[str, str], platform: str) -> str:
    return _load(run_id, env, platform).report_md
