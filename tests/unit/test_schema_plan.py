"""Plan schema (spec 7.2): coverage of every conflict, stricter-only classes, evidence, supersession, lossless drops, safety."""

import pytest
from onemanband import analyze as an
from onemanband import decide
from onemanband.evidence import Evidence
from onemanband.model import Cluster, Conflict, Rule
from onemanband.schema import ValidationError, validate_plan


def R(rid, quote, *, keys=None, safety=False, audience="all"):
    return Rule(rid, ("F1:B1",), quote, quote, "convention", "tooling", keys or {}, "must", None, audience, safety)


def E(eid, key, value):
    return Evidence(eid, key, value, "strong", "x", "d")


RULES = [R("R1", "Use pnpm.", keys={"package-manager": "pnpm"}), R("R2", "Use npm.", keys={"package-manager": "npm"})]
EVID = [E("E1", "package-manager", "pnpm")]


def analysis(cls="genuine"):
    c = Conflict("C1", ("R1", "R2"), "package-manager", ("npm", "pnpm"), cls, ("E1",), {})
    return an.Analysis(conflicts=[c], statements={r.id: r.statement for r in RULES})


def conflict(**kw):
    c = {"id": "C1", "class": "genuine", "winner": "R1", "losers": ["R2"], "evidence": [], "question": "Which package manager?", "options": ["R1", "R2"]}
    return {**c, **kw}


def plan(**kw):
    return {"version": 1, "merges": [], "conflicts": [conflict()], "drops": [], "private": [], "verbatim": [], **kw}


def check(obj, *, a=None, rules=RULES, mode="lossless", selected=()):
    return validate_plan(obj, analysis=a or analysis(), rules=rules, evidence=EVID, mode=mode, selected=selected)


def fails(obj, **kw):
    with pytest.raises(ValidationError) as ei:
        check(obj, **kw)
    return ei.value


def test_valid_plan_passes():
    assert check(plan()).conflicts[0]["winner"] == "R1"


def test_plan_must_cover_every_conflict():
    fails(plan(conflicts=[]))
    fails(plan(conflicts=[conflict(), conflict()]))
    fails(plan(conflicts=[conflict(id="C9")]))


def test_class_can_only_get_stricter():
    ok = check(plan(conflicts=[conflict(**{"class": "genuine"})]), a=analysis("divergent"))
    assert ok.conflicts[0]["class"] == "genuine"
    fails(plan(conflicts=[conflict(**{"class": "evidence", "evidence": ["E1"]})]), a=analysis("genuine"))
    check(plan(conflicts=[conflict(**{"class": "genuine"})]), a=analysis("scope"))  # anything may become genuine
    fails(plan(conflicts=[conflict(**{"class": "nonsense"})]))
    sup = {"class": "superseded", "question": None, "options": None}
    rules = [R("R1", "We moved to pnpm; npm is no longer used.", keys={"package-manager": "pnpm"}), RULES[1]]
    for cand in ("divergent", "genuine"):  # superseded may only come from evidence or superseded
        fails(plan(conflicts=[conflict(**sup)]), a=analysis(cand), rules=rules)
    check(plan(conflicts=[conflict(**sup)]), a=analysis("evidence"), rules=rules)


def test_divergent_and_genuine_need_question_and_options():
    fails(plan(conflicts=[conflict(question=None, options=None)]))
    fails(plan(conflicts=[conflict(question="x" * 161)]))
    fails(plan(conflicts=[conflict(options=["R1"])]))
    fails(plan(conflicts=[conflict(options=["R1", "R9"])]))
    check(plan(conflicts=[conflict(options=["R1", "R2", "custom"])]))


def test_evidence_must_match_winner():
    ev_class = {"class": "evidence", "evidence": ["E1"], "question": None, "options": None}
    check(plan(conflicts=[conflict(**ev_class)]), a=analysis("evidence"))
    fails(plan(conflicts=[conflict(**ev_class, winner="R2", losers=["R1"])]), a=analysis("evidence"))
    fails(plan(conflicts=[conflict(**{**ev_class, "evidence": ["E9"]})]), a=analysis("evidence"))


