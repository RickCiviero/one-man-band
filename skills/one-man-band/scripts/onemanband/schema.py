"""Schemas for what the model writes. Rules part (spec 7.2): structure, then gate P0, input coverage.

Errors carry a JSON pointer and a gate, and a fixed reason: never a value from the input (a block id of our own is the one exception).
"""

import re
from collections.abc import Collection
from dataclasses import replace
from typing import get_args

from . import literals, markdown, registry, textutil
from .analyze import Analysis
from .batch import model_text
from .evidence import Evidence
from .model import Plan, Rule
from .scope import Scope

Topics = dict  # the parsed topics.json (evidence.topics())

KINDS = frozenset(get_args(Rule.__dataclass_fields__["kind"].type))
MODALITIES = frozenset({"must", "must_not", "should", "should_not", "may", "info"})
SKIP_REASONS = frozenset({"heading", "blank", "decoration", "toc", "meta"})
MAX_RULES, MAX_QUOTE, MAX_STATEMENT, MAX_VALUE = 20_000, 400, 240, 80
OVERLAP = 0.6

_ID = re.compile(r"R[1-9]\d{0,4}")
_TOPIC = re.compile(r"[a-z][a-z0-9-]{1,39}")
# shortcut: a keyword list (spec 8, P7), not a classifier; the model may add safety, this only stops it from removing it
_SAFETY = re.compile(
    r"(?<!\w)(?:secret|credential|password|passphrase|token|api[ -]?key|private key|production|deploy|migration|delet|"
    r"force[ -]push|--force|licen[cs]|security|vulnerab)"
)


class ValidationError(Exception):
    def __init__(self, message: str, pointer: str = "", gate: str | None = None) -> None:
        super().__init__(message)
        self.pointer, self.gate = pointer, gate


def screen_free_text(s: str, *, max_len: int) -> None:
    """Reject what must never reach an output file. The pointer is left to the caller."""
    why = None
    if not isinstance(s, str):
        why = "not text"
    elif len(s) > max_len:
        why = f"longer than {max_len} characters"
    elif textutil.hidden_unicode(s):
        why = "hidden Unicode"
    elif s.count("`") % 2:
        why = "unbalanced backtick"
    elif "\n" in s or "\r" in s:
        why = "a line break"
    elif any(m in s for m in ("<<<", "<!--", "-->")):
        why = "a marker that could open or close a fence or comment"
    elif s.lstrip().startswith("#"):
        why = "a leading #"
    if why:
        raise ValidationError(f"free text rejected: {why}")


def _fail(pointer: str, reason: str, gate: str | None = None) -> ValidationError:
    return ValidationError(reason, pointer, gate)


def _collapse(s: str) -> str:
    return " ".join(s.split())


def _str(v: object, ptr: str, max_len: int, what: str) -> str:
    if not isinstance(v, str) or not v.strip() or len(v) > max_len:
        raise _fail(ptr, f"{what} must be a non-empty text of at most {max_len} characters")
    return v


def _exact(d: object, keys: set[str], ptr: str) -> dict:
    if not isinstance(d, dict) or set(d) != keys:
        raise _fail(ptr, "wrong set of fields")
    return d


def _keys(v: object, topics: Topics, ptr: str) -> dict[str, str]:
    if not isinstance(v, dict) or len(v) > 8:
        raise _fail(ptr, "keys must be an object of at most 8 entries")
    custom = re.compile(topics["custom_key_pattern"])
    out = {}
    for k, val in v.items():
        if not isinstance(k, str) or not isinstance(val, str) or len(k) > 40 or not 0 < len(val) <= MAX_VALUE:
            raise _fail(ptr, "a key or a value has the wrong form")
        spec = topics["keys"].get(k)
        if spec is None:
            ok = custom.fullmatch(k) is not None
            try:
                screen_free_text(val, max_len=MAX_VALUE)
            except ValidationError:
                ok = False
        else:
            ok = val in spec["values"] if "values" in spec else re.fullmatch(spec["pattern"], val) is not None
        if not ok:
            raise _fail(ptr, "a key is not in the catalog, or its value is not allowed")
        out[k] = val
    return out


