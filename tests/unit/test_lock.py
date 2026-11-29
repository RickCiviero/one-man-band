import json

import pytest
from onemanband import decide, lock
from onemanband.lock import Lock, LockError

SHA = "a" * 64


def sample():
    return Lock(
        ["claude-code", "codex"], {"claude_glue": "none", "gemini_glue": "import", "keep_scoped": False}, {"path": "AGENTS.md", "sha256": SHA},
        [{"path": "CLAUDE.md", "sha256": SHA}], [{"path": ".github/copilot-instructions.md", "of": "AGENTS.md"}],
        [{"path": ".cursor/rules/cursor.mdc", "sha256": SHA}],
        [{"signature": "s" * 64, "kind": "drops", "choice": "apply"}, {"signature": "t", "kind": "conflict", "choice": "custom", "text": "my words"}],
        ["docs/**"], [{"path": ".cursorrules", "sha256": SHA, "disposition": "consolidated"}],
    )


def test_lock_dump_is_sorted_lf_and_round_trips(tmp_path):
    text = lock.dump(sample())
    assert text.endswith("}\n") and "\r" not in text and text.index('"canonical"') < text.index('"version"')
    (tmp_path / lock.NAME).write_text(text, encoding="utf-8", newline="\n")
    assert lock.load(tmp_path / lock.NAME) == sample() and lock.dump(lock.load(tmp_path / lock.NAME)) == text


def mutate(fn):
    doc = json.loads(lock.dump(sample()))
    fn(doc)
    return json.dumps(doc)


@pytest.mark.parametrize("fn", [
    lambda d: d.update(extra=1),  # an unknown key
    lambda d: d.pop("sources"),
    lambda d: d.update(schema=2),
    lambda d: d.update(schema=True),
    lambda d: d.update(tool="other"),
    lambda d: d["options"].update(surprise=True),
    lambda d: d["options"].update(claude_glue="maybe"),
    lambda d: d["canonical"].update(sha256="nothex"),
    lambda d: d["canonical"].update(path="../AGENTS.md"),
    lambda d: d["glue"][0].update(path="/etc/passwd"),
    lambda d: d["glue"][0].update(path="C:\\x"),
    lambda d: d["glue"][0].update(extra=1),
    lambda d: d["decisions"][0].update(text="x" * 241),
    lambda d: d["decisions"][0].update(choice=3),
    lambda d: d["sources"][0].update(disposition="deleted"),
    lambda d: d.update(surfaces="claude-code"),
])
def test_lock_schema_strict(fn):
    with pytest.raises(LockError):
        lock.loads(mutate(fn))


def test_lock_rejects_junk_and_oversize(tmp_path):
    for text in ("", "[]", "{", "null"):
        with pytest.raises(LockError):
            lock.loads(text)
    big = tmp_path / lock.NAME
    big.write_text(" " * (lock.MAX_LOCK + 1), encoding="utf-8")
    with pytest.raises(OSError):
        lock.load(big)


def test_decisions_of_the_lock_are_the_previous_answers(tmp_path):
    (tmp_path / lock.NAME).write_text(lock.dump(sample()), encoding="utf-8", newline="\n")
    assert [d["signature"] for d in decide.lock_decisions(tmp_path)] == ["s" * 64, "t"]
    (tmp_path / lock.NAME).write_text("{}", encoding="utf-8")
    assert decide.lock_decisions(tmp_path) == [] and decide.lock_decisions(tmp_path / "none") == []
