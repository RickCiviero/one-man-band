"""ProjectView changes of Task 9: is_dir and exists as view methods (disk-backed by default, virtual on request), one link-versus-unreadable
rule for every candidate read, no walking through links, user excludes, a fresh copy per resolver, and a `unread` that answers only for the
exact names the walk skipped."""

import os
import time
from pathlib import Path

from fs_support import build, ignores_case, link_dir, put
from onemanband import surfaces
from onemanband import view as view_mod
from onemanband.safe_io import UnsafePathError
from onemanband.surfaces import RESOLVERS, ResolveContext, read_user
from onemanband.view import ProjectView

BIG = "x" * (1_048_576 + 1)


def run(view, sid, tmp_path):
    return RESOLVERS[sid](view, ResolveContext(cwd=view.root, env={"HOME": str(tmp_path / "nohome")}, platform="linux"))


def got(acts):
    return [(a.file, a.state, a.reason) for a in acts]


# ---- R6: is_dir and exists are view methods ------------------------------------------------------------------------------------------------


def test_is_dir_and_exists_are_disk_backed_by_default(tmp_path):
    root = build(tmp_path, {".clinerules/notes.txt": "x\n", ".rules": "r\n", "AGENTS.md": "a\n"})
    v = ProjectView.from_disk(root, home=root.parent)
    assert v.is_dir(".clinerules") and not v.is_dir(".rules") and not v.is_dir("nothing")  # a folder holding no Markdown is still a folder
    assert v.exists(".rules") and v.exists(".clinerules") and v.exists("AGENTS.md") and not v.exists("nothing")


def test_is_dir_does_not_follow_a_link_and_exists_sees_it(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    put(tmp_path / "outside", "note.txt", "behind the link\n")
    link_dir(root / "linked", tmp_path / "outside")
    v = ProjectView.from_disk(root, home=root.parent)
    assert not v.is_dir("linked") and v.exists("linked")  # present, but never taken for a folder of ours


def test_a_virtual_view_answers_from_its_own_tree_not_from_the_disk(tmp_path):
    root = tmp_path / "nowhere"  # there is no such directory on the disk
    # Zed: `.rules` is served by the fallback (a non-Markdown name); in the pending tree it is a folder, so Zed skips it and takes AGENTS.md
    served = {".rules": "r\n"}.get
    plain = ProjectView.from_texts(root, {"AGENTS.md": "a\n"}, fallback=served)  # no hooks: the disk is asked, and the disk has nothing
    virtual = ProjectView.from_texts(root, {"AGENTS.md": "a\n"}, fallback=served, is_dir=lambda rel: rel == ".rules")
    assert not plain.is_dir(".rules") and virtual.is_dir(".rules") and not virtual.is_dir("AGENTS.md")
    assert got(run(plain, "zed", tmp_path))[0] == (".rules", "always", None)
    assert got(run(virtual, "zed", tmp_path))[0] == ("AGENTS.md", "always", None)
    # Cline: `.clinerules` is the legacy single file unless it is a folder
    texts = {".clinerules": "single file\n"}
    assert (".clinerules", "always", "unverified") in got(run(ProjectView.from_texts(root, texts), "cline", tmp_path))
    folder = ProjectView.from_texts(root, texts, is_dir=lambda rel: rel == ".clinerules")
    assert ".clinerules" not in [a.file for a in run(folder, "cline", tmp_path)]
    # Windsurf: the legacy global rules are shadowed by a `.devin/global_rules.md` that exists, though the view holds no such file
    texts = {".windsurf/global_rules.md": "w\n"}
    assert got(run(ProjectView.from_texts(root, texts), "windsurf", tmp_path)) == [(".windsurf/global_rules.md", "always", None)]
    pending = ProjectView.from_texts(root, texts, exists=lambda rel: rel in texts or rel == ".devin/global_rules.md")
    assert pending.exists(".devin/global_rules.md") and not pending.exists("nothing")
    assert got(run(pending, "windsurf", tmp_path)) == [(".windsurf/global_rules.md", "shadowed", "overridden-by:.devin/global_rules.md")]


# ---- R3: a link is `link`, any other OSError is `unreadable` -------------------------------------------------------------------------------


def test_from_disk_reports_link_and_unreadable_apart(tmp_path, monkeypatch):
    root = build(tmp_path, {"AGENTS.md": "a\n", "CLAUDE.md": "b\n", "GEMINI.md": "c\n"})
    real = view_mod.read_instruction

    def fake(path, *, root, **kw):
        if Path(path).name == "AGENTS.md":
            raise UnsafePathError("a link on the way")
        if Path(path).name == "CLAUDE.md":
            raise PermissionError("denied")
        return real(path, root=root, **kw)

    monkeypatch.setattr(view_mod, "read_instruction", fake)
    v = ProjectView.from_disk(root, home=root.parent)
    assert [(f.code, f.path, f.severity) for f in v.findings] == [("link", "AGENTS.md", "warn"), ("unreadable", "CLAUDE.md", "warn")]
    assert sorted(v.files) == ["GEMINI.md"] and v.unread("AGENTS.md") == "link" and v.unread("CLAUDE.md") == "unreadable" and v.unread("GEMINI.md") is None


# ---- the walk never goes through a link -----------------------------------------------------------------------------------------------------


def test_from_disk_does_not_walk_into_a_link_to_a_directory(tmp_path, monkeypatch):
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    put(tmp_path / "outside", "AGENTS.md", "behind the link\n")
    link_dir(root / "docs", tmp_path / "outside")
    listed = []
    real = os.scandir
    monkeypatch.setattr(os, "scandir", lambda p=".": (listed.append(os.fspath(p)), real(p))[1])
    v = ProjectView.from_disk(root, home=root.parent)  # os.walk goes into a junction on Windows; this walk must not
    assert sorted(v.files) == ["AGENTS.md"] and v.findings == []  # discovery, not the view, reports a link to a folder
    behind = (os.path.normcase(str(root / "docs")), os.path.normcase(str(tmp_path / "outside")))
    assert listed and not [p for p in listed if os.path.normcase(p).startswith(behind)]


def test_excludes_keep_files_and_folders_out_of_the_view(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "a\n", "legacy/AGENTS.md": "l\n", "docs/AGENTS.md": "d\n", "docs/notes.md": "n\n", "docs/skip/AGENTS.md": "s\n"})
    v = ProjectView.from_disk(root, home=root.parent, excludes=["legacy/**", "docs/skip/*"])
    assert sorted(v.files) == ["AGENTS.md", "docs/AGENTS.md"]  # the other folders and files are left out; `docs/notes.md` is no instruction file