def _rule(i: int, d: object, topics: Topics, owner: dict, ids: set[str], audiences: set[str]) -> Rule:
    ptr = f"/rules/{i}"
    d = _exact(d, set(Rule.__dataclass_fields__), ptr)
    rid = d["id"]
    if not isinstance(rid, str) or not _ID.fullmatch(rid) or rid in ids:
        raise _fail(f"{ptr}/id", "id must look like R1 to R99999 and be unique")
    ids.add(rid)
    blocks = d["blocks"]
    if not isinstance(blocks, list) or not 0 < len(blocks) <= 50 or len(set(map(str, blocks))) != len(blocks):
        raise _fail(f"{ptr}/blocks", "blocks must be a list of 1 to 50 distinct ids")
    if not all(isinstance(b, str) and b in owner for b in blocks):
        raise _fail(f"{ptr}/blocks", "a cited block does not exist")
    if len({owner[b][0].id for b in blocks}) != 1:
        raise _fail(f"{ptr}/blocks", "the blocks of one rule must come from one file")
    file = owner[blocks[0]][0]
    quote = _str(d["quote"], f"{ptr}/quote", MAX_QUOTE, "quote")
    if _collapse(quote) not in _collapse(" ".join(owner[b][2] for b in blocks)):
        raise _fail(f"{ptr}/quote", "the quote is not verbatim text of the cited blocks")
    stmt = _str(d["statement"], f"{ptr}/statement", MAX_STATEMENT, "statement")
    try:
        screen_free_text(stmt, max_len=MAX_STATEMENT)
    except ValidationError as e:
        raise _fail(f"{ptr}/statement", str(e)) from None
    if not isinstance(d["kind"], str) or d["kind"] not in KINDS:
        raise _fail(f"{ptr}/kind", "unknown kind")
    topic = d["topic"]
    if not isinstance(topic, str) or not _TOPIC.fullmatch(topic):
        raise _fail(f"{ptr}/topic", "topic must be lower-case words joined by hyphens")
    keys = _keys(d["keys"], topics, f"{ptr}/keys")
    if not isinstance(d["modality"], str) or d["modality"] not in MODALITIES:
        raise _fail(f"{ptr}/modality", "unknown modality")
    if d["modality"] == "must_not" and not textutil.has_negation(quote):
        raise _fail(f"{ptr}/modality", "must_not needs a negation in the quote")
    scope = None
    if d["scope"] is not None:
        g = d["scope"]
        if not isinstance(g, list) or not 0 < len(g) <= 16 or not all(isinstance(x, str) and 0 < len(x) <= 200 for x in g):
            raise _fail(f"{ptr}/scope", "scope must be null or a list of 1 to 16 globs")
        try:
            scope = Scope(frozenset(g)).normalized()
        except ValueError:
            raise _fail(f"{ptr}/scope", "a glob cannot be read") from None
        if not file.scope.covers(scope):
            raise _fail(f"{ptr}/scope", "a rule may only narrow the scope of its file")
    aud = d["audience"]
    if aud != "all":
        if not isinstance(aud, list) or not aud or not all(isinstance(a, str) and a in audiences for a in aud):
            raise _fail(f"{ptr}/audience", 'audience must be "all" or a list of known tools')
        aud = tuple(aud)
    if not isinstance(d["safety"], bool):
        raise _fail(f"{ptr}/safety", "safety must be true or false")
    safety = d["safety"] or _SAFETY.search(textutil.normalize(quote + " " + stmt)) is not None
    return Rule(rid, tuple(blocks), quote, stmt, d["kind"], topic, keys, d["modality"], scope, aud, safety)


def _bare_fence(s: str) -> bool:
    """A fence marker line with no info string, or only a bare language word."""
    return re.fullmatch(r"[\w+#.-]*", s.strip("`~ 	")) is not None


