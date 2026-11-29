"""Properties of gates P1 to P7: a valid draft built from the fixture rules passes, and every single mutation fails with the expected gate."""

import copy

import pytest
from gates_support import PRIVATE, check, item
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from onemanband.schema import SECTIONS, ValidationError

pytestmark = pytest.mark.fuzz
CFG = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


@st.composite
def drafts(draw):
    """A valid draft: R1 in one or two sections, R2 in a section, R3 and R4 apart or in one group, R5 private."""
    sec = lambda: draw(st.sampled_from(SECTIONS))  # noqa: E731
    placed = {sec(): [item(1, "R1")]}
    if draw(st.booleans()):
        placed.setdefault(sec(), []).append(item(6, "R1"))  # a split item: the same scope twice
    placed.setdefault(sec(), []).append(item(2, "R2"))
    if draw(st.booleans()):
        scoped = [{"globs": ["apps/web/**", "apps/api/**"], "items": [item(3, "R3", "R4", text="Always use `vitest` or `jest` here.")]}]
    else:
        scoped = [{"globs": ["apps/web/**"], "items": [item(3, "R3")]}, {"globs": ["apps/api/**"], "items": [item(4, "R4")]}]
    return {"version": 1, "sections": [{"name": n, "items": i} for n, i in placed.items()], "scoped": scoped, "tool_notes": [],
            "private": {"claude-code": [item(5, "R5")]}, "verbatim": []}


def every_item(d):
    return [i for s in d["sections"] for i in s["items"]] + [i for g in d["scoped"] for i in g["items"]]


def run(d):
    try:
        check(d, plan=PRIVATE)
    except ValidationError as e:
        return e.gate
    return None


@CFG
@given(drafts())
def test_valid_drafts_pass(d):
    assert run(d) is None


@CFG
@given(drafts(), st.sampled_from(["literal", "glob", "modality", "citation", "safety-citation"]))
def test_single_mutation_fails_with_the_expected_gate(d, mutation):
    d = copy.deepcopy(d)
    items = every_item(d)
    if mutation == "literal":  # R1 loses `pnpm test`, in every item that carries it
        for i in items:
            if i["rules"] == ["R1"]:
                i["text"] = "Always run the tests before pushing."
        assert run(d) == "P3"
    elif mutation == "glob":
        d["scoped"][0]["globs"] = ["apps/**"]
        assert run(d) == "P6"
    elif mutation == "modality":  # a must-not item that says must
        next(i for i in items if i["rules"] == ["R2"])["modality"] = "must"
        assert run(d) == "P5"
    elif mutation == "citation":  # R3 is no longer cited
        for g in d["scoped"]:
            for i in list(g["items"]):
                if "R3" in i["rules"]:
                    g["items"].remove(i)
        assert run(d) == "P1"
    else:  # R2, a safety rule, is no longer cited
        for s in d["sections"]:
            s["items"] = [i for i in s["items"] if i["rules"] != ["R2"]]
        assert run(d) == "P7"
