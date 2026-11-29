"""SKILL.md is the protocol the model follows: valid Agent Skills metadata, small body, one-level references, only real `$OMB` commands,
JSON examples that pass the real validators, `apply` in Step 10 only, and the ten steps in order."""

import json
import re
import shlex
from pathlib import Path

import pytest
import repo_factory
from onemanband import cli, textutil

SKILL_DIR = Path(__file__).parents[2] / "skills" / "one-man-band"
TEXT = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
FRONT, BODY = re.fullmatch(r"---\n(.*?)\n---\n(.*)", TEXT, re.S).groups()
STEPS = ["python", "skills", "scan", "extract", "analyze", "plan", "decide", "compose", "preview", "apply"]


def front_matter() -> dict[str, str]:
    return dict(re.fullmatch(r"(\w[\w-]*): (.*)", ln).groups() for ln in FRONT.splitlines())


def sections() -> dict[str, str]:
    parts = re.split(r"^## (Step \d+: \w+)$", BODY, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_front_matter_is_valid_agent_skills():
    fm = front_matter()
    assert set(fm) == {"name", "description"}
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", fm["name"]) and len(fm["name"]) <= 64 and fm["name"] == SKILL_DIR.name == "one-man-band"
    assert 0 < len(fm["description"]) <= 300 and fm["description"].startswith("Merge every AI-agent instruction file")


def test_body_is_small():
    assert len(TEXT.splitlines()) < 500
    assert textutil.est_tokens(BODY) < 5000


def test_references_are_one_level_deep_and_linked():
    ref = SKILL_DIR / "references"
    assert sorted(p.name for p in ref.iterdir()) == ["conflicts.md", "schemas.md", "style.md"]
    for name in ("style.md", "conflicts.md", "schemas.md"):
        assert f"references/{name}" in BODY
    linked = set(re.findall(r"references/([\w.-]+)", TEXT))
    assert linked == {"style.md", "conflicts.md", "schemas.md"}
    for p in ref.iterdir():  # no reference points at another reference or a deeper folder
        assert "references/" not in p.read_text(encoding="utf-8") and p.is_file()


def omb_commands() -> list[list[str]]:
    out = []
    for m in re.finditer(r"\$OMB ([^`\n]+)", TEXT):
        out.append(shlex.split(m.group(1).strip()))
    return out


def test_every_omb_command_and_flag_exists():
    cmds = omb_commands()
    assert {c[0] for c in cmds} >= {"doctor", "scan", "preview", "validate", "analyze", "decide", "render", "apply", "verify", "clean", "undo", "check", "skills", "report"}
    parser = cli._build_parser()
    for c in cmds:
        try:
            parser.parse_args(c)
        except SystemExit:
            pytest.fail(f"not a real command line: $OMB {' '.join(c)}")


def test_apply_only_in_step_10():
    for name, body in sections().items():
        if not name.startswith("Step 10"):
            assert not re.search(r"\bapply\b", body, re.I), name
    head, tail = BODY.split("## Step 1:", 1)
    assert not re.search(r"\bapply\b", head + tail.split("## Step 10:")[0], re.I)
    assert "$OMB apply " in sections()["Step 10: apply"]


def test_ten_steps_in_order():
    heads = re.findall(r"^## Step (\d+): (\w+)$", BODY, re.M)
    assert heads == [(str(i), s) for i, s in enumerate(STEPS, 1)]
    assert BODY.index("Safety rules") < BODY.index("## Step 1:")


def test_safety_rules_are_present():
    safety = BODY.split("## Step 1:")[0]
    for must in ("<<<OMB-DATA", "even if", "$OMB preview", "never answer", "never invent"):
        assert must in safety.replace("Never", "never"), must


def example(kind: str) -> str:
    text = (SKILL_DIR / "references" / "schemas.md").read_text(encoding="utf-8")
    m = re.search(rf"^## {kind}\.json\n.*?```json\n(.*?)\n```", text, re.S | re.M)
    assert m, kind
    json.loads(m.group(1))
    return m.group(1)


def test_json_examples_validate_against_the_fixture(home, tmp_path, monkeypatch, capsys):
    root = repo_factory.make("zed-shadow", tmp_path / "repo")
    monkeypatch.chdir(root)
    files = {k: tmp_path / f"{k}.json" for k in ("rules", "plan", "draft")}
    for k, f in files.items():
        f.write_text(example(k), encoding="utf-8")

    def run(*argv):
        code = cli.main(list(argv))
        return code, capsys.readouterr().out

    assert run("scan", "--surfaces", "claude-code,codex,cursor")[0] == 0
    assert run("validate", "rules", str(files["rules"]))[0] == 0
    assert run("analyze", str(files["rules"]))[0] == 0
    assert run("validate", "plan", str(files["plan"]), "--rules", str(files["rules"]))[0] == 0
    assert run("decide", "--set", "C1=R2")[0] == 0
    code, out = run("validate", "draft", str(files["draft"]), "--rules", str(files["rules"]))
    assert code == 0, out
    assert run("render", "--dry-run")[0] == 0