def _p0(block, quotes: list[str]) -> None:
    """Every sentence of a cited block is mostly in the quotes, and every literal is in one of them."""
    union_text = _collapse(" ".join(quotes))
    union = frozenset().union(*(textutil.tokens(q) for q in quotes))
    for s in markdown.block_sentences(block):
        if block.type in ("code", "table"):
            if _collapse(s) not in union_text and not (s.startswith(("```", "~~~")) and _bare_fence(s)):
                raise _fail("/rules", f"block {block.id}: a line is not quoted exactly", "P0")
            continue
        t = textutil.tokens(s)
        if t and len(t & union) / len(t) < OVERLAP:
            raise _fail("/rules", f"block {block.id}: a sentence is not covered by the quotes", "P0")
    for lit in literals.extract(block.text):
        if not any(literals.contains(q, lit) for q in quotes):
            raise _fail("/rules", f"block {block.id}: a literal is not in the quotes", "P0")


def validate_rules(obj: object, *, inv, topics: Topics) -> tuple[list[Rule], dict[str, str]]:
    """The rules, and the skipped blocks with their reasons. Raises ValidationError."""
    d = _exact(obj, {"rules", "skipped"}, "")
    if not isinstance(d["rules"], list) or not isinstance(d["skipped"], list) or len(d["rules"]) > MAX_RULES or len(d["skipped"]) > 10 * MAX_RULES:
        raise _fail("", "rules and skipped must be lists of a sane size")
    owner = {b.id: (f, b, model_text(b.text)) for f in inv.files for b in f.blocks}
    audiences, ids = set(registry.shipped().ids()), set()
    rules = [_rule(i, r, topics, owner, ids, audiences) for i, r in enumerate(d["rules"])]
    skipped: dict[str, str] = {}
    for i, s in enumerate(d["skipped"]):
        ptr = f"/skipped/{i}"
        s = _exact(s, {"block", "reason"}, ptr)
        if not isinstance(s["block"], str) or s["block"] not in owner or s["block"] in skipped:
            raise _fail(f"{ptr}/block", "an unknown or repeated block")
        if not isinstance(s["reason"], str) or s["reason"] not in SKIP_REASONS:
            raise _fail(f"{ptr}/reason", "unknown reason")
        skipped[s["block"]] = s["reason"]
    cited: dict[str, list[str]] = {}
    for r in rules:
        for b in r.blocks:
            cited.setdefault(b, []).append(r.quote)
    for bid, (_, block, mt) in owner.items():
        if bid in cited and bid in skipped:
            raise _fail("/skipped", f"block {bid} is both cited and skipped", "P0")
        if bid in skipped:
            if block.type != "heading" and literals.extract(mt):
                raise _fail("/skipped", f"block {bid}: a skipped block holds a literal", "P0")
        elif bid in cited:
            _p0(replace(block, text=mt), cited[bid])
        else:
            raise _fail("/rules", f"block {bid} is neither cited nor skipped", "P0")
    return rules, skipped


# ------------------------------------------------------------------------------------------------------------------------------------ plan

CLASSES = ("scope", "audience", "nested", "evidence", "divergent", "genuine")  # least to most strict
DROP_REASONS = frozenset({"stale", "enforced", "inventory", "tool-not-selected"})
LOSSLESS_DROPS = frozenset({"stale", "tool-not-selected"})
MAX_QUESTION = 160
_CUES = (
    "instead of", "replaced", "replaces", "replacing", "migrated from", "moved from", "switched from", "no longer",
    "invece di", "sostituito", "sostituisce", "en lugar de", "reemplaza", "au lieu de", "remplace", "statt", "ersetzt",
)  # shortcut: a fixed list in the five supported languages (spec 5.4); the model proposes, the cue only has to be there
_CUE = re.compile(r"(?<!\w)(?:" + "|".join(sorted(map(re.escape, _CUES), key=len, reverse=True)) + r")(?!\w)")
_BLOCK = re.compile(r"F[1-9]\d{0,5}:B[1-9]\d{0,6}")


