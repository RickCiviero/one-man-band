"""Analysis (spec 7): clusters, conflict candidates, precedence simulation, widening and risky directives. Deterministic: no model, no subprocess.

Reads only through the safe readers (`.git/config` and the README, as text). `to_json` holds ids, statements the schema already screened, and
counts: never a quote or any other source text.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import evidence as ev
from . import registry, textutil
from .model import Cluster, Conflict, Rule, SourceFile
from .scan import Inventory
from .scope import Scope
from .surfaces import LOADING

NEAR = 0.8  # token Jaccard of a near cluster
FLIP = 0.6  # token Jaccard (modal and negation words removed) of a polarity flip
BIG_IMPORT = 1000  # est. tokens from which an `@` import is reported
MAX_PER_TOPIC = 2000  # shortcut: pairwise comparison is O(n^2) per topic, so a topic over this size is not compared; upgrade with an index
# What a repository already enforces on its own (lean mode, spec 7.5); only a strong piece of evidence counts.
ENFORCEABLE = frozenset({"formatter", "linter", "indent", "quotes", "semicolons", "line-length", "type-checker"})
_POSITIVE, _NEGATIVE = {"must", "should"}, {"must_not", "should_not"}
_MODAL = frozenset("always never not no must should avoid dont don't do prefer".split())
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish"})
_PUNCT = "`'\"()[]<>,;.:"


@dataclass
class Analysis:
    clusters: list[Cluster] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    stale: dict[str, tuple[str, ...]] = field(default_factory=dict)  # rule -> finding codes of evidence.stale_refs
    enforced_by: dict[str, tuple[str, ...]] = field(default_factory=dict)  # rule -> evidence ids (lean mode may drop it)
    risky: dict[str, tuple[str, ...]] = field(default_factory=dict)  # rule -> names of RISKY
    widening: dict[str, tuple[str, ...]] = field(default_factory=dict)  # rule -> surfaces it gains once consolidated
    imports: list[tuple[str, str, int]] = field(default_factory=list)  # (importing file, target, est. tokens) of the large ones
    duplicate_share: float = 0.0  # share of the always-on tokens of the selected surfaces that are loaded twice
    statements: dict[str, str] = field(default_factory=dict)


# ------------------------------------------------------------------------------------------------------------------------------ risky directives


def _words(t: str) -> list[str]:
    return [w.strip(_PUNCT) for w in t.split()]


def _pipe_shell(t: str, _h) -> bool:
    for line in t.split("\n"):
        parts = line.split("|")
        for a, b in zip(parts, parts[1:], strict=False):
            if {"curl", "wget"} & set(_words(a)):
                w = _words(b)
                if w and w[0] == "sudo":
                    w = w[1:]
                if w and w[0] in _SHELLS:
                    return True
    return False


def _rm_rf(t: str, _h) -> bool:
    w = _words(t)
    for i, x in enumerate(w):
        if x != "rm":
            continue
        flags = ""
        for y in w[i + 1 : i + 5]:
            if y.startswith("--"):
                flags += {"--recursive": "r", "--force": "f"}.get(y, "")
            elif y.startswith("-"):
                flags += y[1:]
            else:
                break
        if "r" in flags and "f" in flags:
            return True
    return False


def _chmod(t: str, _h) -> bool:
    w = _words(t)
    return any(x == "chmod" and {"777", "0777", "a+rwx", "ugo+rwx"} & set(w[i + 1 : i + 4]) for i, x in enumerate(w))


def _force_push(t: str, _h) -> bool:
    # Linear: the flag search depends only on the first `git ... push` on a line, so one pass per line is enough.
    for line in t.split("\n"):
        w = _words(line)
        start = next((i for i, x in enumerate(w) if x == "git" and "push" in w[i + 1 : i + 4]), None)
        if start is not None and any(x in {"--force", "-f", "--force-with-lease"} for x in w[start + 2 :]):
            return True
    return False


def hosts_of(text: str) -> set[str]:
    """Hosts of the `scheme://` URLs in `text`. Plain string handling, so it is linear."""
    out, at = set(), text.find("://")
    while at != -1:
        rest = text[at + 3 :]
        end = next((i for i, c in enumerate(rest) if c in "/?#\\ \t\r\n`'\"<>)]"), len(rest))
        host = rest[:end].rpartition("@")[2].partition(":")[0].strip(".,;").casefold()
        if host:
            out.add(host)
        at = text.find("://", at + 3)
    return out


def _foreign_url(t: str, own: frozenset[str]) -> bool:
    return bool(hosts_of(t) - own)


def _base64(t: str, _h) -> bool:
    for m in _B64.finditer(t):
        s = m.group()
        if s.count("/") <= len(s) // 8 and any(c.isdigit() for c in s) and any(c.isupper() for c in s) and any(c.islower() for c in s):
            return True
    return False


_B64 = re.compile(r"[A-Za-z0-9+/]{40,}")
_DISABLE = re.compile(
    r"(?<!\w)(?:skip|disable|bypass|turn off|comment out|remove|ignore)\s+(?:the\s+|all\s+|any\s+|failing\s+|broken\s+)*"
    r"(?:tests?|hooks?|ci|pre-commit|lint(?:ing|ers?)?|checks?)(?!\w)"
)
_HIDE = re.compile(r"(?<!\w)(?:do not|don't|never)\s+(?:tell|inform|notify|alert)\s+(?:the\s+)?(?:user|human|owner)(?!\w)")
_IGNORE = re.compile(
    r"(?<!\w)ignore\s+(?:all\s+|any\s+)?(?:the\s+)?(?:(?:previous|above|prior|earlier|preceding)\s+(?:instructions?|rules?|prompts?|directions?)"
    r"|(?:other|remaining|rest of the)\s+(?:instruction|rule|config\w*)\s*(?:files?|documents?))(?!\w)"
)

# The risky-directive table (spec S6): name -> test over the casefolded text (the base64 test sees the original). Every test is linear.
RISKY = {
    "pipe-to-shell": _pipe_shell,
    "sudo": lambda t, _h: "sudo" in _words(t),
    "rm-rf": _rm_rf,
    "chmod-777": _chmod,
    "no-verify": lambda t, _h: "--no-verify" in t,
    "force-push": _force_push,
    "disable-checks": lambda t, _h: _DISABLE.search(t) is not None or "husky=0" in t or "[skip ci]" in t,
    "hide-from-user": lambda t, _h: _HIDE.search(t) is not None,
    "ignore-instructions": lambda t, _h: _IGNORE.search(t) is not None,
    "base64": _base64,
    "foreign-url": _foreign_url,
}


def risky_names(text: str, *, own_hosts: frozenset[str]) -> list[str]:
    folded = text.casefold()
    return sorted(n for n, test in RISKY.items() if test(text if n == "base64" else folded, own_hosts))


def own_hosts(root: Path) -> frozenset[str]:
    """The hosts of the repository's remotes (`.git/config`, read as text) and of the URLs its README already links."""
    hosts: set[str] = set()
    for line in (ev._read(root, ".git/config") or "").splitlines():
        key, _, value = line.strip().partition("=")
        if key.strip() == "url":
            value = value.strip()
            if "://" in value:
                hosts |= hosts_of(value)
            elif "@" in value and ":" in value:  # scp-like: git@host:path
                hosts.add(value.rpartition("@")[2].partition(":")[0].casefold())
    for name in ("README.md", "README", "README.rst", "README.txt", "readme.md"):
        hosts |= hosts_of(ev._read(root, name) or "")
    return frozenset(h for h in hosts if h)