def test_gitmodule_paths_come_from_the_file(tmp_path):
    root = build(tmp_path, {".gitmodules": '[submodule "a"]\n\tpath = libs/a\n\turl = x\n[submodule "b"]\n\tpath = tools/b/\n'})
    assert view_mod.gitmodule_paths(root) == ("libs/a", "tools/b")
    assert view_mod.gitmodule_paths(tmp_path / "none") == ()


# ---- Zed residual: `unread` answers only for the exact names the walk skipped --------------------------------------------------------------


def test_unread_answers_only_for_names_the_walk_skipped(tmp_path):
    root = build(tmp_path, {"agents.md": BIG})  # over the cap, and in lower case
    v = ProjectView.from_disk(root, home=root.parent)
    assert v.unread("agents.md") == "oversized"
    # on a disk that ignores case a probe of `AGENTS.md` would open `agents.md` and answer "oversized" for a name that is not there
    assert v.unread("AGENTS.md") is None
    assert not v.exists("nothing-here") and ignores_case(tmp_path) in (True, False)


def test_zed_does_not_see_a_differently_cased_oversized_file(tmp_path):
    root = build(tmp_path, {"agents.md": BIG, "CLAUDE.md": "c\n"})
    v = ProjectView.from_disk(root, home=root.parent)
    assert got(run(v, "zed", tmp_path)) == [("CLAUDE.md", "always", None)]  # `AGENTS.md` is not a name of this tree, whatever the disk says


def test_read_user_applies_the_same_link_and_unreadable_rule(tmp_path, monkeypatch):
    root = build(tmp_path, {"AGENTS.md": "a\n"})
    v = ProjectView.from_disk(root, home=root.parent)
    (tmp_path / "ok.json").write_text("{}", encoding="utf-8")
    (tmp_path / "big.json").write_bytes(b"x" * (1_048_576 + 1))
    (tmp_path / "linked.json").write_text("{}", encoding="utf-8")
    assert read_user(v, tmp_path / "ok.json") == "{}" and read_user(v, tmp_path / "gone.json", missing_ok=True) is None and v.findings == []
    assert read_user(v, tmp_path / "big.json") is None and read_user(v, tmp_path / "gone.json") is None
    monkeypatch.setattr(surfaces, "is_link", lambda p: p.name == "linked.json")  # stands in for a symlink or a junction
    assert read_user(v, tmp_path / "linked.json") is None
    assert [(f.code, Path(f.path).name, f.severity) for f in v.findings] == [
        ("oversized", "big.json", "warn"), ("unreadable", "gone.json", "warn"), ("link", "linked.json", "warn"),
    ]


# ---- one view per resolver --------------------------------------------------------------------------------------------------------------------