def _list(v: object, ptr: str) -> list:
    if not isinstance(v, list) or len(v) > MAX_RULES:
        raise _fail(ptr, "must be a list of a sane size")
    return v


def _ids(v: object, ptr: str, known: set[str], what: str, *, low: int = 0, high: int = 50) -> list[str]:
    if not isinstance(v, list) or not low <= len(v) <= high or not all(isinstance(x, str) and x in known for x in v) or len(set(v)) != len(v):
        raise _fail(ptr, f"{what} must be a list of {low} to {high} distinct known ids")
    return v


def _loose(d: object, need: set[str], maybe: set[str], ptr: str) -> dict:
    if not isinstance(d, dict) or not need <= set(d) <= need | maybe:
        raise _fail(ptr, "wrong set of fields")
    return d


def _conflict_entry(i: int, d: object, c, by_id: dict[str, Rule], eids: dict[str, Evidence]) -> dict:
    ptr = f"/conflicts/{i}"
    d = _loose(d, {"id", "class", "winner", "losers", "evidence"}, {"question", "options"}, ptr)
    cls, cand = d["class"], c.candidate_class
    if not isinstance(cls, str) or cls not in (*CLASSES, "superseded"):
        raise _fail(f"{ptr}/class", "unknown class")
    # superseded is a proposal the cue backs up, and spec 7.2 lets it relax only an evidence (or superseded) candidate
    if (cand not in ("evidence", "superseded")) if cls == "superseded" else (CLASSES.index(cls) < CLASSES.index(cand)):
        raise _fail(f"{ptr}/class", "a class may only become stricter than the candidate class")
    members = set(c.rules)
    win = d["winner"]
    if not isinstance(win, str) or win not in members:
        raise _fail(f"{ptr}/winner", "the winner must be a rule of the conflict")
    losers = _ids(d["losers"], f"{ptr}/losers", members - {win}, "losers", low=1)
    if set(losers) | {win} != members:
        raise _fail(f"{ptr}/losers", "the winner and the losers must be all the rules of the conflict")
    ev = _ids(d["evidence"], f"{ptr}/evidence", set(eids), "evidence", high=20)
    if any(by_id[win].keys.get(eids[e].key) != eids[e].value for e in ev):
        raise _fail(f"{ptr}/evidence", "evidence must match a key of the winner")
    if cls == "evidence" and not ev:
        raise _fail(f"{ptr}/evidence", "an evidence class needs evidence")
    if cls == "superseded":
        quote = textutil.normalize(by_id[win].quote)
        vals = {textutil.normalize(by_id[x].keys[c.key]) for x in losers if c.key and c.key in by_id[x].keys}
        if not _CUE.search(quote) or not any(v and re.search(rf"(?<!\w){re.escape(v)}(?!\w)", quote) for v in vals):
            raise _fail(f"{ptr}/class", "superseded needs a supersession cue and the loser's value in the winner's quote")
    if cls in ("divergent", "genuine") or d.get("question") is not None or d.get("options") is not None:
        q, opts = d.get("question"), d.get("options")
        try:
            if not isinstance(q, str) or not q.strip():
                raise ValidationError("a question is needed")
            screen_free_text(q, max_len=MAX_QUESTION)
        except ValidationError as e:
            raise _fail(f"{ptr}/question", str(e)) from None
        if not isinstance(opts, list) or not 2 <= len(opts) <= 4 or len(set(map(str, opts))) != len(opts):
            raise _fail(f"{ptr}/options", "options must be 2 to 4 distinct entries")
        if not all(isinstance(o, str) and (o == "custom" or o in members) for o in opts):
            raise _fail(f"{ptr}/options", 'an option must be a rule of the conflict or "custom"')
    return d


