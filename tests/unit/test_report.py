import os
import sys

from onemanband import cli, report, route
from onemanband.writers import GlueOptions
from route_support import validated_run

SENTENCE = "Always rotate the staging keys on Fridays"


def test_token_table_marks_a_rise_in_amber():
    t = report.token_table([("claude-code", 3120, 1410), ("antigravity", 0, 1410), ("cursor", 2610, 2725)])
    rows = {line.split()[0]: line for line in t.splitlines()[1:]}
    assert "-55%" in rows["claude-code"] and "[amber]" not in rows["claude-code"]
    assert "+1,410" in rows["antigravity"] and "[amber]" in rows["antigravity"] and "+4%" in rows["cursor"] and "[amber]" in rows["cursor"]


def test_break_even():
    assert "after ~13 session(s) of claude-code" in report.break_even(38000, "claude-code", 3000)
    assert "saves nothing" in report.break_even(38000, "codex", 0) and "~38000 session" in report.break_even(38000, "codex", 1)


def test_report_has_no_instruction_text(home, tmp_path, monkeypatch, capsys):
    files = {"AGENTS.md": f"- {SENTENCE}.\n", "CLAUDE.md": "- Always use `vitest` for tests.\n"}
    root, run = validated_run(tmp_path, monkeypatch, files=files, surfaces="claude-code,codex")
    rec = route.dry_run(run, options=GlueOptions(["claude-code", "codex"], "none", "import", False), env=os.environ, platform=sys.platform)
    assert SENTENCE not in rec.report_md and "vitest" not in rec.report_md and SENTENCE not in rec.lock_text
    assert "AGENTS.md (rewritten)" in rec.report_md and "CLAUDE.md (moved to backup)" in rec.report_md and "Surface" in rec.report_md
    assert SENTENCE in capsys.readouterr().out  # the diff the owner approves shows the text; the report never does
    assert cli.main(["report", rec.run_id]) == 0
    out = capsys.readouterr().out
    assert out == rec.report_md and SENTENCE not in out
