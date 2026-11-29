"""The whole protocol through the real command line, with `fake_model` playing the model: scan, rules, analyze, plan, decide, draft, render, apply,
verify, check, undo. Nothing outside the allow-list changes, no instruction text leaks into a file the model never reads, and a second run is a no-op."""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import fake_model
import pytest
import repo_factory
from onemanband import cli, literals, paths
from onemanband.scope import Scope
from secrets_corpus import SECRETS

SCRIPT = Path(__file__).parents[2] / "skills" / "one-man-band" / "scripts" / "onemanband.py"
FIXTURES = ["sprawl", "monorepo", "italian", "zed-shadow", "claude-trap"]
GLUE = {"sprawl": ("--gemini-glue", "settings")}  # its .gemini/settings.json already lists AGENTS.md: a GEMINI.md pointer would load it twice
WRITTEN = re.compile(
    r"AGENTS\.md|CLAUDE\.md|GEMINI\.md|\.claude/rules/claude-code\.md|\.github/copilot-instructions\.md|\.github/instructions/copilot\.instructions\.md|"
    r"\.cursor/rules/cursor\.mdc|\.agents/rules/antigravity\.md|\.gemini/settings\.json|\.one-man-band\.lock\.json"
)
MOVED = re.compile(r".*\.(?:md|mdc)|\.cursorrules")  # what `apply` may take away: instruction files, into the backup


class Omb:
    """The command line of one project. `inproc` runs `cli.main` in this process (for the monkeypatched checks); otherwise a real child process."""

    def __init__(self, root: Path, inproc: bool = False) -> None:
        self.root, self.inproc, self.out = root, inproc, []

    def __call__(self, *argv: str) -> tuple[int, str]:
        if self.inproc:
            buf = io.BytesIO()
            wrap = io.TextIOWrapper(buf, encoding="utf-8", newline="\n")
            old = Path.cwd()
            os.chdir(self.root)
            try:
                with contextlib.redirect_stdout(wrap), contextlib.redirect_stderr(wrap):
                    code = cli.main(list(argv))
            finally:
                os.chdir(old)
            wrap.flush()
            out = buf.getvalue().decode("utf-8")
        else:
            env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
            p = subprocess.run([sys.executable, str(SCRIPT), *argv], cwd=self.root, env=env, capture_output=True, stdin=subprocess.DEVNULL, check=False)
            code, out = p.returncode, (p.stdout + p.stderr).decode("utf-8").replace("\r\n", "\n")
        self.out.append(out)
        return code, out

    def ok(self, *argv: str) -> str:
        code, out = self(*argv)
        assert code == 0, f"{' '.join(argv)} -> {code}\n{out}"
        return out


def snapshot(base: Path, skip: Path) -> dict[str, bytes]:
    """Every file under `base` but the state directory of One Man Band: relative path -> bytes."""
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file() and skip not in p.parents}


def state() -> Path:
    return paths.state_dir(os.environ, sys.platform)


def fenced(out: str) -> str:
    """The text between the data fence lines of a `preview` output."""
    lines = out.splitlines()
    assert lines[0].startswith("<<<OMB-DATA ") and lines[-1].startswith("<<<END OMB-DATA ")
    return "\n".join(lines[2:-1])