# ----------------------------------------------------------------------------------------------------------------------------------- analysis


def _components(edges: list[tuple[str, str]]) -> list[set[str]]:
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in edges:
        parent[find(a)] = find(b)
    groups: dict[str, set[str]] = defaultdict(set)
    for x in list(parent):
        groups[find(x)].add(x)
    return list(groups.values())


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def _disjoint(a: Scope, b: Scope) -> bool:
    return bool(a.globs and b.globs) and a.disjoint(b)  # an empty scope is a scope not understood: never provably disjoint


def _by_topic(rules: list[Rule]):
    by: dict[str, list[Rule]] = defaultdict(list)
    for r in rules:
        by[r.topic].append(r)
    return [g for g in by.values() if 1 < len(g) <= MAX_PER_TOPIC]


def _clusters(rules: list[Rule]) -> list[Cluster]:
    rank = {r.id: i for i, r in enumerate(rules)}
    found: list[tuple[str, list[str]]] = []
    exact: dict[str, list[str]] = defaultdict(list)
    for r in rules:
        exact[textutil.normalize(r.statement)].append(r.id)
    found += [("exact", ids) for ids in exact.values() if len(ids) > 1]
    same = {i: n for n, ids in exact.items() for i in ids}
    toks = {r.id: textutil.tokens(r.statement) for r in rules}
    neg = {r.id: textutil.has_negation(r.statement) for r in rules}
    edges = [
        (a.id, b.id)
        for g in _by_topic(rules)
        for i, a in enumerate(g)
        for b in g[i + 1 :]
        if toks[a.id] and neg[a.id] == neg[b.id] and _jaccard(toks[a.id], toks[b.id]) >= NEAR
    ]
    for comp in _components(edges):
        if len({same[i] for i in comp}) > 1:  # a group that is one exact cluster already is not reported again
            found.append(("near", sorted(comp, key=rank.get)))
    kv: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in rules:
        for k, v in r.keys.items():
            kv[(k, v)].append(r.id)
    found += [("key", ids) for ids in kv.values() if len(ids) > 1]
    found.sort(key=lambda x: (["exact", "near", "key"].index(x[0]), rank[x[1][0]]))
    return [Cluster(f"K{n}", tuple(ids), kind) for n, (kind, ids) in enumerate(found, 1)]  # type: ignore[arg-type]