def validate_plan(obj: object, *, analysis: Analysis, rules: list[Rule], evidence: list[Evidence], mode: str, selected: Collection[str] = ()) -> Plan:
    """The plan, checked against the analysis it answers (spec 7.2). Raises ValidationError."""
    d = _exact(obj, {"version", "merges", "conflicts", "drops", "private", "verbatim"}, "")
    if d["version"] != 1 or isinstance(d["version"], bool):
        raise _fail("/version", "unknown version")
    if mode not in ("lossless", "lean"):
        raise _fail("", "unknown mode")
    by_id = {r.id: r for r in rules}
    eids = {e.id: e for e in evidence}

    cons = {c.id: c for c in analysis.conflicts}
    entries = _list(d["conflicts"], "/conflicts")
    if sorted(e["id"] if isinstance(e, dict) and isinstance(e.get("id"), str) else "" for e in entries) != sorted(cons):
        raise _fail("/conflicts", "the plan must answer every conflict of the analysis exactly once")
    conflicts = [_conflict_entry(i, e, cons[e["id"]], by_id, eids) for i, e in enumerate(entries)]

    merges, seen = [], set()
    clusters = [set(c.rules) for c in analysis.clusters]
    for i, m in enumerate(_list(d["merges"], "/merges")):
        m = _exact(m, {"id", "rules"}, f"/merges/{i}")
        if not isinstance(m["id"], str) or not re.fullmatch(r"M[1-9]\d{0,4}", m["id"]) or m["id"] in seen:
            raise _fail(f"/merges/{i}/id", "id must look like M1 and be unique")
        seen.add(m["id"])
        ids = _ids(m["rules"], f"/merges/{i}/rules", set(by_id), "rules", low=2)
        if not any(set(ids) <= c for c in clusters):
            raise _fail(f"/merges/{i}/rules", "a merge must stay within one cluster")
        merges.append(m)

    drops, dropped = [], set()
    for i, x in enumerate(_list(d["drops"], "/drops")):
        ptr = f"/drops/{i}"
        x = _exact(x, {"rule", "reason", "evidence"}, ptr)
        rid, why = x["rule"], x["reason"]
        if not isinstance(rid, str) or rid not in by_id or rid in dropped:
            raise _fail(f"{ptr}/rule", "an unknown or repeated rule")
        dropped.add(rid)
        if not isinstance(why, str) or why not in DROP_REASONS or (mode == "lossless" and why not in LOSSLESS_DROPS):
            raise _fail(f"{ptr}/reason", "this reason is not allowed in this mode")
        ev = _ids(x["evidence"], f"{ptr}/evidence", set(eids), "evidence", high=20)
        proof = {"stale": rid in analysis.stale, "enforced": rid in analysis.enforced_by, "inventory": True,
                 "tool-not-selected": by_id[rid].audience != "all" and not set(by_id[rid].audience) & set(selected)}[why]
        if not proof or (why == "enforced" and not set(ev) <= set(analysis.enforced_by[rid])):
            raise _fail(ptr, "the analysis does not support this drop")
        drops.append(x)

    private = []
    for i, x in enumerate(_list(d["private"], "/private")):
        x = _exact(x, {"rule", "surface"}, f"/private/{i}")
        r = by_id.get(x["rule"]) if isinstance(x["rule"], str) else None
        if r is None or r.audience == "all" or x["surface"] not in r.audience:
            raise _fail(f"/private/{i}", "a private rule needs a tool audience that names the surface")
        private.append(x)

    cited = {b for r in rules for b in r.blocks}
    verbatim = []
    for i, x in enumerate(_list(d["verbatim"], "/verbatim")):
        x = _exact(x, {"block"}, f"/verbatim/{i}")
        if not isinstance(x["block"], str) or not _BLOCK.fullmatch(x["block"]) or x["block"] not in cited:
            raise _fail(f"/verbatim/{i}/block", "a block that no rule cites")
        verbatim.append(x)
    return Plan(merges, conflicts, drops, private, verbatim)