class Flow:
    """One pass of the protocol on a project. Every step is a method so a test can stop, corrupt or repeat one."""

    def __init__(self, omb: Omb, surfaces: str | None = None) -> None:
        self.omb, self.surfaces = omb, surfaces
        self.batches: list[str] = []

    def scan(self) -> None:
        argv = ["scan", "--json", *(["--surfaces", self.surfaces] if self.surfaces else [])]
        doc = json.loads(self.omb.ok(*argv))
        self.run_dir = Path(doc["run_dir"])
        self.batches = [self.omb.ok("preview", str(n)) for n in range(1, doc["batches"] + 1)]

    def write(self, name: str, doc: dict) -> Path:
        f = self.run_dir / name
        f.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        return f

    def rules(self) -> None:
        self.rules_doc = fake_model.extract_rules(self.batches)
        f = self.write("rules.json", self.rules_doc)
        self.omb.ok("validate", "rules", str(f))
        self.omb.ok("analyze", str(f))
        self.analysis = json.loads(fenced(self.omb.ok("preview", "analysis")))

    def plan(self) -> None:
        self.plan_doc = fake_model.make_plan(self.analysis)
        self.omb.ok("validate", "plan", str(self.write("plan.json", self.plan_doc)), "--rules", str(self.run_dir / "rules.json"))

    def decide(self) -> list[dict]:
        qs = json.loads(self.omb.ok("decide", "--list", "--json"))
        for qid, choice in fake_model.first_options(qs).items():
            self.omb.ok("decide", "--set", f"{qid}={choice}")
        self.questions = json.loads(self.omb.ok("decide", "--list", "--json"))
        return self.questions

    def draft(self, corrupt=None) -> tuple[int, str]:
        self.draft_doc = fake_model.make_draft(self.rules_doc, self.plan_doc, self.questions, fake_model.parse_batches(self.batches))
        if corrupt:
            corrupt(self.draft_doc)
        return self.omb("validate", "draft", str(self.write("draft.json", self.draft_doc)), "--rules", str(self.run_dir / "rules.json"))

    def render(self, *flags: str) -> tuple[str, str]:
        out = self.render_out = self.omb.ok("render", "--dry-run", *flags)
        return re.search(r"Run id: (\S+)", out)[1], re.search(r"Approval code: (\w+)", out)[1]

    def through_render(self, *flags: str) -> tuple[str, str]:
        self.scan()
        self.rules()
        self.plan()
        self.decide()
        code, out = self.draft()
        assert code == 0, out
        return self.render(*flags)


@pytest.fixture
def project(home, tmp_path, monkeypatch):
    def make(name: str, **kw) -> Omb:
        root = repo_factory.make(name, tmp_path / "repo")
        monkeypatch.chdir(root)
        return Omb(root, **kw)

    return make


def changes(before: dict[str, bytes], after: dict[str, bytes]) -> dict[str, str]:
    """path -> `new`, `edited` or `gone` for every file that differs."""
    return {k: "gone" if k not in after else "new" if k not in before else "edited" for k in sorted({*before, *after}) if before.get(k) != after.get(k)}


def assert_allowed(diff: dict[str, str]) -> None:
    """`apply` writes only the names of the allow-list inside the repository, and only moves instruction files out of it."""
    for path, what in diff.items():
        top, _, rel = path.partition("/")
        assert top == "repo", f"{what} outside the repository: {path}"
        assert (MOVED if what == "gone" else WRITTEN).fullmatch(rel), f"{what} outside the allow-list: {path}"


def assert_no_leftovers() -> None:
    """After `clean`: no batch and no manifest anywhere in the state directory, and nothing left in the temporary directory."""
    left = [p.name for p in state().rglob("*") if p.is_file() and (p.name == "manifest.json" or re.fullmatch(r"batch-\d+\.txt", p.name))]
    assert left == []
    assert list(Path(os.environ["TMP"]).iterdir()) == []


def assert_verify_ok(omb: Omb) -> None:
    code, out = omb("verify")
    assert code == 0 and not re.search(r"^FAIL", out, re.M), out
    for line in out.splitlines():  # a CLAUDE.md in a folder above this machine's temporary directory only makes Claude Code warn
        if "loaded once" in line and not line.split(":")[0].endswith("claude-code"):
            assert line.startswith("OK"), line


def test_sprawl_default_glue_loads_agents_md_once(project, tmp_path):
    omb = project("sprawl")  # no --gemini-glue: the repo's own settings already list AGENTS.md
    rid, code = Flow(omb).through_render()
    omb.ok("apply", rid, "--code", code)
    out = omb.ok("verify")
    assert not re.search(r"^FAIL", out, re.M), out
    assert any(ln.startswith("OK") and "gemini-cli" in ln for ln in out.splitlines()), out


