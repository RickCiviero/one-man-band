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
