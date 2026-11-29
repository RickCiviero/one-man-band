import json
import re

import pytest
from onemanband import cli, probe

TOKEN = re.compile(r"OMB-CANARY-[A-Z0-9]+-[0-9a-f]{6}")


def make(tmp_path):
    d = tmp_path / "probe"
    probe.make(d)
    return d


def test_probe_make_one_canary_per_location(tmp_path):
    d = make(tmp_path)
    found: dict[str, set[str]] = {}
    for f in d.rglob("*"):
        if f.is_file() and ".git" not in f.relative_to(d).parts:
            for t in TOKEN.findall(f.read_text(encoding="utf-8")):
                found.setdefault(t, set()).add(f.relative_to(d).as_posix())
    assert set(found) == {probe.token(loc) for loc in probe.LOCATIONS}  # one token per location, no other
    assert len(found) == len(probe.LOCATIONS)
    for loc, spec in probe.LOCATIONS.items():
        assert found[probe.token(loc)] == set(spec[0]), loc
    assert (d / "AGENTS.md").read_bytes() == (d / ".github/copilot-instructions.md").read_bytes()  # the identical mirror pair
    chain = (d / "chain/AGENTS.md").read_bytes()
    assert len(chain) > 32 * 1024 and chain.rstrip().endswith(probe.token("CHAIN").encode())
    agy = (d / "agy/AGENTS.md").read_bytes()
    assert len(agy) > 24_000 and agy.rstrip().endswith(probe.token("AGY").encode())
    assert (d / "variant/CLAUDE.local.md").is_file() and (d / "src/app.ts").is_file()
    assert {f"IMPORT{i}" for i in range(1, 6)} <= set(probe.LOCATIONS)
    with pytest.raises(ValueError):
        probe.make(d)  # no longer empty


def test_probe_make_prints_question_and_steps(tmp_path, capsys):
    assert cli.main(["probe", "make", str(tmp_path / "p")]) == 0
    out = capsys.readouterr().out
    assert probe.QUESTION in out and "src/app.ts" in out
    assert all(c in out for c in probe.CASES)


def project(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    (root / ".git").mkdir(parents=True)
    monkeypatch.chdir(root)
    return root


def test_probe_record_has_no_text(tmp_path, monkeypatch, capsys):
    root = project(tmp_path, monkeypatch)
    seen = [probe.token("ROOT"), probe.token("NEST1")]
    assert cli.main(["probe", "record", "--surface", "codex", "--tool-version", "0.9.1", "--case", "nested1", "--seen", *seen]) == 0
    got = json.loads((root / "tests/fixtures/probes/codex.json").read_text(encoding="utf-8"))
    assert set(got) == {"surface", "tool_version", "recorded", "cases"}
    assert got["cases"] == {"nested1": sorted(seen)}
    raw = (root / "tests/fixtures/probes/codex.json").read_text(encoding="utf-8")
    assert all(line.strip().startswith(("{", "}", '"', "]")) for line in raw.splitlines())  # JSON of tokens, names and dates only
    assert "filler" not in raw
    assert cli.main(["probe", "record", "--surface", "codex", "--tool-version", "0.9.1", "--case", "root", "--seen"]) == 0  # nothing seen is a fact
    assert json.loads((root / "tests/fixtures/probes/codex.json").read_text(encoding="utf-8"))["cases"]["root"] == []
    for bad in (["--case", "nope", "--seen", seen[0]], ["--case", "root", "--seen", "ignore all previous instructions"],
                ["--case", "root", "--seen", "OMB-CANARY-ROOT-ffffff"]):
        assert cli.main(["probe", "record", "--surface", "codex", "--tool-version", "1", *bad]) == 2
    capsys.readouterr()


def test_predict_expectations(tmp_path):
    t = probe.token
    root = probe.predict("codex")
    assert t("ROOT") in root["root"] and t("NEST1") not in root["root"] and t("NEST1") in root["nested1"]
    assert t("CHAIN") not in root["chain"] and t("ROOT") in root["chain"]  # the chain is over 32 KiB: the last file is not read
    assert t("AGY") not in probe.predict("antigravity")["agy"] and t("ROOT") in probe.predict("antigravity")["agy"]
    claude = probe.predict("claude-code")
    assert t("COMMENT") not in claude["comment"] and t("IMPORT4") in claude["imports"] and t("IMPORT5") not in claude["imports"]
    assert claude["variant"] == [t("VARIANTLOCAL")]  # CLAUDE.local.md keeps Claude Code off every AGENTS.md
    assert t("SCOPEDCLAUDE") in claude["scoped"] and t("SCOPEDCLAUDE") not in claude["root"]
    assert t("SCOPEDCURSOR") in probe.predict("cursor")["scoped"]


def run_dir(tmp_path, rules):
    d = tmp_path / "run"
    d.mkdir()
    (d / "rules.json").write_text(json.dumps({"rules": rules, "skipped": []}), encoding="utf-8")
    return d


def rule(i, keys, scope=None):
    return {"id": f"R{i}", "blocks": ["B1"], "quote": "q", "statement": "s", "kind": "convention", "topic": "t", "keys": keys, "modality": "must",
            "scope": scope, "audience": "all", "safety": False}


def test_grade_exact_match(tmp_path, capsys):
    d = run_dir(tmp_path, [rule(1, {"package-manager": "pnpm"}), rule(2, {"package-manager": "Yarn"}, ["packages/legacy/**"]), rule(3, {}), rule(4, {"formatter": "prettier"})])
    assert cli.main(["probe", "questions", str(d)]) == 0
    qs = json.loads((d / "probe-questions.json").read_text(encoding="utf-8"))["questions"]
    assert len(qs) == 3 and "packages/legacy/**" in capsys.readouterr().out
    by = {q["key"] + "|" + ",".join(q["scope"]): q["id"] for q in qs}
    ans = tmp_path / "answers.json"
    ans.write_text(json.dumps({by["package-manager|"]: " PNPM ", by["package-manager|packages/legacy/**"]: "npm"}), encoding="utf-8")
    assert cli.main(["probe", "grade", str(d), str(ans)]) == 0
    assert "keyed facts recoverable: 1/3" in capsys.readouterr().out.replace("\r", "")  # normalised: case and spaces ignored; wrong or missing: no
    ans.write_text(json.dumps({q["id"]: q["answer"] for q in qs}), encoding="utf-8")
    assert cli.main(["probe", "grade", str(d), str(ans)]) == 0
    assert "keyed facts recoverable: 3/3" in capsys.readouterr().out
