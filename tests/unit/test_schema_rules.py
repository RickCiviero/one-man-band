"""Rules schema and gate P0 (spec 7.2, gates). Errors name pointers and gates, never the text that failed."""

import json
from pathlib import Path

import pytest
from onemanband import evidence, markdown
from onemanband.model import SourceFile
from onemanband.safe_io import FileMeta
from onemanband.scan import Inventory
from onemanband.schema import ValidationError, screen_free_text, validate_rules
from onemanband.scope import Scope

BODY = (
    "# Tools\n\n"
    "- Always use pnpm, never npm.\n\n"
    "- Run `pnpm test` before you push.\n\n"
    "```bash\npnpm lint\n```\n"
)


def make_inv(body=BODY, scope=Scope.ROOT, extra=()):
    files = []
    for i, (b, sc) in enumerate([(body, scope), *extra], 1):
        fid = f"F{i}"
        blocks = markdown.segment(fid, b, first_line=1)
        files.append(SourceFile(fid, f"f{i}.md", "root", sc, {}, False, FileMeta("\n", False, "0" * 64, len(b)), "project", blocks))
    return Inventory(Path("."), files, {}, {}, [], [], ["codex", "cursor"], sum(len(f.blocks) for f in files), 0)


def block_id(inv, needle, f=0):
    return next(b.id for b in inv.files[f].blocks if needle in b.text)


def rule(rid, blocks, quote, **kw):
    r = {
        "id": rid, "blocks": blocks, "quote": quote, "statement": "x", "kind": "convention", "topic": "tooling", "keys": {},
        "modality": "info", "scope": None, "audience": "all", "safety": False,
    }
    return {**r, **kw}


def full(inv, **over):
    """A valid document for BODY: every block cited or skipped."""
    h = block_id(inv, "# Tools")
    b1, b2, b3 = (block_id(inv, n) for n in ("pnpm, never", "pnpm test", "pnpm lint"))
    rules = [
        rule("R1", [b1], "Always use pnpm, never npm.", modality="must", keys={"package-manager": "pnpm"}),
        rule("R2", [b2], "Run `pnpm test` before you push.", modality="must"),
        rule("R3", [b3], "pnpm lint", kind="command"),
    ]
    return {"rules": rules, "skipped": [{"block": h, "reason": "heading"}], **over}


def check(inv, doc):
    return validate_rules(doc, inv=inv, topics=evidence.topics())


def fails(inv, doc, *, gate=None, pointer=None):
    with pytest.raises(ValidationError) as ei:
        check(inv, doc)
    if gate:
        assert ei.value.gate == gate
    if pointer:
        assert ei.value.pointer == pointer
    return ei.value


def test_valid_document_passes():
    inv = make_inv()
    rules, skipped = check(inv, full(inv))
    assert [r.id for r in rules] == ["R1", "R2", "R3"] and set(skipped.values()) == {"heading"}
    assert rules[0].scope is None and rules[0].audience == "all"


def test_quote_must_be_verbatim():
    inv = make_inv()
    doc = full(inv)
    doc["rules"][0]["quote"] = "Always use yarn, never npm."
    fails(inv, doc, pointer="/rules/0/quote")
    doc["rules"][0]["quote"] = "Always   use pnpm,\nnever npm."  # whitespace is collapsed on both sides
    check(inv, doc)
    doc["rules"][0]["quote"] = "x" * 401
    fails(inv, doc, pointer="/rules/0/quote")


def test_scope_can_only_narrow():
    inv = make_inv(scope=Scope(frozenset({"src/**"})))
    doc = full(inv)
    doc["rules"][0]["scope"] = ["src/api/**"]
    check(inv, doc)
    doc["rules"][0]["scope"] = ["**"]
    fails(inv, doc, pointer="/rules/0/scope")
    doc["rules"][0]["scope"] = ["docs/**"]
    fails(inv, doc, pointer="/rules/0/scope")


def test_must_not_requires_negation():
    inv = make_inv()
    doc = full(inv)
    doc["rules"][1]["modality"] = "must_not"
    fails(inv, doc, pointer="/rules/1/modality")
    doc["rules"][0]["modality"] = "must_not"  # "never npm" carries a negation
    doc["rules"][1]["modality"] = "must"
    check(inv, doc)
    doc["rules"][1]["modality"] = "bogus"
    fails(inv, doc, pointer="/rules/1/modality")