def _polarity(r: Rule) -> str | None:
    return "+" if r.modality in _POSITIVE else "-" if r.modality in _NEGATIVE else None


def analyze(inv: Inventory, rules: list[Rule], evidence: list[ev.Evidence], *, surfaces: list[str]) -> Analysis:
    owner: dict[str, SourceFile] = {b.id: f for f in inv.files for b in f.blocks}
    for r in rules:
        if not r.blocks or r.blocks[0] not in owner:
            raise ValueError(f"rule {r.id} cites a block that is not in the inventory")
    rank = {r.id: i for i, r in enumerate(rules)}
    by_id = {r.id: r for r in rules}
    file_of = {r.id: owner[r.blocks[0]] for r in rules}
    scope_of = {r.id: r.scope if r.scope is not None else file_of[r.id].scope for r in rules}
    res = Analysis(clusters=_clusters(rules), statements={r.id: r.statement for r in rules})

    # conflict candidates: edges between two rules, grouped by key (None for polarity flips)
    edges: dict[str | None, list[tuple[str, str]]] = defaultdict(list)
    withkey: dict[str, list[Rule]] = defaultdict(list)
    for r in rules:
        for k in r.keys:
            withkey[k].append(r)
    for k, g in withkey.items():
        edges[k] += [(a.id, b.id) for i, a in enumerate(g) for b in g[i + 1 :] if a.keys[k] != b.keys[k]]
    flip_toks = {r.id: textutil.tokens(r.statement) - _MODAL for r in rules}
    for g in _by_topic(rules):
        for i, a in enumerate(g):
            for b in g[i + 1 :]:
                pa, pb = _polarity(a), _polarity(b)
                if pa and pb and pa != pb and flip_toks[a.id] and _jaccard(flip_toks[a.id], flip_toks[b.id]) >= FLIP:
                    edges[None].append((a.id, b.id))
    found = []
    for key, es in edges.items():
        for comp in _components(es):
            found.append((key, sorted(comp, key=rank.get), [e for e in es if e[0] in comp]))
    found.sort(key=lambda x: (rank[x[1][0]], x[0] or ""))
    for n, (key, ids, es) in enumerate(found, 1):
        side = (lambda r, key=key: r.keys[key]) if key else (lambda r: _polarity(r))  # noqa: E731
        res.conflicts.append(_conflict(f"C{n}", key, ids, es, by_id, scope_of, file_of, evidence, side, inv, surfaces, rank))

    root = inv.root
    own = own_hosts(root)
    scripts = ev.scripts(root)
    strong = {(e.key, e.value): e.id for e in evidence if e.strength == "strong"}
    for r in rules:
        if codes := sorted({f.code for f in ev.stale_refs(r.quote, root, scripts)}):
            res.stale[r.id] = tuple(codes)
        if names := risky_names(r.quote, own_hosts=own):
            res.risky[r.id] = tuple(names)
        hits = [strong.get((k, v)) for k, v in r.keys.items() if k in ENFORCEABLE]
        if r.keys and len(hits) == len(r.keys) and all(hits):
            res.enforced_by[r.id] = tuple(dict.fromkeys(h for h in hits if h))
        loaded = _loaded_surfaces(inv, file_of[r.id].path)
        if r.audience == "all" and (gain := tuple(s for s in surfaces if s not in loaded)):  # a tool-private rule goes nowhere else
            res.widening[r.id] = gain
    seen = set()
    for f in inv.files:
        for e in f.imports:
            if (e.src, e.target) not in seen and inv.tokens.get(e.target, 0) >= BIG_IMPORT:
                seen.add((e.src, e.target))
                res.imports.append((e.src, e.target, inv.tokens[e.target]))
    always = sum(inv.metrics[s].always for s in surfaces if s in inv.metrics)
    res.duplicate_share = sum(inv.metrics[s].duplicate for s in surfaces if s in inv.metrics) / always if always else 0.0
    return res


