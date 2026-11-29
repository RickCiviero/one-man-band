"""Fuzzing (spec 10.3): the frontmatter parser, the Markdown segmenter, the import resolver, the glob matcher, the three validators and the lock
reader. The property: no exception but the declared ones, and no file written, moved or removed outside the temporary folder of the example.

200 examples per run; `OMB_FUZZ_EXAMPLES=20000` for the nightly run (`.github/workflows/fuzz.yml`)."""

import copy
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest
from corpus import rules_for, topics
from gates_support import PRIVATE, check, draft, world
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from onemanband import frontmatter, lock, markdown, scan
from onemanband.analyze import analyze
from onemanband.batch import model_text
from onemanband.imports import resolve
from onemanband.model import Plan
from onemanband.schema import ValidationError, validate_plan, validate_rules
from onemanband.scope import glob_match

pytestmark = pytest.mark.fuzz
EXAMPLES = int(os.environ.get("OMB_FUZZ_EXAMPLES", "200"))
CFG = settings(max_examples=EXAMPLES, deadline=None, suppress_health_check=list(HealthCheck))

# ---------------------------------------------------------------------------------------------------------------- the write guard
_WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
_guard = {"allowed": None, "bad": []}


def _hook(event, args):
    allowed = _guard["allowed"]
    if allowed is None:
        return
    if event == "open":
        path, mode, flags = args
        writes = (isinstance(flags, int) and flags & _WRITES) or (isinstance(mode, str) and any(c in mode for c in "wax+"))
        touched = [path] if writes else []
    elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod"):
        touched = [args[0]]
    elif event in ("os.symlink", "os.link"):  # (src, dst, ...): a link makes a new name, and can aim at one outside
        touched = list(args[:2])
    elif event in ("os.rename", "shutil.move", "shutil.copyfile"):
        touched = list(args[:2])
    else:
        return
    for p in touched:
        if isinstance(p, int):
            continue
        if not Path(os.path.abspath(os.fsdecode(p))).is_relative_to(allowed):
            _guard["bad"].append((event, str(p)))


sys.addaudithook(_hook)


class Sandbox:
    """A temporary folder. While it is open, any write outside it is recorded, and the example fails."""

    def __enter__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="omb-fuzz-")).resolve()
        _guard["allowed"], _guard["bad"] = self.dir, []
        return self.dir

    def __exit__(self, *exc):
        bad, _guard["allowed"] = _guard["bad"], None
        shutil.rmtree(self.dir, ignore_errors=True)
        assert bad == [], bad


# ---------------------------------------------------------------------------------------------------------------- strategies
FRAGMENTS = [
    "---\n", "---", "\n", "\r\n", "key: value\n", "globs: [a, b]\n", "- item\n", "  - nested: x\n", "&a ", "*a", "!!str ", "!tag ", "\t", '"', "'", "#",
    "[", "]", ",", ":", "{", "}", "<!--", "-->", "```\n", "~~~\n", "# H\n", "## H2\n", "- b\n", "1. n\n", "| a | b |\n|---|---|\n", "> q\n",
    "@a.md ", "@../x ", "@~/y ", "@/etc/p ", "`", "<<<", "​", "‮", "\U000e0041", "\x00", "é", "**", "*.py", "{a,b}", "..", "/", chr(92),
]
texts = st.lists(st.one_of(st.sampled_from(FRAGMENTS), st.text(max_size=12)), max_size=40).map("".join)
globs = st.lists(st.sampled_from(["*", "**", "?", "[a-z]", "{a,b,c}", "{a,{b,c}}", "a", "b", "/", ".", "!", "-", "[", "]", "{", "}", ",", chr(92)]), max_size=30).map("".join)
paths_ = st.lists(st.sampled_from(["a", "b", "c.py", "..", ".", "", "d"]), max_size=8).map("/".join)
json_leaf = st.one_of(st.none(), st.booleans(), st.integers(-2, 2**70), st.floats(allow_nan=False), st.text(max_size=30), st.sampled_from(FRAGMENTS))
json_any = st.recursive(json_leaf, lambda c: st.one_of(st.lists(c, max_size=5), st.dictionaries(st.text(max_size=8), c, max_size=5)), max_leaves=30)


def _spots(o, out):
    """Every (container, key) in a JSON value."""
    if isinstance(o, dict):
        out.extend((o, k) for k in o)
        for v in list(o.values()):
            _spots(v, out)
    elif isinstance(o, list):
        out.extend((o, i) for i in range(len(o)))
        for v in o:
            _spots(v, out)
    return out


def mutated(doc):
    """`doc` with one or two random edits at random places: another value, a removed key, an added key."""

    @st.composite
    def build(draw):
        d = copy.deepcopy(doc)
        for _ in range(draw(st.integers(1, 2))):
            spots = _spots(d, []) + [(d, draw(st.text(max_size=6)))] * isinstance(d, dict)
            holder, key = spots[draw(st.integers(0, len(spots) - 1))]
            if draw(st.booleans()) and (key in holder if isinstance(holder, dict) else True):
                holder.pop(key)
            else:
                holder[key] = draw(json_any)
        return d

    return build()


# ---------------------------------------------------------------------------------------------------------------- the parsers
@CFG
@given(texts)
def test_fuzz_frontmatter_parse(text):
    with Sandbox():
        try:
            fm, body, start, broken = frontmatter.parse(text)
        except frontmatter.FrontmatterError:
            return
        assert isinstance(fm, dict) and isinstance(body, str) and start >= 1 and isinstance(broken, bool)