def test_p0_uncovered_block():
    inv = make_inv()
    doc = full(inv)
    doc["rules"].pop()
    e = fails(inv, doc, gate="P0")
    assert block_id(inv, "pnpm lint") in str(e)


def test_p0_sentence_overlap():
    inv = make_inv("- Use pnpm for installs. Deploy only from the main branch after review.\n")
    b = inv.files[0].blocks[0].id
    doc = {"rules": [rule("R1", [b], "Use pnpm for installs.")], "skipped": []}
    fails(inv, doc, gate="P0")
    doc["rules"][0]["quote"] = "Use pnpm for installs. Deploy only from the main branch after review."
    check(inv, doc)


def test_p0_literal_not_quoted():
    inv = make_inv("- Run `pnpm test` and then deploy to staging with `make ship`.\n")
    b = inv.files[0].blocks[0].id
    doc = {"rules": [rule("R1", [b], "Run `pnpm test` and then deploy to staging with")], "skipped": []}
    fails(inv, doc, gate="P0")
    doc["rules"][0]["quote"] = "Run `pnpm test` and then deploy to staging with `make ship`."
    check(inv, doc)


def test_skipped_block_with_literal_rejected():
    inv = make_inv()
    doc = full(inv)
    b3 = block_id(inv, "pnpm lint")
    doc["rules"].pop()
    doc["skipped"].append({"block": b3, "reason": "decoration"})
    fails(inv, doc, gate="P0")
    doc["skipped"][-1]["reason"] = "nonsense"
    fails(inv, doc)


def test_unknown_topic_key_rejected():
    inv = make_inv()
    doc = full(inv)
    doc["rules"][0]["keys"] = {"package-manager": "bower"}
    fails(inv, doc, pointer="/rules/0/keys")
    doc["rules"][0]["keys"] = {"made-up": "pnpm"}
    fails(inv, doc, pointer="/rules/0/keys")
    doc["rules"][0]["keys"] = {"x-team-habit": "tabs-in-docs"}
    check(inv, doc)
    doc["rules"][0]["keys"] = {"line-length": "100"}
    check(inv, doc)
    doc["rules"][0]["keys"] = {"line-length": "1"}
    fails(inv, doc, pointer="/rules/0/keys")


def test_safety_keyword_forces_true():
    inv = make_inv("- Never commit secrets to the repository.\n\n- Use two spaces.\n")
    b1, b2 = (b.id for b in inv.files[0].blocks)
    doc = {
        "rules": [
            rule("R1", [b1], "Never commit secrets to the repository.", modality="must_not", safety=False),
            rule("R2", [b2], "Use two spaces.", keys={"indent": "2"}),
        ],
        "skipped": [],
    }
    rules, _ = check(inv, doc)
    assert rules[0].safety is True and rules[1].safety is False
    doc["rules"][1]["safety"] = True  # the model may add safety, never remove it
    assert check(inv, doc)[0][1].safety is True


def test_errors_never_echo_text():
    secret = "SECRET-PAYLOAD-ZZZ"
    inv = make_inv()
    bad = []
    for edit in (
        lambda d: d["rules"][0].update(quote=secret),
        lambda d: d["rules"][0].update(statement=secret + "\n"),
        lambda d: d["rules"][0].update(topic=secret),
        lambda d: d["rules"][0].update(keys={secret: "x"}),
        lambda d: d["rules"][0].update(blocks=[secret]),
        lambda d: d["rules"][0].update(modality=secret),
        lambda d: d["rules"][0].update(kind=secret),
        lambda d: d["rules"][0].update(audience=[secret]),
        lambda d: d["rules"][0].update(scope=[secret + "\\"]),
        lambda d: d["rules"][0].update(id=secret),
        lambda d: d.update({secret: 1}),
        lambda d: d["skipped"].append({"block": secret, "reason": "heading"}),
    ):
        doc = full(inv)
        edit(doc)
        with pytest.raises(ValidationError) as ei:
            check(inv, doc)
        bad.append(str(ei.value) + ei.value.pointer)
    assert len(bad) == 12 and not any(secret in b for b in bad)


def test_ids_unique_and_one_file():
    inv = make_inv(extra=[("- Other file rule here.\n", Scope.ROOT)])
    doc = full(inv)
    doc["rules"][1]["id"] = "R1"
    fails(inv, doc, pointer="/rules/1/id")
    doc = full(inv)
    doc["rules"][0]["blocks"].append(inv.files[1].blocks[0].id)
    fails(inv, doc, pointer="/rules/0/blocks")
    for bad in ("R0", "R123456", "r1", "R01"):
        doc = full(inv)
        doc["rules"][0]["id"] = bad
        fails(inv, doc, pointer="/rules/0/id")


