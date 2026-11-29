"""Plugin, skill and extension manifests: valid JSON, one version, real skill paths, no hooks, MCP servers or permissions."""

import json
import re
from pathlib import Path

import pytest
from onemanband import __version__

ROOT = Path(__file__).resolve().parents[2]
JSON_FILES = [".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", ".codex-plugin/plugin.json", "gemini-extension.json",
              ".github/install-check/package.json"]
TEXT_FILES = ["commands/one-man-band.md", ".github/prompts/one-man-band.prompt.md"]
FORBIDDEN_KEYS = {"hooks", "mcpservers", "mcp_servers", "mcp", "allowedtools", "allowed-tools", "allowed_tools", "permissions", "tools", "agents"}


def _load(rel):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def _walk(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _versions(node):
    if isinstance(node, dict):
        if "version" in node:
            yield node["version"]
        for v in node.values():
            yield from _versions(v)
    elif isinstance(node, list):
        for v in node:
            yield from _versions(v)


@pytest.mark.parametrize("rel", JSON_FILES)
def test_manifest_json_parses(rel):
    assert isinstance(_load(rel), dict)


@pytest.mark.parametrize("rel", JSON_FILES[:4])
def test_manifest_versions_equal_package_version(rel):
    versions = list(_versions(_load(rel)))
    assert versions and set(versions) == {__version__}


def test_skill_paths_exist():
    assert (ROOT / "skills" / "one-man-band" / "SKILL.md").is_file()
    codex = _load(".codex-plugin/plugin.json")
    assert (ROOT / codex["skills"]).is_dir()
    assert (ROOT / codex["skills"] / "one-man-band" / "SKILL.md").is_file()
    market = _load(".claude-plugin/marketplace.json")
    for plugin in market["plugins"]:
        assert (ROOT / plugin["source"] / "skills" / "one-man-band" / "SKILL.md").is_file()
    assert (ROOT / ".claude-plugin" / "plugin.json").is_file()


@pytest.mark.parametrize("rel", JSON_FILES[:4])
def test_no_hooks_mcp_servers_tools_or_permissions(rel):
    assert not {k.lower() for k in _walk(_load(rel))} & FORBIDDEN_KEYS


def test_marketplace_installs_one_man_band_at_one_man_band():
    market = _load(".claude-plugin/marketplace.json")
    assert market["name"] == "one-man-band"
    assert [p["name"] for p in market["plugins"]] == ["one-man-band"]


@pytest.mark.parametrize("rel", TEXT_FILES)
def test_command_and_prompt_files_never_contain_apply(rel):
    text = (ROOT / rel).read_text(encoding="utf-8")
    assert not re.search(r"apply", text, re.IGNORECASE)
    assert "allowed-tools" not in text.lower()