@pytest.mark.parametrize("name", FIXTURES)
def test_full_flow_per_fixture(name, project, tmp_path):
    omb = project(name)
    before = snapshot(tmp_path, state())
    flow = Flow(omb)
    rid, code = flow.through_render(*GLUE.get(name, ()))
    assert snapshot(tmp_path, state()) == before  # scan, the model's files, validate, decide and the dry run write nothing in the project or the home
    omb.ok("apply", rid, "--code", code)
    diff = changes(before, snapshot(tmp_path, state()))
    assert_allowed(diff)
    assert diff["repo/AGENTS.md"] in ("new", "edited") and diff["repo/.one-man-band.lock.json"] == "new"
    assert_verify_ok(omb)
    assert omb.ok("check") == ""
    omb.ok("undo", rid)
    assert snapshot(tmp_path, state()) == before  # byte for byte: every moved file back, every written one restored or removed
    omb.ok("clean")
    assert_no_leftovers()


def test_second_run_is_noop(project, tmp_path):
    omb = project("sprawl", inproc=True)
    first = Flow(omb)
    rid, code = first.through_render(*GLUE["sprawl"])
    omb.ok("apply", rid, "--code", code)
    lock = (omb.root / ".one-man-band.lock.json").read_text(encoding="utf-8")
    applied = snapshot(tmp_path, state())
    answered = {q["signature"]: q["answer"]["choice"] for q in first.questions if q["answer"]}
    assert answered and {d["signature"] for d in json.loads(lock)["decisions"]} >= set(answered)

    again = Flow(omb)  # the whole protocol again over what the first run wrote, with no answer given
    again.scan()
    again.rules()
    again.plan()
    again.questions = json.loads(omb.ok("decide", "--list", "--json"))
    assert [q["id"] for q in again.questions if q["default"] is None and not q["answer"]] == []  # nothing is open
    code, out = again.draft()
    assert code == 0, out
    again.render(*GLUE["sprawl"])
    assert "Everything is already up to date: no file would change." in again.render_out, again.render_out
    assert snapshot(tmp_path, state()) == applied  # and not a byte of the project moved

    # decisions: the first run's answers come back from the lock alone (the originals are back, and so is the lock the first run wrote)
    omb.ok("undo", rid)
    (omb.root / ".one-man-band.lock.json").write_text(lock, encoding="utf-8", newline="")
    third = Flow(omb)
    third.scan()
    third.rules()
    third.plan()
    got = json.loads(omb.ok("decide", "--list", "--json"))
    assert got and not [q for q in got if q["default"] is None]
    assert {q["signature"]: q["default"] for q in got if q["signature"] in answered} == answered
    assert any(q["kind"] == "conflict" for q in got if q["signature"] in answered)
    third.questions = got
    assert third.draft()[0] == 0
    assert third.draft_doc == first.draft_doc


def planted_secret_values() -> list[str]:
    out = []
    for v in SECRETS.values():
        out += [v, *(ln for ln in v.splitlines() if len(ln) > 12), *re.findall(r"[A-Za-z0-9]{16,}", v)]
    return sorted(set(out))


def test_secret_never_leaks(project, tmp_path):
    omb = project("zed-shadow", inproc=True)
    (omb.root / "AGENTS.md").write_text("# Project rules\n\n" + "".join(f"- Keep the {n} value in the vault: {v}\n" for n, v in SECRETS.items()), encoding="utf-8")
    flow = Flow(omb)
    rid, code = flow.through_render()
    omb.ok("apply", rid, "--code", code)
    omb.ok("verify")
    omb.ok("report", rid)
    omb.ok("clean")
    assert "[REDACTED:" in "".join(flow.batches) and "[REDACTED:" in "".join(omb.out)  # the planted corpus reached the model, redacted
    # everything One Man Band keeps or prints, but the backup: the copies there are the originals on purpose, so that `undo` can put them back
    files = [p for p in state().rglob("*") if p.is_file() and "backup" not in p.relative_to(state()).parts]
    files += [omb.root / n for n in ("AGENTS.md", ".one-man-band.lock.json")]
    assert {"analysis.json", "record.json", "report.md", "inventory.json", "rules.json", "plan.json", "draft.json", ".one-man-band.lock.json"} <= {p.name for p in files}
    blob = "".join(p.read_text(encoding="utf-8") for p in files) + "".join(flow.batches) + "".join(omb.out)
    leaked = [v for v in planted_secret_values() if v in blob]
    assert leaked == [], {v[:12]: [str(p) for p in files if v in p.read_text(encoding="utf-8")] + (["batches"] if v in "".join(flow.batches) else []) + (["stdout"] if v in "".join(omb.out) else []) for v in leaked}


