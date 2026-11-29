"""Owner decisions (spec 7.4, 7.5): the open questions of a plan, answers with a stable signature, and the non-interactive gate.

Prompts are built from the statements the schema already screened and from our own words, never from source text. Everything is stored in the
run directory: `questions.json` (what to ask) and `decisions.json` (what the owner answered).
"""

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from . import lock, textutil
from .analyze import Analysis
from .model import Plan, Rule
from .safe_io import atomic_write, read_text, sha256_file
from .schema import ValidationError, screen_free_text

MAX_TEXT = 240
Kind = Literal["conflict", "drops", "widening", "imports", "verbatim", "surfaces", "claude-glue"]


@dataclass(frozen=True)
class Option:
    id: str
    label: str


@dataclass(frozen=True)
class Question:
    id: str
    kind: Kind
    prompt: str
    options: list[Option]
    default: str | None  # None: the owner must answer
    signature: str


@dataclass(frozen=True)
class Decision:
    question: str
    choice: str
    text: str | None
    signature: str


def _hash(r: Rule) -> str:
    return hashlib.sha256(textutil.normalize(r.quote).encode()).hexdigest()


def _sig(kind: str, key: str | None, values, rules: list[Rule]) -> str:
    scopes = sorted({",".join(sorted(r.scope.globs)) if r.scope else "" for r in rules})
    doc = [kind, key, sorted(textutil.normalize(v) for v in values), scopes, sorted(_hash(r) for r in rules)]
    return hashlib.sha256(json.dumps(doc, ensure_ascii=False).encode()).hexdigest()


def _opts(*pairs: tuple[str, str]) -> list[Option]:
    return [Option(i, label) for i, label in pairs]


def _conflict_questions(plan: Plan, analysis: Analysis, by_id: dict[str, Rule]) -> list[Question]:
    cons = {c.id: c for c in analysis.conflicts}
    out, batch = [], []
    for c in plan.conflicts:
        members = [by_id[i] for i in (c["winner"], *c["losers"])]
        safety = any(by_id[i].safety for i in c["losers"])
        if not (safety or c["class"] in ("divergent", "genuine", "superseded")):
            if c["class"] == "evidence":
                batch.append(c)
            continue
        ids = c.get("options") or [c["winner"], *c["losers"]]
        label = lambda i: "Something else (type it)" if i == "custom" else by_id[i].statement  # noqa: E731
        prompt = c.get("question") or f"Rules disagree{' and one is a safety rule' if safety else ''}: which one stands?"
        default = None if safety or c["class"] != "superseded" else c["winner"]
        cc = cons[c["id"]]
        out.append(Question(c["id"], "conflict", prompt, _opts(*((i, label(i)) for i in ids)), default,
                            _sig("conflict", cc.key, cc.values, members)))
    if batch:  # spec 7.2 C4: the evidence-class conflicts are confirmed once, as a batch
        rs = [by_id[i] for c in batch for i in (c["winner"], *c["losers"])]
        lines = "; ".join(f"{by_id[c['winner']].statement} wins" for c in batch)
        out.append(Question("conflicts-evidence", "conflict", f"The repository settles {len(batch)} disagreement(s): {lines}",
                            _opts(("apply", "Follow the evidence"), ("review", "I will decide each one")), "apply",
                            _sig("conflict", "evidence-batch", [c["id"] for c in batch], rs)))
    return out


def questions(
    plan: Plan, analysis: Analysis, rules: list[Rule], *, previous: list[dict] | None = None, claude_unknown: bool = False
) -> list[Question]:
    by_id = {r.id: r for r in rules}
    qs = _conflict_questions(plan, analysis, by_id)

    safe = [d for d in plan.drops if not by_id[d["rule"]].safety]
    for d in plan.drops:
        if by_id[d["rule"]].safety:  # P7: a safety rule is never dropped by the plan alone
            r = by_id[d["rule"]]
            qs.append(Question(f"drop-{r.id}", "drops", f"Drop the safety rule \"{r.statement}\"?", _opts(("drop", "Drop it"), ("keep", "Keep it")),
                               None, _sig("drops", d["reason"], [r.statement], [r])))
    if safe:
        rs = [by_id[d["rule"]] for d in safe]
        lossless = all(d["reason"] in ("stale", "tool-not-selected") for d in safe)
        lines = "; ".join(f"{r.statement} ({d['reason']})" for r, d in zip(rs, safe, strict=True))
        qs.append(Question("drops", "drops", f"Drop {len(rs)} rule(s): {lines}", _opts(("apply", "Drop them"), ("keep", "Keep them")),
                           "apply" if lossless else "keep", _sig("drops", "batch", [d["reason"] for d in safe], rs)))
    if analysis.widening:
        rs = [by_id[i] for i in analysis.widening if i in by_id]
        tools = sorted({s for i in analysis.widening for s in analysis.widening[i]})
        qs.append(Question("widening", "widening", f"{len(rs)} rule(s) will now also apply to {', '.join(tools)}.",
                           _opts(("shared", "Keep them shared"), ("review", "Review one by one"), ("private", "Keep them tool-only")), "shared",
                           _sig("widening", "batch", tools, rs)))
    for n, (src, target, est) in enumerate(analysis.imports, 1):
        qs.append(Question(f"imports-{n}", "imports", f"{src} imports {target} (about {est:,} est. tokens) into every session.",
                           _opts(("keep", "Keep the import"), ("pointer", "Make it a pointer")), "keep", _sig("imports", target, [src], [])))
    for n, v in enumerate(plan.verbatim, 1):
        owners = [r for r in rules if v["block"] in r.blocks]
        qs.append(Question(f"verbatim-{n}", "verbatim", f"Copy block {v['block']} byte for byte?",
                           _opts(("pin", "Pin it"), ("summarise", "Let it be summarised")), "pin", _sig("verbatim", v["block"], [], owners)))
    if claude_unknown:
        qs.append(Question("claude-glue", "claude-glue", "Which Claude Code versions does the team use? This sets how CLAUDE.md points at AGENTS.md.",
                           _opts(("import", "A CLAUDE.md that imports AGENTS.md"), ("copy", "A CLAUDE.md with the same text")), "import",
                           _sig("claude-glue", None, [], [])))
    if previous:  # an answer from an earlier run becomes the default, so the question is no longer open
        # a safety-rule drop is always asked again: a stored (or forged) lock answer never closes it (P7)
        got = reuse(previous, [q for q in qs if not q.id.startswith("drop-")])
        qs = [_with_default(q, got[q.id].choice) if q.id in got and got[q.id].choice != "custom" else q for q in qs]
    return qs


