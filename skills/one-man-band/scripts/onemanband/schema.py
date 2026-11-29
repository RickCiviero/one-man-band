"""Schemas for what the model writes. Rules part (spec 7.2): structure, then gate P0, input coverage.

Errors carry a JSON pointer and a gate, and a fixed reason: never a value from the input (a block id of our own is the one exception).
"""

import re
from dataclasses import replace
from typing import get_args

from . import literals, markdown, registry, textutil
from .batch import model_text
from .model import Rule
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
