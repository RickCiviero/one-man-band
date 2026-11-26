import copy
import json

import pytest
from onemanband.registry import SURFACE_IDS, TIER1, TIER2, TIER3, load_registry

ENTRY = {"pattern": "AGENTS.md", "kind": "root", "walk": "root", "activation": "always"}


def good():
    return {"schema": 1, "as_of": "2026-11-25", "surfaces": {"codex": {"tier": 1, "tool": "Codex", "project": [dict(ENTRY)], "verified": False}}}


def write(tmp_path, data):
    p = tmp_path / "registry.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_shipped_registry_loads_with_every_surface():
    reg = load_registry()
    assert set(reg.ids()) == SURFACE_IDS
    assert reg.ids(1) == list(TIER1) and reg.ids(2) == list(TIER2) and reg.ids(3) == list(TIER3)
    assert reg.as_of == "2026-11-25"
    assert {"root", "nested", "rule"} <= reg.kinds()
    assert all(not reg.surface(i)["verified"] and reg.surface(i)["project"] for i in reg.ids())


def test_registry_schema_rejects_unknown_keys(tmp_path):
    assert load_registry(write(tmp_path, good())).ids() == ["codex"]
    mutations = (
        lambda d: d.update(extra=1),
        lambda d: d["surfaces"]["codex"].update(extra=1),
        lambda d: d["surfaces"]["codex"]["project"][0].update(extra=1),
        lambda d: d["surfaces"]["codex"].update(limits={"extra": 1}),
        lambda d: d["surfaces"].update(nope=copy.deepcopy(d["surfaces"]["codex"])),  # unknown surface id
        lambda d: d["surfaces"]["codex"]["project"].append(dict(ENTRY)),  # duplicate pattern
        lambda d: d.update(as_of="2026-13-45"),
        lambda d: d.update(as_of="25 Nov 2026"),
        lambda d: d["surfaces"]["codex"]["project"][0].update(walk="sideways"),
        lambda d: d["surfaces"]["codex"].update(tier=2),
        lambda d: d.update(schema=2),
    )
    for mutate in mutations:
        d = good()
        mutate(d)
        with pytest.raises(ValueError):
            load_registry(write(tmp_path, d))
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError):
        load_registry(tmp_path / "broken.json")


def test_registry_records_the_docs_task7_read():
    reg = load_registry()
    cli = reg.surface("copilot-cli")
    assert any("github/docs" in u and u.endswith("add-custom-instructions.md") for u in cli["sources"])
    for sid in ("copilot-vscode", "copilot-github", "copilot-instructions-only"):
        assert any("github/docs" in u and u.endswith("custom-instructions-support.md") for u in reg.surface(sid)["sources"])
    for sid in ("copilot-cli", "copilot-github", "copilot-vscode", "copilot-instructions-only", "gemini-cli"):
        assert any("mirror" in n for n in reg.surface(sid)["notes"]), sid  # a mirror is labelled as one
    assert any(".md or .mdc" in n for n in reg.surface("gemini-cli")["notes"])


def test_registry_records_the_docs_task8_read():
    reg = load_registry()
    zed, cline, wind, junie = (reg.surface(s) for s in ("zed", "cline", "windsurf", "junie"))
    assert any("prompts.rs" in u for u in zed["sources"]) and any("agent.rs" in u for u in zed["sources"])
    assert any("mirror" in n for n in zed["notes"])  # zed.dev/docs/ai/rules gave a 404: the copy in the repository is labelled as the mirror it is
    assert any("cline-rules.mdx" in u for u in cline["sources"]) and any("fails open" in n for n in cline["notes"])
    assert [(e["pattern"], e["walk"]) for e in cline["project"][:2]] == [(".clinerules/*.md", "root"), (".cline/rules/*.md", "root")]  # direct children only
    assert ".clinerules" in {e["pattern"] for e in cline["project"]}  # the single legacy file
    assert all(e["frontmatter"] == ["paths", "disabled", "enabled"] for e in cline["project"][:2])  # every key the resolver reads
    assert any("`disabled` and `enabled`" in n and "source-only, unverified" in n for n in cline["notes"])  # the two flags come from the source, not the docs
    assert "~/.devin/rules/*.md" in {e["pattern"] for e in wind["user"]} and any("only .devin/global_rules.md loads" in n for n in wind["notes"])
    for sid in ("opencode", "amp"):  # the docs: from the working directory up; CLAUDE.md (Amp: AGENT.md too) only where a directory has no AGENTS.md
        entries = reg.surface(sid)["project"]
        assert {e["walk"] for e in entries} == {"ancestors"} and {e["kind"] for e in entries if e["pattern"] != "AGENTS.md"} == {"fallback"}
        assert any("opencode.ai" in u or "ampcode.com" in u for u in reg.surface(sid)["sources"])
        assert any("stops at the project root" in n and "home" in n.lower() for n in reg.surface(sid)["notes"])  # the resolver's walk is shorter than the docs'
    assert any("did not resolve" in n for n in junie["notes"])  # the Junie pages could not be reached: said so, not guessed