def _with_default(q: Question, choice: str) -> Question:
    return Question(q.id, q.kind, q.prompt, q.options, choice, q.signature)


def reuse(previous: list[dict], questions: list[Question]) -> dict[str, Decision]:
    """An equal signature reuses the stored decision, as long as its choice is still one of the options."""
    old = {p["signature"]: p for p in previous if isinstance(p, dict) and isinstance(p.get("signature"), str)}
    out = {}
    for q in questions:
        p = old.get(q.signature)
        if p and p.get("choice") in {o.id for o in q.options}:
            out[q.id] = Decision(q.id, p["choice"], p.get("text"), q.signature)
    return out


# ----------------------------------------------------------------------------------------------------------------------------- run directory


def _write(run_dir: Path, name: str, doc) -> None:
    p = run_dir / name
    atomic_write(p, json.dumps(doc, indent=1) + "\n", root=run_dir, expect_sha256=sha256_file(p))


def _load(run_dir: Path, name: str) -> list[dict]:
    try:
        doc = json.loads(read_text(run_dir / name))
    except (OSError, ValueError):
        return []
    return doc if isinstance(doc, list) else []


def save_questions(run_dir: Path, qs: list[Question]) -> None:
    _write(run_dir, "questions.json", [asdict(q) for q in qs])


def load_questions(run_dir: Path) -> list[Question]:
    docs = _load(run_dir, "questions.json")
    return [Question(d["id"], d["kind"], d["prompt"], [Option(**o) for o in d["options"]], d["default"], d["signature"]) for d in docs]


def lock_decisions(root: Path) -> list[dict]:
    """The decisions an earlier run stored in the project's lock (spec 7.4), to reuse as `previous`. None when there is no valid lock."""
    try:
        return list(lock.load(Path(root) / lock.NAME).decisions)
    except (OSError, ValueError):
        return []


def decisions(run_dir: Path) -> list[dict]:
    return _load(run_dir, "decisions.json")


def record(run_dir: Path, qid: str, choice: str, text: str | None = None) -> Decision:
    q = next((q for q in load_questions(run_dir) if q.id == qid), None)
    if q is None:
        raise ValueError(f"no such question: {qid}")
    if choice not in {o.id for o in q.options}:
        raise ValueError(f"{choice} is not an option of {qid}")
    if (choice == "custom") != (text is not None):
        raise ValueError("--text goes with the choice custom, and only with it")
    if text is not None:
        try:
            screen_free_text(text, max_len=MAX_TEXT)
        except ValidationError as e:
            raise ValueError(str(e)) from None
    d = Decision(qid, choice, text, q.signature)
    _write(run_dir, "decisions.json", [x for x in decisions(run_dir) if x.get("question") != qid] + [asdict(d)])
    return d


def answers(run_dir: Path, qs: list[Question]) -> dict[str, dict]:
    """The stored decisions that still answer their question: same signature, and the choice is still an option."""
    byq = {d.get("question"): d for d in decisions(run_dir)}
    return {q.id: d for q in qs if (d := byq.get(q.id)) and d.get("signature") == q.signature and d.get("choice") in {o.id for o in q.options}}


def effective(run_dir: Path) -> dict[str, Decision]:
    """question id -> the answer that stands: the stored one, else the question's default. A question with neither is left out."""
    qs = load_questions(run_dir)
    got = answers(run_dir, qs)
    out = {}
    for q in qs:
        if q.id in got:
            out[q.id] = Decision(q.id, got[q.id]["choice"], got[q.id].get("text"), q.signature)
        elif q.default is not None:
            out[q.id] = Decision(q.id, q.default, None, q.signature)
    return out


def open_questions(run_dir: Path) -> list[Question]:
    qs = load_questions(run_dir)
    done = answers(run_dir, qs)
    return [q for q in qs if q.default is None and q.id not in done]


def gate(run_dir: Path, *, tty: bool) -> int:
    """0 when nothing is open. Otherwise list the open questions: exit 5 when no one can answer, exit 1 on a terminal."""
    opened = open_questions(run_dir)
    for q in opened:
        print(f"{q.id}: {q.prompt} [{', '.join(o.id for o in q.options)}]")
    return 0 if not opened else 1 if tty else 5
