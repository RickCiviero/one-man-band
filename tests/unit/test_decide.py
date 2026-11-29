"""Owner decisions (spec 7.4): signatures, recording, reuse, and the non-interactive gate."""

import json

import pytest
from onemanband import analyze as an
from onemanband import decide
from onemanband.model import Conflict, Plan, Rule


def R(rid, quote, keys):
    return Rule(rid, ("F1:B1",), quote, quote, "convention", "tooling", keys, "must", None, "all", False)


RULES = [R("R1", "Use pnpm.", {"package-manager": "pnpm"}), R("R2", "Use npm.", {"package-manager": "npm"})]


def setup(rules=RULES):
    a = an.Analysis(conflicts=[Conflict("C1", ("R1", "R2"), "package-manager", ("npm", "pnpm"), "genuine", (), {})])
    c = {"id": "C1", "class": "genuine", "winner": "R1", "losers": ["R2"], "evidence": [], "question": "Which one?", "options": ["R1", "R2", "custom"]}
    p = Plan(merges=[], conflicts=[c], drops=[], private=[], verbatim=[])
    return decide.questions(p, a, rules)


def test_signature_stable_and_reused():
    qs = setup()
    q = qs[0]
    assert q.id == "C1" and q.kind == "conflict" and q.default is None
    assert setup()[0].signature == q.signature  # stable across runs
    changed = [RULES[0], R("R2", "Use npm 10.", {"package-manager": "npm"})]
    assert setup(changed)[0].signature != q.signature  # a changed rule asks again
    prev = [{"question": "OLD", "choice": "R1", "text": None, "signature": q.signature}]
    got = decide.reuse(prev, qs)
    assert got["C1"].choice == "R1" and got["C1"].signature == q.signature
    assert decide.reuse(prev, setup(changed)) == {}
    assert decide.reuse([{**prev[0], "choice": "R9"}], qs) == {}  # no longer an option


def test_custom_text_screened(tmp_path):
    qs = setup()
    decide.save_questions(tmp_path, qs)
    for args in (("R9",), ("custom",), ("R1", "text only goes with custom")):
        with pytest.raises(ValueError):
            decide.record(tmp_path, "C1", *args)
    for bad in ("x" * 241, "two\nlines", "<!-- hi -->", "# heading", "a`b"):
        with pytest.raises(ValueError):
            decide.record(tmp_path, "C1", "custom", bad)
    d = decide.record(tmp_path, "C1", "custom", "Use bun.")
    assert d.choice == "custom" and d.text == "Use bun." and d.signature == qs[0].signature
    saved = json.loads((tmp_path / "decisions.json").read_text(encoding="utf-8"))
    assert saved == [{"question": "C1", "choice": "custom", "text": "Use bun.", "signature": qs[0].signature}]
    decide.record(tmp_path, "C1", "R2")  # an answer replaces the one before it
    assert len(json.loads((tmp_path / "decisions.json").read_text(encoding="utf-8"))) == 1


def test_noninteractive_open_question_exit_5(tmp_path, capsys):
    decide.save_questions(tmp_path, setup())
    assert decide.gate(tmp_path, tty=False) == 5
    assert "C1" in capsys.readouterr().out
    assert decide.gate(tmp_path, tty=True) == 1
    decide.record(tmp_path, "C1", "R1")
    assert decide.gate(tmp_path, tty=False) == 0


def test_cli_decide_without_plan(home, capsys):
    from onemanband import cli

    assert cli.main(["decide", "--list"]) == 2
    assert "validate plan" in capsys.readouterr().out


def test_stale_decision_reopens(tmp_path):
    decide.save_questions(tmp_path, setup())
    decide.record(tmp_path, "C1", "R1")
    assert decide.open_questions(tmp_path) == []
    decide.save_questions(tmp_path, setup([RULES[0], R("R2", "Use npm 10.", {"package-manager": "npm"})]))  # a rule changed
    assert [q.id for q in decide.open_questions(tmp_path)] == ["C1"]


def test_cli_validate_error_paths(home, tmp_path, monkeypatch, capsys):
    from onemanband import cli

    f = tmp_path / "rules.json"
    for what in ("plan", "draft"):
        assert cli.main(["validate", what, str(tmp_path / "x.json"), "--rules", str(f)]) == 2  # no current run
        assert "no current run" in capsys.readouterr().out
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "AGENTS.md").write_text("- Use pnpm.\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    assert cli.main(["scan", "--out", str(tmp_path / "run")]) == 0
    bid = json.loads((tmp_path / "run" / "inventory.json").read_text(encoding="utf-8"))["files"][0]["blocks"][0]["id"]
    rule = {"id": "R1", "blocks": [bid], "quote": "Use pnpm.", "statement": "Use pnpm.", "keys": {"package-manager": "pnpm"},
            "kind": "convention", "topic": "tooling", "modality": "must", "scope": None, "audience": "all", "safety": False}
    f.write_text(json.dumps({"rules": [rule], "skipped": []}), encoding="utf-8")
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"version": 1, "merges": [], "conflicts": [], "drops": [], "private": [], "verbatim": []}), encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["validate", "plan", str(plan), "--rules", str(f)]) == 0
    assert cli.main(["validate", "plan", str(tmp_path / "nope.json"), "--rules", str(f)]) == 2
    assert cli.main(["validate", "draft", str(tmp_path / "nope.json"), "--rules", str(f)]) == 2
    out = capsys.readouterr().out
    assert "Traceback" not in out and "cannot read" in out