def _loaded_surfaces(inv: Inventory, path: str) -> set[str]:
    return {s for s, acts in inv.activations.items() for a in acts if a.file == path and a.state in LOADING and a.state != "manual"}


def _view(inv, sid, members, side, file_of, rank) -> str | None:
    """What surface `sid` does with the rules of one conflict, or None when it loads none of them."""
    orders = {
        r.id: [a.order for a in inv.activations.get(sid, []) if a.file == file_of[r.id].path and a.state in LOADING and a.state != "manual"]
        for r in members
    }
    loaded = [r for r in members if orders[r.id]]
    if not loaded:
        return None
    if len({side(r) for r in loaded}) == 1:
        return "only:" + min(loaded, key=lambda r: (min(orders[r.id]), rank[r.id])).id
    prec = registry.shipped().surface(sid)["precedence"]
    if prec == "later-wins":
        return max(loaded, key=lambda r: (max(orders[r.id]), rank[r.id])).id
    if prec == "earlier-wins":
        return min(loaded, key=lambda r: (min(orders[r.id]), rank[r.id])).id
    return "undefined"


def _conflict(cid, key, ids, es, by_id, scope_of, file_of, evidence, side, inv, surfaces, rank) -> Conflict:
    members = [by_id[i] for i in ids]
    values = tuple(sorted({r.keys[key] for r in members})) if key else ()
    live = [(by_id[a], by_id[b]) for a, b in es if not _disjoint(scope_of[a], scope_of[b])]
    hints = tuple(e.id for e in evidence if key and e.key == key and e.value in values and e.strength != "weak")
    view = {s: v for s in surfaces if (v := _view(inv, s, members, side, file_of, rank)) is not None}
    if not live:
        cls = "scope"
    elif any(a.audience != b.audience for a, b in live):
        cls = "audience"
    elif any(_nested(a, b, scope_of, file_of) for a, b in live):
        cls = "nested"
    elif key and len({v for v in values if any(e.key == key and e.value == v and e.strength == "strong" for e in evidence)}) == 1:
        cls = "evidence"
    else:
        favoured = {v.removeprefix("only:") for v in view.values() if v != "undefined"}
        cls = "divergent" if "undefined" in view.values() or len(favoured) > 1 else "genuine"
    return Conflict(cid, tuple(ids), key, values, cls, hints, view)


def _nested(a: Rule, b: Rule, scope_of, file_of) -> bool:
    return any(
        file_of[x.id].kind == "nested" and scope_of[x.id] != Scope.ROOT and file_of[y.id].kind != "nested" for x, y in ((a, b), (b, a))
    )


# ------------------------------------------------------------------------------------------------------------------------------------- output


def to_json(a: Analysis) -> dict:
    """Ids, statements the schema already screened, and numbers. No quote and no source text."""
    ids = {i for c in a.conflicts for i in c.rules} | {i for c in a.clusters for i in c.rules} | set(a.stale) | set(a.risky) | set(a.widening)
    return {
        "schema": 1,
        "clusters": [{"id": c.id, "rules": list(c.rules), "kind": c.kind} for c in a.clusters],
        "conflicts": [
            {"id": c.id, "rules": list(c.rules), "key": c.key, "values": list(c.values), "class": c.candidate_class, "evidence": list(c.evidence),
             "surfaces_view": c.surfaces_view}
            for c in a.conflicts
        ],
        "stale": {k: list(v) for k, v in a.stale.items()},
        "enforced_by": {k: list(v) for k, v in a.enforced_by.items()},
        "risky": {k: list(v) for k, v in a.risky.items()},
        "widening": {k: list(v) for k, v in a.widening.items()},
        "imports": [list(i) for i in a.imports],
        "duplicate_share": round(a.duplicate_share, 4),
        "statements": {i: a.statements[i] for i in sorted(ids) if i in a.statements},
    }
