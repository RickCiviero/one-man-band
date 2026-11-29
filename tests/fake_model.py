"""A deterministic stand-in for the model in the end-to-end tests. It reads what `preview` prints, never a project file, and writes the three JSON
documents the protocol asks for (rules, plan, draft) and the answers to the questions. Same input, same output; stdlib only (plus the product's own
text helpers, so its sentences and cue words are the ones the gates use).

Rules: one per sentence of a block (a line of a code block or a table), the sentence as the verbatim quote; topic and catalog keys from a keyword table.
Plan: every conflict of the analysis, the first rule the winner; each `divergent` and `genuine` one is asked (an `evidence` or `nested` candidate is asked too, as
`genuine`: a class may only become stricter, and the fake cannot tell which side of such a conflict a folder narrows). Answers: the first option of every question. Draft: one item per distinct text and scope, every rule that
no answer superseded carried, every literal copied because the item is the quote.
"""

import re

from onemanband import textutil
from onemanband.scope import Scope

_FILE = re.compile(r"### file (F\d+) (.*) \| kind (.*) \| scope (.*) \| loaded-by (.*) \| blocks \d+")
_BLOCK = re.compile(r"\[(F\d+:B\d+) (\S+) L\d+-\d+\]")
_BARE_FENCE = re.compile(r"[`~]{3,}[\w+#.-]*")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d{1,9}[.)])\s+")
_BARE = re.compile(r"[\s\-=*_|:]*")
_IMPORT = re.compile(r"(?<!\w)@[\w./-]+")
SCOPED_HEADINGS = ("Scoped rules", "Regole per percorso", "Reglas con alcance", "Règles par périmètre", "Regeln nach Pfad")  # what render writes

# (regex over the lower-cased sentence, topic): the first hit names the topic
TOPICS = (
    (r"\b(?:test|tests|vitest|jest|pytest|mocha)\b", "testing"),
    (r"\b(?:commit|push|branch|pull request|git)\b|\bforz", "git"),
    (r"\b(?:secret|secrets|token|password|credential|credentials|deploy|\.env)\b", "security"),
    (r"\b(?:indent|indentation|tabs?|spaces?|quotes?|semicolons?|format|lint|prettier|eslint|naming|style)\b|indentazione", "style"),
    (r"\b(?:pnpm|npm|yarn|bun|package|packages|pacchetti)\b", "packages"),
    (r"\b(?:typescript|exports?|esportazioni|imports?|strict|any)\b", "typescript"),
    (r"\b(?:english|italian|italiano|language|reply|rispondi|respond)\b", "language"),
)
SECTION_OF = {"testing": "testing", "git": "git", "security": "security", "style": "conventions", "packages": "commands", "typescript": "conventions",
              "language": "conventions"}
# (regex, key, value or None for the first group): the first hit of each key counts
KEYS = (
    (r"\btabs?\b", "indent", "tab"),
    (r"\b([248])[- ]spaces?\b", "indent", None),
    (r"\bsingle quotes?\b", "quotes", "single"),
    (r"\bdouble quotes?\b", "quotes", "double"),
    (r"\b(pnpm|npm|yarn|bun)\b", "package-manager", None),
    (r"\b(vitest|jest|mocha|pytest)\b", "test-runner", None),
    (r"\b(prettier|biome|black|ruff)\b", "formatter", None),
    (r"\b(eslint)\b", "linter", None),
    (r"\bconventional commits?\b", "commit-style", "conventional"),
)


def _clean(s: str) -> str:
    """A statement the schema accepts: one line, no marker that could open a fence or a comment, balanced backticks, no leading #."""
    s = _IMPORT.sub(lambda m: m.group()[1:], _BULLET.sub("", s))  # "See @README.md" becomes a mention: carrying the import would add a file to every session
    s = s.replace("<<<", "").replace("<!--", "").replace("-->", "").strip()
    if s.count("`") % 2:
        s = s.replace("`", "")
    return s if not s.startswith("#") else "Note: " + s


def parse_batches(texts: list[str]) -> list[dict]:
    """The files of the batches as {id, path, kind, scope: [globs], blocks: [{id, type, text}]}. A file split over two batches comes back whole."""
    files: dict[str, dict] = {}
    cur = blk = None
    for text in texts:
        for line in text.splitlines():
            if m := _FILE.fullmatch(line):
                cur = files.setdefault(m[1], {"id": m[1], "path": m[2], "kind": m[3], "scope": [] if m[4] == "unusable" else m[4].split(", "), "blocks": []})
                blk = None
            elif cur is not None and (m := _BLOCK.fullmatch(line)):
                blk = {"id": m[1], "type": m[2], "text": []}
                cur["blocks"].append(blk)
            elif blk is not None and line.startswith("|"):
                blk["text"].append(line[2:])
            elif line.startswith("<<<"):
                blk = None
    for f in files.values():
        for b in f["blocks"]:
            b["text"] = "\n".join(b["text"])
    return list(files.values())


