from pathlib import Path

import pytest
from onemanband import paths


@pytest.fixture
def env(tmp_path):
    return {
        "HOME": str(tmp_path / "h"),
        "USERPROFILE": str(tmp_path / "h"),
        "APPDATA": str(tmp_path / "roam"),
        "LOCALAPPDATA": str(tmp_path / "local"),
        "XDG_CONFIG_HOME": str(tmp_path / "xc"),
        "XDG_STATE_HOME": str(tmp_path / "xs"),
        "ProgramData": str(tmp_path / "pd"),
    }


def test_config_and_state_dirs_per_platform(env, tmp_path):
    h = tmp_path / "h"
    assert paths.config_dir(env, "win32") == tmp_path / "roam" / "onemanband"
    assert paths.config_dir(env, "darwin") == h / "Library" / "Application Support" / "onemanband"
    assert paths.config_dir(env, "linux") == tmp_path / "xc" / "onemanband"
    assert paths.state_dir(env, "win32") == tmp_path / "local" / "onemanband"
    assert paths.state_dir(env, "darwin") == (
        h / "Library" / "Application Support" / "onemanband" / "state"
    )
    assert paths.state_dir(env, "linux") == tmp_path / "xs" / "onemanband"


def test_defaults_without_xdg(tmp_path):
    env = {"HOME": str(tmp_path)}
    assert paths.config_dir(env, "linux") == tmp_path / ".config" / "onemanband"
    assert paths.state_dir(env, "linux") == tmp_path / ".local" / "state" / "onemanband"


def test_policy_file_per_platform(env, tmp_path):
    assert paths.policy_file(env, "win32") == tmp_path / "pd" / "onemanband" / "policy.toml"
    assert paths.policy_file(env, "darwin") == Path(
        "/Library/Application Support/onemanband/policy.toml"
    )
    assert paths.policy_file(env, "linux") == Path("/etc/onemanband/policy.toml")


def _touch(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x")
    return p


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_tool_user_files_per_platform(env, platform):
    h = Path(env["HOME"])
    want = {
        "claude-code": [_touch(h / ".claude" / "CLAUDE.md"), _touch(h / ".claude" / "rules" / "a" / "r.md")],
        "codex": [_touch(h / ".codex" / "AGENTS.md")],
        "copilot-vscode": [_touch(h / ".copilot" / "copilot-instructions.md")],
        "gemini-cli": [_touch(h / ".gemini" / "GEMINI.md")],
        "windsurf": [_touch(h / ".devin" / "global_rules.md")],
        "cline": [_touch(h / ".cline" / "rules" / "c.md")],
    }
    if platform == "win32":
        want["cline"].append(_touch(h / "Documents" / "Cline" / "Rules" / "d.md"))
        want["cline"].append(_touch(h / "OneDrive - Acme" / "Documents" / "Cline" / "Rules" / "o.md"))
    got = paths.tool_user_files(env, platform)
    assert {k: sorted(v) for k, v in got.items() if k in want} == {k: sorted(v) for k, v in want.items()}
    assert "copilot-cli" in got and "zed" not in got
    assert all(f.is_file() for fs in got.values() for f in fs)


def test_tool_user_files_missing_is_empty(env):
    assert paths.tool_user_files(env, "linux") == {}


def test_managed_claude_md():
    assert paths.managed_claude_md("win32") == Path(r"C:\Program Files\ClaudeCode\CLAUDE.md")
    assert paths.managed_claude_md("darwin") == Path("/Library/Application Support/ClaudeCode/CLAUDE.md")
    assert paths.managed_claude_md("linux") == Path("/etc/claude-code/CLAUDE.md")
