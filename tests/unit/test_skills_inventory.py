"""The installed-skill inventory (spec 5.6): what is a candidate, what is refused, and what the command prints. Read-only throughout."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from fs_support import link_dir, link_file
from onemanband import cli, paths, skills
from onemanband.registry import load_registry

FIX = Path(__file__).parent.parent / "fixtures" / "skills"


@pytest.fixture
def env(home):
    return {"HOME": str(home), "USERPROFILE": str(home)}


@pytest.fixture
def cwd(tmp_path, monkeypatch):
    d = tmp_path / "proj"
    d.mkdir()
    monkeypatch.chdir(d)
    return d


def plant(fixture: str, dest: Path) -> Path:
    """Copy tests/fixtures/skills/<fixture>/** to `dest`, minus the `.fx`. Returns `dest`/SKILL.md."""
    for f in (FIX / fixture).rglob("*"):
        if f.is_file():
            t = dest / f.relative_to(FIX / fixture)
            t = t.with_name(t.name[:-3]) if t.name.endswith(".fx") else t
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_bytes(f.read_bytes())
    return dest / "SKILL.md"


def user_skills(home) -> Path:
    return home / ".claude" / "skills"


def inv(cwd, env, **kw):
    return skills.inventory(cwd, env=env, platform=sys.platform, **kw)


def by_name(cands):
    return {c.name: c for c in cands}


def snapshot(root: Path):
    return sorted((str(p.relative_to(root)), p.read_bytes() if p.is_file() else None) for p in root.rglob("*"))


def test_candidate_needs_name_and_write_signal(home, cwd, env):
    for n in ("writer", "reader", "nofile", "tools", "bashonly"):
        plant(n, user_skills(home) / n)
    cands, findings = inv(cwd, env)
    got = by_name(cands)
    assert set(got) == {"writer", "tools"} and findings == []
    assert got["writer"].matched == ("AGENTS.md",) and got["writer"].signal == "verb:create"
    assert got["tools"].matched == ("GEMINI.md",) and got["tools"].signal == "tool:Edit"  # Bash alone is no signal
    assert [c.n for c in cands] == [1, 2] and got["writer"].root == "user"


def test_non_instruction_md_is_not_a_candidate(home, cwd, env):
    plant("nofile", user_skills(home) / "nofile")  # writes CHANGELOG.md and README.md
    (user_skills(home) / "x").mkdir()
    (user_skills(home) / "x" / "SKILL.md").write_text("Write MYCLAUDE.md and CLAUDE.mdx and notAGENTS.md.\n", encoding="utf-8")
    assert inv(cwd, env) == ([], [])


def test_skill_names_validated(home, cwd, env):
    plant("badname", user_skills(home) / "badname")
    bare = user_skills(home) / "Dir_Name"  # no frontmatter name: the directory name is checked
    bare.mkdir()
    (bare / "SKILL.md").write_text("Write the AGENTS.md file.\n", encoding="utf-8")
    ok = user_skills(home) / "good.dir-1"
    ok.mkdir()
    (ok / "SKILL.md").write_text("Write the AGENTS.md file.\n", encoding="utf-8")
    cands, findings = inv(cwd, env)
    assert sorted(c.name or "" for c in cands) == ["", "", "good.dir-1"]
    assert sorted(f.code for f in findings) == ["skill-name-invalid", "skill-name-invalid"]
    assert all("Bad Name" not in f.detail for f in findings)
    for good in ("a", "a:b.c_d-e", "0x" + "a" * 62):
        assert skills.valid_name(good)
    for bad in ("", "A", "-a", ":a", "a" * 65, "a b", "a\n"):
        assert not skills.valid_name(bad)


def test_linked_skill_dir_not_followed(home, cwd, env, tmp_path):
    (user_skills(home)).mkdir(parents=True)
    plant("writer", tmp_path / "elsewhere" / "skill-link")
    link_dir(user_skills(home) / "skill-link", tmp_path / "elsewhere" / "skill-link")
    cands, findings = inv(cwd, env)
    assert cands == [] and [f.code for f in findings] == ["skill-link"]


def test_symlinked_skill_md_not_followed(home, cwd, env, tmp_path):
    d = user_skills(home) / "linked"
    d.mkdir(parents=True)
    real = tmp_path / "real.md"
    real.write_text("Write the AGENTS.md file.\n", encoding="utf-8")
    link_file(d / "SKILL.md", real)
    cands, findings = inv(cwd, env)
    assert cands == [] and [f.code for f in findings] == ["skill-link"]


def test_walk_bounded_and_capped(home, cwd, env):
    for i in range(5):
        plant("writer", user_skills(home) / f"s{i}")
    cands, findings = inv(cwd, env, max_files=3)
    assert len(cands) == 3 and [f.code for f in findings] == ["skill-too-many"]
    shutil.rmtree(user_skills(home))
    for i in range(40):  # many folders, no skill: the walk itself is bounded
        (user_skills(home) / "empty" / f"d{i}").mkdir(parents=True)
    assert [f.code for f in inv(cwd, env, max_files=2)[1]] == ["skill-too-many"]
    shutil.rmtree(user_skills(home))
    big = plant("writer", user_skills(home) / "big")
    big.write_bytes(b"x" * 2000)
    cands, findings = inv(cwd, env, max_bytes=1000)
    assert cands == [] and [f.code for f in findings] == ["skill-oversized"]


def test_too_many_in_one_root_does_not_stop_later_roots(home, cwd, env):
    for i in range(40):  # a big plugin cache hits the folder cap
        (home / ".claude" / "plugins" / "cache" / f"d{i}").mkdir(parents=True)
    plant("writer", home / ".codex" / "skills" / "cx")
    cands, findings = inv(cwd, env, max_files=2)
    assert [c.name for c in cands] == ["writer"] and cands[0].root == "user"
    assert [f.code for f in findings] == ["skill-too-many"] and "folders" in findings[0].detail


def test_plugin_cache_depth_limit(home, cwd, env):
    cache = home / ".claude" / "plugins" / "cache"
    plant("writer", cache / "market" / "plug" / "1.0" / "skills" / "deep5")  # five levels below the cache
    plant("writer", cache / "market" / "plug" / "1.0" / "sub" / "skills" / "deep6")  # six: out of range
    cands, _ = inv(cwd, env)
    assert [c.root for c in cands] == ["plugin"] and cands[0].path.endswith("deep5" + os.sep + "SKILL.md")
    stray = cache / "stray" / "SKILL.md"
    stray.parent.mkdir(parents=True)
    stray.write_text("Write AGENTS.md.\n", encoding="utf-8")
    assert len(inv(cwd, env)[0]) == 1  # a SKILL.md that is not in a skills folder is not a skill


def test_user_level_write_flagged(home, cwd, env):
    plant("userwrite", user_skills(home) / "userwrite")
    plant("writer", cwd / ".claude" / "skills" / "writer")
    got = by_name(inv(cwd, env)[0])
    assert got["userwrite"].user_level_write is True and got["userwrite"].root == "user"
    assert got["writer"].user_level_write is False and got["writer"].root == "project"


def test_user_path_in_another_paragraph_is_not_user_level(home, cwd, env):
    d = user_skills(home) / "split"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("Never touch ~/notes.txt here.\n\nWrite the AGENTS.md file.\n", encoding="utf-8")
    (d.parent / "same").mkdir()
    (d.parent / "same" / "SKILL.md").write_text("Write ~/.claude/CLAUDE.md and AGENTS.md.\n", encoding="utf-8")
    got = by_name(inv(cwd, env)[0])
    assert got["split"].user_level_write is False and got["same"].user_level_write is True


def test_list_output_has_no_skill_text(home, cwd, env, capsys, monkeypatch):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    plant("paras", user_skills(home) / "paras")
    plant("writer", user_skills(home) / "writer")
    assert cli.main(["skills", "--list"]) == 0
    out = capsys.readouterr().out
    assert "paras" in out and "GEMINI.md" in out and "SENTINEL" not in out and "keeps the project" not in out
    assert cli.main(["skills", "--list", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert [c["n"] for c in doc["candidates"]] == [1, 2] and doc["findings"] == []
    assert "SENTINEL" not in json.dumps(doc)


def test_list_writes_nothing(home, cwd, env, capsys, monkeypatch):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    plant("paras", user_skills(home) / "paras")
    plant("writer", cwd / ".claude" / "skills" / "writer")
    before = (snapshot(home), snapshot(cwd))
    assert cli.main(["skills", "--list"]) == 0 and cli.main(["skills", "--preview", "1"]) == 0
    capsys.readouterr()
    assert (snapshot(home), snapshot(cwd)) == before


def test_preview_fences_one_paragraph_only(home, cwd, env, capsys, monkeypatch):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    plant("paras", user_skills(home) / "paras")
    assert cli.main(["skills", "--preview", "1"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0].startswith("<<<OMB-DATA ") and lines[-1] == "<<<END OMB-DATA " + lines[0].split()[1]
    assert "UNTRUSTED" in out and "| Update the GEMINI.md file." in out and "| MATCHED-PARAGRAPH-SENTINEL" in out
    assert "FIRST-PARAGRAPH" not in out and "THIRD-PARAGRAPH" not in out
    assert cli.main(["skills", "--preview", "9"]) == 2 and cli.main(["skills", "--preview", "x"]) == 2
    assert cli.main(["skills", "--preview", "²"]) == 2
    capsys.readouterr()
    assert cli.main(["skills"]) == 2


def test_registry_skills_key_validated(tmp_path):
    base = json.loads(Path(paths.__file__).with_name("registry.json").read_text(encoding="utf-8"))
    assert all(not e["verified"] for s in base["surfaces"].values() for e in s.get("skills", []))
    assert any(s.get("skills") for s in base["surfaces"].values())
    one = {"scope": "user", "path": "~/x", "verified": False}
    for bad in (
        [{k: v for k, v in one.items() if k != "verified"}],
        [{**one, "scope": "world"}],
        [{**one, "path": "/abs"}],
        [{**one, "path": "~/../x"}],
        [{**one, "extra": 1}],
        [one, one],
        "nope",
    ):
        d = json.loads(json.dumps(base))
        d["surfaces"]["claude-code"]["skills"] = bad
        p = tmp_path / "r.json"
        p.write_text(json.dumps(d), encoding="utf-8")
        with pytest.raises(ValueError):
            load_registry(p)


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_skill_roots_per_platform(home, cwd, env, platform):
    assert paths.skill_roots(env, platform, cwd) == []  # existing directories only
    (home / ".claude" / "skills").mkdir()
    (home / ".claude" / "plugins" / "cache").mkdir(parents=True)
    (home / ".codex" / "skills").mkdir()
    (cwd / ".claude" / "skills").mkdir(parents=True)
    got = paths.skill_roots(env, platform, cwd)
    assert ("user", home / ".claude" / "skills") in got and ("plugin", home / ".claude" / "plugins" / "cache") in got
    assert ("project", cwd / ".claude" / "skills") in got and ("user", home / ".codex" / "skills") in got
    assert len(got) == len(set(got)) == 4
    shutil.rmtree(cwd / ".claude")
    assert all(s != "project" for s, _ in paths.skill_roots(env, platform, cwd))


def test_skill_roots_honour_config_env(home, cwd, env, tmp_path):
    moved = {"CLAUDE_CONFIG_DIR": tmp_path / "cc", "CODEX_HOME": tmp_path / "cx", "COPILOT_HOME": tmp_path / "cp"}
    (home / ".claude" / "skills").mkdir(parents=True)  # the default places are ignored once moved
    for d in moved.values():
        (d / "skills").mkdir(parents=True)
    (moved["CLAUDE_CONFIG_DIR"] / "plugins" / "cache").mkdir(parents=True)
    got = paths.skill_roots({**env, **{k: str(v) for k, v in moved.items()}}, sys.platform, cwd)
    assert set(got) == {("user", d / "skills") for d in moved.values()} | {("plugin", moved["CLAUDE_CONFIG_DIR"] / "plugins" / "cache")}