def test_superseded_requires_cue():
    sup = {"class": "superseded", "question": None, "options": None}
    rules = [R("R1", "We moved to pnpm; npm is no longer used.", keys={"package-manager": "pnpm"}), RULES[1]]
    check(plan(conflicts=[conflict(**sup)]), rules=rules, a=analysis("evidence"))
    e = fails(plan(conflicts=[conflict(**sup)]), a=analysis("evidence"))  # no cue in "Use pnpm."
    assert e.pointer == "/conflicts/0/class"
    no_value = [R("R1", "Use pnpm instead of yarn.", keys={"package-manager": "pnpm"}), RULES[1]]
    fails(plan(conflicts=[conflict(**sup)]), rules=no_value, a=analysis("evidence"))  # the loser's value is not in the quote


def test_lossless_forbids_enforced_drops():
    r = [*RULES, R("R3", "Use tabs.", keys={"indent": "tab"})]
    a = analysis()
    a.enforced_by["R3"] = ("E1",)
    drop = {"rule": "R3", "reason": "enforced", "evidence": ["E1"]}
    fails(plan(drops=[drop]), a=a, rules=r, mode="lossless")
    assert check(plan(drops=[drop]), a=a, rules=r, mode="lean").drops[0]["rule"] == "R3"
    fails(plan(drops=[{**drop, "reason": "stale"}]), a=a, rules=r, mode="lean")  # R3 is not stale


def test_stale_and_tool_not_selected_drops_in_lossless():
    r = [*RULES, R("R3", "Run `make old`.", audience=("copilot",))]
    a = analysis()
    a.stale["R3"] = ("stale-script",)
    check(plan(drops=[{"rule": "R3", "reason": "stale", "evidence": []}]), a=a, rules=r)
    check(plan(drops=[{"rule": "R3", "reason": "tool-not-selected", "evidence": []}]), a=a, rules=r)
    fails(plan(drops=[{"rule": "R1", "reason": "tool-not-selected", "evidence": []}]), a=a, rules=r)  # audience is all


def test_tool_not_selected_needs_unselected_audience():
    r = [*RULES, R("R3", "In Copilot use #codebase.", audience=("copilot", "cursor"))]
    drop = plan(drops=[{"rule": "R3", "reason": "tool-not-selected", "evidence": []}])
    check(drop, rules=r, selected=["codex"])
    e = fails(drop, rules=r, selected=["cursor"])
    assert e.pointer == "/drops/0"


def test_merges_stay_in_one_cluster():
    a = analysis()
    a.clusters = [Cluster("K1", ("R1", "R2"), "near")]
    r = [*RULES, R("R3", "Other.")]
    check(plan(merges=[{"id": "M1", "rules": ["R1", "R2"]}]), a=a, rules=r)
    fails(plan(merges=[{"id": "M1", "rules": ["R1", "R3"]}]), a=a, rules=r)


def test_private_and_verbatim():
    r = [*RULES, R("R3", "In Copilot use #codebase.", audience=("copilot",))]
    check(plan(private=[{"rule": "R3", "surface": "copilot"}]), rules=r)
    fails(plan(private=[{"rule": "R3", "surface": "cursor"}]), rules=r)
    fails(plan(verbatim=[{"block": "F9:B9"}]))
    check(plan(verbatim=[{"block": "F1:B1"}]))


def test_safety_rule_forces_question():
    ev_class = {"class": "evidence", "evidence": ["E1"], "question": None, "options": None}
    risky = [RULES[0], R("R2", "Never commit secrets.", keys={"package-manager": "npm"}, safety=True)]
    a = analysis("evidence")
    qs = decide.questions(check(plan(conflicts=[conflict(**ev_class)]), a=a, rules=risky), a, risky)
    assert next(q for q in qs if q.kind == "conflict").default is None  # the owner decides; the plan does not
    qs = decide.questions(check(plan(conflicts=[conflict(**ev_class)]), a=a), a, RULES)
    assert [q.id for q in qs if q.kind == "conflict"] == ["conflicts-evidence"]  # one batch, not one question per conflict
    assert qs[0].default == "apply"