def test_fresh_copy_has_its_own_findings_and_shares_the_rest(tmp_path):
    root = build(tmp_path, {"AGENTS.md": "a\n", "big.md": BIG})
    v = ProjectView.from_disk(root, home=root.parent)
    base = list(v.findings)
    f = v.fresh()
    f.add("double-load", "AGENTS.md", "warn", "x")
    assert v.findings == base and f.findings == [*base, f.findings[-1]]
    assert f.files is v.files and f.read is v.read and f.root == v.root


# ---- review fixes: the cap counts instruction files only; .gitmodules is read in linear time --------------------------------------------------------


def docs(n):
    return {f"docs/d{i}.md": f"Doc {i}.\n" for i in range(n)}


def test_the_cap_counts_instruction_files_only_and_the_walk_never_stops_for_documents(tmp_path):
    root = build(tmp_path, {**docs(2001), "AGENTS.md": "a\n", "src/AGENTS.md": "s\n", ".cursor/rules/old.md": "plain\n"})
    v = ProjectView.from_disk(root, home=root.parent)  # 2 001 documents: more than the cap of 2 000, and none of them is an instruction file
    assert sorted(v.files) == [".cursor/rules/old.md", "AGENTS.md", "src/AGENTS.md"]  # a Markdown file in a rules folder is held: Cursor reports it
    assert v.findings == []
    assert v.read("docs/d0.md") == "Doc 0.\n" and v.read("docs/d2000.md") == "Doc 2000.\n"  # every other document is served by the disk fallback
    capped = ProjectView.from_disk(root, home=root.parent, max_files=2)  # the cap is about instruction files
    assert sorted(capped.files) == [".cursor/rules/old.md", "AGENTS.md"]
    assert [(f.code, f.path) for f in capped.findings] == [("too-many-files", "src/AGENTS.md")]  # said once, for the first file left out
    assert capped.read("docs/d1500.md") == "Doc 1500.\n"  # and the walk went on to the end


def test_a_name_a_tool_is_configured_with_is_loaded_on_request_wherever_it_lies(tmp_path):
    root = build(tmp_path, {**docs(30), "CONTEXT.md": "c\n", "pkg/CONTEXT.md": "n\n", "pkg/big/CONTEXT.md": BIG, "REVIEW.md": "r\n", "pkg/REVIEW.md": "n\n"})
    v = ProjectView.from_disk(root, home=root.parent)
    assert sorted(v.files) == ["REVIEW.md"]  # a root-only registry name: held at the root, not in the folder
    v.load_named(["GEMINI.md", "AGENTS.md"])  # registry names, held already wherever they lie: nothing is walked again
    assert sorted(v.files) == ["REVIEW.md"]
    fresh = v.fresh()
    fresh.load_named(["CONTEXT.md", "REVIEW.md"])  # names the registry does not know, or knows at the root only: found wherever they lie
    assert sorted(v.files) == ["CONTEXT.md", "REVIEW.md", "pkg/CONTEXT.md", "pkg/REVIEW.md"]  # held for every resolver, not only this copy
    assert [(f.code, f.path) for f in fresh.findings] == [("oversized", "pkg/big/CONTEXT.md")] and v.findings == []  # what loading found is the caller's
    assert v.unread("pkg/big/CONTEXT.md") == "oversized"
    before = dict(v.files)
    fresh.load_named(["CONTEXT.md"])  # asked twice: not walked twice
    assert v.files == before and len(fresh.findings) == 1
    virtual = ProjectView.from_texts(root, {"X.md": "x\n"})
    virtual.load_named(["X.md"])  # a virtual view holds what it was given
    assert sorted(virtual.files) == ["X.md"]


def test_gitmodules_parsing_is_linear(tmp_path):
    root = build(tmp_path, {".gitmodules": "\n" * 40_000})  # 40 000 blank lines
    started = time.perf_counter()
    assert view_mod.gitmodule_paths(root) == ()
    assert time.perf_counter() - started < 0.5
    for text in (" " * 1_048_576, "\t \n" * 300_000, "path =" + " " * 1_048_576, "\n" * 40_000, "path=" * 100_000):
        started = time.perf_counter()
        view_mod.parse_gitmodules(text)
        assert time.perf_counter() - started < 0.5, text[:12]


def test_gitmodules_lines_are_read_as_git_reads_them():
    text = '[submodule "a"]\n\tpath = libs/a\n\turl = x\n[submodule "b"]\n  path=tools/b/ \r\n\tpathx = no\n\t# path = nope\n\tpath =\n\tpath = /\n'
    assert view_mod.parse_gitmodules(text) == ("libs/a", "tools/b")
    assert view_mod.parse_gitmodules("path = " + "a" * 5000) == ()  # longer than any path a file system holds
