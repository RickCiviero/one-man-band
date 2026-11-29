"""Every test cited in the security docs exists, and the ASVS map has no blank or unjustified row."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEC = ROOT / "docs" / "security"
CITE = re.compile(r"`(tests/[\w/]+\.py::\w+)`")
DOCS = ["SECURITY.md", "COMPLIANCE.md", "docs/security/threat-model.md", "docs/security/asvs-l2.md", "docs/security/data-flow.md"]


def _collected():
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout
    return {line.split("[")[0].strip() for line in out.splitlines() if "::" in line}


def test_the_security_documents_exist():
    for d in DOCS:
        assert (ROOT / d).is_file(), d


def test_every_cited_test_exists():
    cited = {c for d in DOCS for c in CITE.findall((ROOT / d).read_text(encoding="utf-8"))}
    assert len(cited) >= 30
    missing = sorted(cited - _collected())
    assert not missing, missing


def test_threat_model_rows_have_a_control_and_a_test():
    rows = [r for r in (SEC / "threat-model.md").read_text(encoding="utf-8").splitlines() if re.match(r"\| [a-g]\d+ \|", r)]
    assert len(rows) >= 21
    advs = {r[2] for r in rows}
    assert advs == set("abcdefg")
    for r in rows:
        assert re.search(r"\bS(1[0-5]|[1-9])\b", r) and CITE.search(r), r


def test_asvs_map_has_no_blank_row_and_covers_the_chapters():
    rows = [r for r in (SEC / "asvs-l2.md").read_text(encoding="utf-8").splitlines() if re.match(r"\| V\d+\.\d+\.\d+ \|", r)]
    chapters = {r.split("|")[1].strip().split(".")[0] for r in rows}
    assert chapters == {"V1", "V5", "V7", "V8", "V10", "V12", "V14"}
    for r in rows:
        cells = [c.strip() for c in r.strip().strip("|").split("|")]
        assert len(cells) == 3 and all(cells), r
        status = cells[1]
        assert status.startswith("met") or status.startswith("N/A"), r
        assert (status.startswith("met") and CITE.search(cells[2])) or (status.startswith("N/A") and len(cells[2]) >= 6), r


def test_the_lock_decision_limit_is_stated_honestly():
    t = (SEC / "threat-model.md").read_text(encoding="utf-8")
    assert "non-safety" in t and "23f950f" in t


def test_compliance_has_the_admin_policy_example():
    c = (ROOT / "COMPLIANCE.md").read_text(encoding="utf-8")
    for k in ("deny_surfaces", "user_level", "max_batches", "require_lossless", 'skill_run = "run"'):
        assert k in c


def test_security_policy_terms():
    s = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    for k in ("72 hours", "30 days", "security/advisories/new"):
        assert k in s