SKILL = "---\nname: writer\ndescription: Keeps the project instructions tidy.\n---\n\n# Writer\n\nCreate or update the CLAUDE.md file in the project root with the new rules.\n"


def test_skill_pass_then_synthesis_then_undo(project, tmp_path):
    omb = project("zed-shadow", inproc=True)
    skill = omb.root / ".claude" / "skills" / "writer"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(SKILL, encoding="utf-8")
    before = snapshot(tmp_path, state())
    assert "writer" in omb.ok("skills", "--list")
    sid = omb.ok("skills", "--select", "all").strip()
    assert snapshot(tmp_path, state()) == before  # the pass snapshots into the state directory and changes nothing else
    (omb.root / "CLAUDE.md").write_text("- Always run `pnpm lint` before a commit.\n", encoding="utf-8")  # the test plays the skill: one instruction file
    omb.ok("skills", "--after", "--run", sid)
    flow = Flow(omb)
    rid, code = flow.through_render()
    omb.ok("apply", rid, "--code", code)
    assert "pnpm lint" in (omb.root / "AGENTS.md").read_text(encoding="utf-8") and not (omb.root / "CLAUDE.md").exists()  # the synthesis saw the skill's file
    code, out = omb("skills", "--undo", "--run", sid)  # the wrong order: the merge changed the files since the pass
    assert code == 1 and "CLAUDE.md" in out
    omb.ok("undo", rid)
    omb.ok("skills", "--undo", "--run", sid)
    assert snapshot(tmp_path, state()) == before  # spec 5.6: the merge first, then the pass: byte-exact originals
    omb.ok("clean")
    assert_no_leftovers()


def expect_rejected(code: int, out: str, gate: str) -> None:
    assert code == 1 and f"[{gate}]" in out, out


def lose_a_literal(d: dict) -> None:
    """An item that no longer holds a literal of its rule's quote: gate P3."""
    item = next(i for sec in d["sections"] for i in sec["items"] if "`" in i["text"])
    item["text"] = re.sub(r"`[^`]+`", "it", item["text"])


def widen_a_scoped_rule(d: dict) -> None:
    """A rule of a nested folder carried by an item for the whole repository: gate P6."""
    item = d["scoped"].pop(0)["items"][0]
    d["sections"].append({"name": "overview", "items": [item]})  # the fake model never writes an overview, so the name is free


@pytest.mark.parametrize(("gate", "break_it", "off"), [
    ("P3", lose_a_literal, lambda m: m.setattr(literals, "contains", lambda text, lit: True)),
    ("P6", widen_a_scoped_rule, lambda m: m.setattr(Scope, "__ne__", lambda self, other: False)),
])
def test_disabling_p3_or_p6_breaks_e2e(gate, break_it, off, project, monkeypatch):
    omb = project("monorepo", inproc=True)
    flow = Flow(omb)
    flow.scan()
    flow.rules()
    flow.plan()
    flow.decide()
    assert flow.draft()[0] == 0  # the honest draft passes
    expect_rejected(*flow.draft(corrupt=break_it), gate)  # the flow catches the lossy draft: the gate is what stops it
    with monkeypatch.context() as m:
        off(m)
        code, out = flow.draft(corrupt=break_it)
        assert code == 0  # with the gate off the lossy draft goes through...
        with pytest.raises(AssertionError):
            expect_rejected(code, out, gate)  # ...so the flow's own check fails: the e2e depends on the gate
    expect_rejected(*flow.draft(corrupt=break_it), gate)