@CFG
@given(texts, st.integers(1, 50))
def test_fuzz_markdown_segment(text, first):
    with Sandbox():
        blocks = markdown.segment("F1", text, first_line=first)
        assert all(first <= b.start <= b.end for b in blocks) and len({b.id for b in blocks}) == len(blocks)
        assert all(isinstance(model_text(b.text), str) for b in blocks)


@CFG
@given(texts, st.sampled_from(["claude", "gemini", "antigravity", "copilot-cli", "codex"]), st.dictionaries(st.sampled_from(["a.md", "b.md", "x/c.md"]), texts, max_size=3))
def test_fuzz_import_resolver(text, dialect, files):
    with Sandbox() as d:
        for rel, body in files.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(body, encoding="utf-8")
        edges = resolve("CLAUDE.md", text, dialect=dialect, root=d)
        assert len(edges) <= 2000
        for e in edges:
            if e.status == "ok":
                assert not Path(e.target).is_absolute() and ".." not in e.target.split("/")


@CFG
@given(globs, paths_, st.booleans())
def test_fuzz_glob_matcher(pattern, path, case):
    with Sandbox():
        try:
            assert isinstance(glob_match(pattern, path, case_sensitive=case), bool)
        except ValueError:
            pass  # declared: a pattern that cannot be read


# ---------------------------------------------------------------------------------------------------------------- the lock reader
GOOD_LOCK = {
    "schema": 1, "tool": "one-man-band", "version": "1.0.0", "surfaces": ["codex"], "options": {"mode": "lossless"},
    "canonical": {"path": "AGENTS.md", "sha256": "a" * 64}, "glue": [{"path": "CLAUDE.md", "sha256": "b" * 64}],
    "mirrors": [{"path": "X.md", "of": "AGENTS.md"}], "private": [], "decisions": [{"signature": "s", "kind": "conflict", "choice": "R1"}],
    "excludes": ["a/**"], "sources": [{"path": "AGENTS.md", "sha256": "c" * 64, "disposition": "consolidated"}],
}


@CFG
@given(st.one_of(mutated(GOOD_LOCK), json_any, st.text(max_size=200)))
def test_fuzz_lock_reader(doc):
    raw = doc if isinstance(doc, str) else json.dumps(doc)
    with Sandbox() as d:
        try:
            lk = lock.loads(raw)
        except lock.LockError:
            lk = None
        if lk is not None:  # whatever it accepts has the shape the rest of the program relies on
            assert not Path(lk.canonical["path"]).is_absolute() and ".." not in lk.canonical["path"].split("/")
            assert all(".." not in e["path"].split("/") for e in (*lk.glue, *lk.private, *lk.mirrors))
        (d / lock.NAME).write_bytes(raw.encode("utf-8", "replace"))
        try:
            lock.load(d / lock.NAME)
        except lock.LockError:
            pass


# ---------------------------------------------------------------------------------------------------------------- the three validators
@pytest.fixture(scope="module")
def real(tmp_path_factory):
    root = tmp_path_factory.mktemp("fuzz") / "repo"
    (root / ".git").mkdir(parents=True)
    (root / "AGENTS.md").write_text("# T\n\n- Always run `pnpm test` before pushing.\n- Never print the API key.\n", encoding="utf-8")
    inv = scan.scan(root, surfaces=["codex"], mode="lossless", keep_scoped=False, user_level="off", excludes=[], claude_mode="claude-md-or-agents-md",
                    env={"HOME": str(root.parent / "home")}, platform="linux", home=root.parent)
    return inv, rules_for(inv), topics()


@CFG
@given(st.data())
def test_fuzz_validate_rules(real, data):
    inv, good, topic_catalog = real
    doc = data.draw(st.one_of(mutated(good), json_any))
    with Sandbox():
        try:
            rules, _ = validate_rules(doc, inv=inv, topics=topic_catalog)
        except ValidationError:
            return
        assert all(r.id and r.blocks for r in rules)


PLAN = {"version": 1, "merges": [], "conflicts": [], "drops": [], "private": [{"rule": "R5", "surface": "claude-code"}], "verbatim": []}


@CFG
@given(st.one_of(mutated(PLAN), json_any))
def test_fuzz_validate_plan(doc):
    rules, inv = world("R1", "R2", "R3", "R4", "R5")
    found = analyze(inv, rules, [], surfaces=["claude-code"])
    with Sandbox():
        try:
            plan = validate_plan(doc, analysis=found, rules=rules, evidence=[], mode="lossless", selected=["claude-code"])
        except ValidationError:
            return
        assert isinstance(plan, Plan)


@CFG
@given(st.one_of(mutated(draft()), json_any))
def test_fuzz_validate_draft(doc):
    with Sandbox():
        try:
            check(doc, plan=PRIVATE)
        except ValidationError:
            pass


@pytest.mark.parametrize("op", ["symlink", "link", "truncate", "chmod"])
def test_write_guard_catches_links_truncate_and_chmod(op, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    with pytest.raises(AssertionError), Sandbox() as box:
        if op == "symlink":
            os.symlink(box / "a", outside.with_name("l"))
        elif op == "link":
            os.link(outside, box / "h")
        elif op == "truncate":
            os.truncate(outside, 0)
        else:
            os.chmod(outside, 0o600)
    assert outside.read_text(encoding="utf-8") == "x" or op == "truncate"
