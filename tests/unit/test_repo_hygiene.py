"""This repository follows its own rule: the only instruction-named file is the root AGENTS.md (and an optional CLAUDE.md shim)."""

from pathlib import Path

from onemanband.check import inventory

ROOT = Path(__file__).resolve().parents[2]


def test_only_the_root_agents_md_is_an_instruction_file():
    assert set(inventory(ROOT)) <= {"AGENTS.md", "CLAUDE.md"}


def test_pre_commit_hooks_declared():
    text = (ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    for want in ("id: one-man-band-check", "entry: one-man-band check", "id: one-man-band-fix-mirrors", "entry: one-man-band check --fix-mirrors",
                 "language: python", "pass_filenames: false"):
        assert want in text