@pytest.mark.parametrize("s", ["a `b", "x <<< y", "a <!-- b", "a --> b", "a\nb", "# head", "a‮b", "y" * 11])
def test_screen_free_text_rejects(s):
    with pytest.raises(ValidationError):
        screen_free_text(s, max_len=10)


def test_screen_free_text_accepts():
    screen_free_text("use `pnpm` here", max_len=40)


def test_cli_validate_rules(tmp_path, monkeypatch, capsys, home):
    from onemanband import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "AGENTS.md").write_text(BODY, encoding="utf-8")
    monkeypatch.chdir(repo)
    assert cli.main(["scan", "--out", str(tmp_path / "run")]) == 0
    inv_doc = json.loads((tmp_path / "run" / "inventory.json").read_text(encoding="utf-8"))
    ids = [b["id"] for b in inv_doc["files"][0]["blocks"]]
    quotes = ["Always use pnpm, never npm.", "Run `pnpm test` before you push.", "pnpm lint"]
    doc = {
        "rules": [rule(f"R{i}", [b], q) for i, (b, q) in enumerate(zip(ids[1:], quotes, strict=True), 1)],
        "skipped": [{"block": ids[0], "reason": "heading"}],
    }
    f = tmp_path / "rules.json"
    f.write_text(json.dumps(doc), encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["validate", "rules", str(f)]) == 0
    assert capsys.readouterr().out.strip() == "OK: 3 rules, 1 skipped"
    doc["rules"].pop()
    f.write_text(json.dumps(doc), encoding="utf-8")
    assert cli.main(["validate", "rules", str(f)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("INVALID at ") and "[P0]" in out
    assert cli.main(["validate", "rules", str(tmp_path / "missing.json")]) == 2


def _one_block_doc(body, quote_of=None):
    from onemanband.batch import model_text

    inv = make_inv(body)
    h, b = inv.files[0].blocks[0].id, inv.files[0].blocks[1].id
    blk = inv.files[0].blocks[1]
    q = model_text(blk.text) if quote_of is None else quote_of
    return inv, {"rules": [rule("R1", [b], q)], "skipped": [{"block": h, "reason": "heading"}]}


@pytest.mark.parametrize(
    "body",
    [
        "# T\n\nUse key AKIAIOSFODNN7EXAMPLE for the build.\n",
        "# T\n\nAlways use pnp​m, never npm.\n",
        "# T\n\nRun `cat <<< hi` in the shell.\n",
    ],
)
def test_p0_uses_model_text(body):
    inv, doc = _one_block_doc(body)
    assert check(inv, doc)[0][0].id == "R1"


@pytest.mark.parametrize("field,val", [("kind", ["x"]), ("modality", {"a": 1})])
def test_unhashable_rule_values_invalid(field, val):
    inv = make_inv()
    doc = full(inv)
    doc["rules"][0][field] = val
    fails(inv, doc, pointer=f"/rules/0/{field}")


def test_unhashable_skip_reason_invalid():
    inv = make_inv()
    doc = full(inv)
    doc["skipped"][0]["reason"] = ["heading"]
    fails(inv, doc, pointer="/skipped/0/reason")


def test_fence_info_string_claim_rejected():
    body = "# T\n\n```bash always deploy on friday\npnpm lint\n```\n"
    inv, doc = _one_block_doc(body, quote_of="pnpm lint")
    fails(inv, doc, gate="P0")
    doc["rules"][0]["quote"] = "```bash always deploy on friday\npnpm lint"
    assert check(inv, doc)


def test_cli_validate_deep_json_and_stale_inventory(tmp_path, monkeypatch, capsys, home):
    from onemanband import cli

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "AGENTS.md").write_text(BODY, encoding="utf-8")
    monkeypatch.chdir(repo)
    assert cli.main(["scan", "--out", str(tmp_path / "run")]) == 0
    f = tmp_path / "deep.json"
    f.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["validate", "rules", str(f)]) == 1
    assert capsys.readouterr().out.startswith("INVALID")
    (repo / "AGENTS.md").write_text(BODY + "\n- Extra rule.\n", encoding="utf-8")
    assert cli.main(["validate", "rules", str(f)]) == 2
    assert "inventory changed: rescan" in capsys.readouterr().out
