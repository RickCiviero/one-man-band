"""Per-OS locations for One Man Band's own files and for the harnesses it reads. Pure: takes env + platform."""

import os
from collections.abc import Iterable, Mapping
from pathlib import Path

from .registry import shipped


def _home(env: Mapping[str, str]) -> Path:
    return Path(env.get("HOME") or env.get("USERPROFILE") or Path.home())


home_dir = _home  # public name: resolvers read user settings next to the user files


def _user_config_base(env: Mapping[str, str], platform: str) -> Path:
    home = _home(env)
    if platform.startswith("win"):
        return Path(env.get("APPDATA") or home / "AppData" / "Roaming")
    if platform == "darwin":
        return home / "Library" / "Application Support"
    return Path(env.get("XDG_CONFIG_HOME") or home / ".config")


def config_dir(env: Mapping[str, str], platform: str) -> Path:
    return _user_config_base(env, platform) / "onemanband"


def state_dir(env: Mapping[str, str], platform: str) -> Path:
    home = _home(env)
    if platform.startswith("win"):
        return Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local") / "onemanband"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "onemanband" / "state"
    return Path(env.get("XDG_STATE_HOME") or home / ".local" / "state") / "onemanband"


def policy_file(env: Mapping[str, str], platform: str) -> Path:
    if platform.startswith("win"):
        return Path(env.get("ProgramData") or r"C:\ProgramData") / "onemanband" / "policy.toml"
    if platform == "darwin":
        return Path("/Library/Application Support/onemanband/policy.toml")
    return Path("/etc/onemanband/policy.toml")


def managed_claude_md(platform: str) -> Path:
    if platform.startswith("win"):
        return Path(r"C:\Program Files\ClaudeCode\CLAUDE.md")
    if platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode/CLAUDE.md")
    return Path("/etc/claude-code/CLAUDE.md")


def _md(d: Path) -> Iterable[Path]:
    return sorted(d.rglob("*.md")) if d.is_dir() else []


def tool_user_files(env: Mapping[str, str], platform: str) -> dict[str, list[Path]]:
    """User-level instruction files per surface id (spec 6.1). Existing files only; surfaces with none are omitted."""
    home = _home(env)
    claude = Path(env.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    codex = Path(env.get("CODEX_HOME") or home / ".codex")
    copilot = Path(env.get("COPILOT_HOME") or home / ".copilot")
    gem, devin = home / ".gemini", home / ".devin"
    cline_dirs = [home / "Documents" / "Cline" / "Rules", home / ".cline" / "rules", home / "Cline" / "Rules"]
    if platform.startswith("win"):  # OneDrive redirects Documents: "OneDrive", "OneDrive - Org"
        cline_dirs += sorted(home.glob("OneDrive*/Documents/Cline/Rules"))
    copilot_files = [copilot / "copilot-instructions.md", *_md(copilot / "instructions")]
    found = {
        "claude-code": [claude / "CLAUDE.md", *_md(claude / "rules")],
        "codex": [codex / "AGENTS.override.md", codex / "AGENTS.md"],
        "copilot-vscode": copilot_files,
        "copilot-cli": copilot_files,
        "gemini-cli": [gem / "GEMINI.md"],
        "antigravity": [gem / "AGENTS.md", gem / "GEMINI.md", gem / "config" / "AGENTS.md",
                        gem / "config" / "GEMINI.md", *_md(gem / "config" / "rules")],
        "windsurf": [devin / "global_rules.md", *_md(devin / "rules")],
        "cline": [*(f for d in cline_dirs for f in _md(d)), home / ".agents" / "AGENTS.md"],
    }
    out = {k: list(dict.fromkeys(f for f in v if f.is_file())) for k, v in found.items()}
    return {k: v for k, v in out.items() if v}


def skill_roots(env: Mapping[str, str], platform: str, cwd: Path) -> list[tuple[str, Path]]:
    """The folders that hold installed skills, from the registry's `skills` entries, as (`user` | `project` | `plugin`, dir). Existing ones only."""
    home, out, seen = _home(env), [], set()
    moved = {".claude": env.get("CLAUDE_CONFIG_DIR"), ".codex": env.get("CODEX_HOME"), ".copilot": env.get("COPILOT_HOME")}  # as tool_user_files
    fold = os.path.normcase if platform.startswith("win") or platform == "darwin" else str
    for sid in shipped().ids():
        for e in shipped().surface(sid).get("skills", []):
            p = home / e["path"][2:] if e["path"].startswith("~/") else Path(cwd) / e["path"]
            top, _, rest = e["path"][2:].partition("/")
            if e["path"].startswith("~/") and moved.get(top):
                p = Path(moved[top]) / rest
            if p.is_dir() and (key := fold(os.path.abspath(p))) not in seen:
                seen.add(key)
                out.append((e["scope"], p))
    return out
