"""Fixture world for the gate tests: six rules in three files, a valid draft, and `check`."""

from pathlib import Path

from onemanband.decide import Decision
from onemanband.model import Block, Plan, Rule, SourceFile
from onemanband.safe_io import FileMeta
from onemanband.scan import Inventory
from onemanband.schema import validate_draft
from onemanband.scope import Scope

WEB, API = Scope(frozenset({"apps/web/**"})), Scope(frozenset({"apps/api/**"}))
QUOTES = {
    "R1": ("F1", "Always run `pnpm test` before pushing.", "must", False, "all"),
    "R2": ("F1", "Never print the API key or token.", "must_not", True, "all"),
    "R3": ("F2", "Always use `vitest` here.", "must", False, "all"),
    "R4": ("F3", "Always use `jest` here.", "must", False, "all"),
    "R5": ("F1", "Always run `/compact` when a session grows long.", "must", False, ("claude-code",)),
    "R6": ("F1", "Always run `npm test` before pushing.", "must", False, "all"),
}
FILES = {"F1": ("AGENTS.md", Scope.ROOT), "F2": ("apps/web/AGENTS.md", WEB), "F3": ("apps/api/AGENTS.md", API)}


def world(*ids):
    """(rules, inventory) for the given rule ids: each rule is the only block of its own file position."""
    rules, blocks = [], {f: [] for f in FILES}
    for n, rid in enumerate(ids, 1):
        f, quote, mod, safety, aud = QUOTES[rid]
        bid = f"{f}:B{n}"
        blocks[f].append(Block(bid, f, n, n, "bullet", (), quote))
        rules.append(Rule(rid, (bid,), quote, quote, "convention", "tooling", {}, mod, None, aud, safety))
    files = [SourceFile(f, p, "root" if f == "F1" else "nested", sc, {}, False, FileMeta("\n", False, "0" * 64, 1), "project", blocks[f])
             for f, (p, sc) in FILES.items()]
    return rules, Inventory(Path("."), files, {}, {}, [], [], ["claude-code"], 1, 0)


BASE = ("R1", "R2", "R3", "R4", "R5")
TEXT = {rid: QUOTES[rid][1] for rid in QUOTES}


def item(n, *rids, text=None, modality=None):
    first = rids[0]
    return {"id": f"I{n}", "text": text or TEXT[first], "rules": list(rids), "modality": modality or QUOTES[first][2]}


def draft(**kw):
    d = {
        "version": 1,
        "sections": [{"name": "commands", "items": [item(1, "R1"), item(2, "R2")]}],
        "scoped": [{"globs": ["apps/web/**"], "items": [item(3, "R3")]}, {"globs": ["apps/api/**"], "items": [item(4, "R4")]}],
        "tool_notes": [],
        "private": {"claude-code": [item(5, "R5")]},
        "verbatim": [],
    }
    return {**d, **kw}


def check(obj, *, ids=BASE, plan=None, decisions=None):
    rules, inv = world(*ids)
    return validate_draft(obj, rules=rules, plan=plan or Plan([], [], [], [], []), decisions=decisions or {}, inv=inv, surfaces=["claude-code"],
                          registry=None)


def dec(choice, text=None):
    return Decision("q", choice, text, "sig")


PRIVATE = Plan([], [], [], [{"rule": "R5", "surface": "claude-code"}], [])


def check_ok(obj, **kw):
    kw.setdefault("plan", PRIVATE)
    return check(obj, **kw)