def _sentences(b: dict) -> list[str]:
    if b["type"] in ("code", "table"):
        return [ln.strip() for ln in b["text"].split("\n") if ln.strip() and not _BARE_FENCE.fullmatch(ln.strip())]
    return textutil.sentences(b["text"])


def _topic(low: str) -> str:
    return next((t for rx, t in TOPICS if re.search(rx, low)), "general")


def _keys(low: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for rx, key, val in KEYS:
        if key not in out and (m := re.search(rx, low)):
            out[key] = val or m.group(1)
    return out


def extract_rules(texts: list[str]) -> dict:
    rules, skipped = [], []
    for f in parse_batches(texts):
        scoped, globs = False, None  # under the `Scoped rules` heading of a canonical file, `### \`glob\`` narrows the rules that follow
        for b in f["blocks"]:
            if b["type"] == "heading":
                level, title = len(b["text"]) - len(b["text"].lstrip("#")), b["text"].lstrip("#").strip()
                if level <= 2:
                    scoped, globs = title in SCOPED_HEADINGS, None
                elif scoped and level == 3:
                    globs = re.findall(r"`([^`]+)`", title) or None
            sents = [s for s in _sentences(b) if not _BARE.fullmatch(s)]
            if b["type"] == "heading" or not sents:
                skipped.append({"block": b["id"], "reason": "heading" if b["type"] == "heading" else "decoration"})
                continue
            for s in sents:
                low = s.lower()
                mod = textutil.modality(s)
                if mod == "must_not" and not textutil.has_negation(s):
                    mod = "must"  # the schema wants a negation in the quote of a must_not rule
                stmt = _clean(s)
                assert 0 < len(stmt) <= 240 and len(s) <= 400, f"{b['id']}: a sentence too long for the fake model"
                rules.append({
                    "id": f"R{len(rules) + 1}", "blocks": [b["id"]], "quote": s, "statement": stmt,
                    "kind": "command" if "`" in s else "convention", "topic": _topic(low), "keys": _keys(low), "modality": mod,
                    "scope": globs if scoped else None, "audience": "all", "safety": False,
                })
    return {"rules": rules, "skipped": skipped}


def make_plan(analysis: dict) -> dict:
    """Every conflict answered; the first rule wins. `divergent`, `genuine` and (as `genuine`) `evidence` and `nested` ones carry a question."""
    out = []
    for c in analysis["conflicts"]:
        cls = "genuine" if c["class"] in ("evidence", "nested") else c["class"]  # asking more is allowed: a class may only become stricter
        e = {"id": c["id"], "class": cls, "winner": c["rules"][0], "losers": c["rules"][1:], "evidence": []}
        if cls in ("divergent", "genuine"):
            e["question"] = f"Conflict {c['id']}: which rule stands?"
            e["options"] = c["rules"][:4]
        out.append(e)
    return {"version": 1, "merges": [], "conflicts": out, "drops": [], "private": [], "verbatim": []}


def first_options(questions: list[dict]) -> dict[str, str]:
    """question id -> the id of its first option: how the fake owner answers."""
    return {q["id"]: q["options"][0]["id"] for q in questions}


def make_draft(rules: dict, plan: dict, questions: list[dict], files: list[dict]) -> dict:
    """`questions`: the JSON of `decide --list --json` after the answers. `files`: `parse_batches` of the batches (for the scope of each rule)."""
    owner = {b["id"]: f for f in files for b in f["blocks"]}
    answer = {q["id"]: (q["answer"] or {}).get("choice") or q["default"] for q in questions}
    superseded = set()
    for c in plan["conflicts"]:
        if c["id"] in answer:  # asked: the owner's choice stands, the others are superseded
            superseded |= {c["winner"], *c["losers"]} - {answer[c["id"]]}
    seen: dict[tuple, dict] = {}
    for r in rules["rules"]:
        if r["id"] in superseded:
            continue
        scope = Scope(frozenset(r["scope"] or owner[r["blocks"][0]]["scope"])).normalized()
        key = (textutil.normalize(r["statement"]), scope)
        if key in seen:
            seen[key]["rules"].append(r["id"])
        else:
            seen[key] = {"text": r["statement"], "rules": [r["id"]], "modality": textutil.modality(r["statement"]), "section": SECTION_OF.get(r["topic"], "notes"),
                         "scope": scope}
    sections: dict[str, list[dict]] = {}
    scoped: dict[tuple[str, ...], list[dict]] = {}
    order = sorted(seen.items(), key=lambda kv: (kv[0][0], sorted(kv[0][1].globs)))  # sorted: the same rules give the same file in any order
    for n, ((_, scope), it) in enumerate(order, 1):
        item = {"id": f"I{n}", "text": it["text"], "rules": it["rules"], "modality": it["modality"]}
        (sections.setdefault(it["section"], []) if scope == Scope.ROOT else scoped.setdefault(tuple(sorted(scope.globs)), [])).append(item)
    return {
        "version": 1, "sections": [{"name": k, "items": v} for k, v in sections.items()],
        "scoped": [{"globs": list(g), "items": v} for g, v in sorted(scoped.items())], "tool_notes": [], "private": {}, "verbatim": [],
    }
