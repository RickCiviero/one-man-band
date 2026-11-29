"""Recorded canary probes are oracles: the resolver must predict what the tool showed, and `verified` needs a probe."""

import json
from pathlib import Path

import pytest
from onemanband import probe, registry

PROBES = Path(__file__).resolve().parents[1] / "fixtures" / "probes"


def recorded():
    return sorted(PROBES.glob("*.json")) if PROBES.is_dir() else []


@pytest.mark.parametrize("f", recorded(), ids=lambda f: f.stem)
def test_prediction_equals_recorded_probe(f):
    rec = json.loads(f.read_text(encoding="utf-8"))
    want = probe.predict(rec["surface"])
    assert rec["cases"], "a probe without a case proves nothing"
    for case, seen in rec["cases"].items():
        assert want[case] == sorted(seen), f"{rec['surface']}/{case}: resolver and tool disagree"


def test_verified_only_with_a_matching_probe():
    have = {json.loads(f.read_text(encoding="utf-8"))["surface"] for f in recorded()}
    reg = registry.shipped()
    for sid in reg.ids():
        if reg.surface(sid)["verified"]:
            assert sid in have, f"{sid} is marked verified but no probe is recorded"
