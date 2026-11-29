"""README and wiki: install commands, links, the generated Supported-tools table, section order and the brand assets."""

import re
from pathlib import Path

from onemanband import registry

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
WIKI = ROOT / "docs" / "wiki"

# The Task 21 channels, exactly as the README must print them. The marketplace and install-check files do not carry a list of their own.
EXPECTED_INSTALL = [
    "/plugin marketplace add RickCiviero/one-man-band",
    "/plugin install one-man-band@one-man-band",
    "npx skills add RickCiviero/one-man-band",
    "npx skills add RickCiviero/one-man-band -a codex",
    "npx skills add RickCiviero/one-man-band -a github-copilot",
    "npx skills add RickCiviero/one-man-band -a cursor",
    "npx skills add RickCiviero/one-man-band -a gemini-cli",
    "npx skills add RickCiviero/one-man-band -a antigravity",
    "gh skill install RickCiviero/one-man-band one-man-band",
    "codex plugin marketplace add RickCiviero/one-man-band",
    "gemini extensions install https://github.com/RickCiviero/one-man-band",
    "pipx install <wheel URL>",
]
SECTIONS = ["Meet the One Man Band", "What it does", "Install", "Quick start", "Supported tools", "Guarantees", "Security", "Verify a release",
            "Contributing", "Licence"]
GLUE = {"claude-code": "CLAUDE.md import, or none", "codex": "none", "copilot-vscode": "mirror, if needed", "copilot-cli": "mirror, if needed",
        "copilot-github": "mirror, if needed", "copilot-instructions-only": "mirror", "cursor": "always-on rule",
        "gemini-cli": "GEMINI.md import, or settings", "antigravity": "always-on rule"}
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8").replace("\r\n", "\n")


def _section(text: str, name: str) -> str:
    m = re.search(rf"^## {re.escape(name)}\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert m, f"README has no section {name!r}"
    return m.group(1)


def supported_table() -> str:
    reg = registry.shipped()
    rows = ["| Surface | Tier | What it reads | Glue | Verified |", "|---|---|---|---|---|"]
    for sid in reg.ids():
        s = reg.surface(sid)
        if s["tier"] > 2:
            continue
        reads = ", ".join(f"`{e['pattern']}`" for e in s["project"][:3])
        rows.append(f"| {sid} | {s['tier']} | {reads} | {GLUE.get(sid, 'guidance only')} | {'yes' if s['verified'] else 'not yet verified'} |")
    return "\n".join(rows)


def test_install_commands_equal_the_expected_list():
    block = _section(_text(README), "Install")
    cmds = [ln.strip() for b in re.findall(r"```sh\n(.*?)```", block, re.S) for ln in b.splitlines() if ln.strip()]
    assert cmds == EXPECTED_INSTALL


def test_readme_sections_are_in_order():
    heads = re.findall(r"^## (.+)$", _text(README), re.M)
    assert heads == SECTIONS


def test_readme_opens_with_logo_and_tagline_and_persona_ends_with_it():
    text = _text(README)
    assert "assets/logo.svg" in text.split("## ")[0] and "Every instrument. One player. No wrong notes." in text.split("## ")[0]
    assert _section(text, "Meet the One Man Band").strip().endswith("Every instrument. One player. No wrong notes.*")


def test_every_link_resolves_and_home_links_every_wiki_page():
    for page in [README, *WIKI.glob("*.md")]:
        for target in LINK.findall(_text(page)):
            if re.match(r"[a-z]+:|#", target):
                continue
            assert (page.parent / target.split("#")[0]).exists(), f"{page.name}: {target}"
    home = _text(WIKI / "Home.md")
    for page in WIKI.glob("*.md"):
        assert page.name == "Home.md" or f"({page.name})" in home, page.name


def test_supported_tools_table_equals_the_generated_one():
    assert supported_table() in _text(README)


def test_no_channel_is_claimed_verified_and_no_apply_in_commands():
    text = _text(README)
    assert "not yet verified" in text and not re.search(r"\bverified:? yes\b", text, re.I)
    assert not re.search(r"apply", text, re.I)


def test_quick_start_commands_exist_in_the_skill():
    skill = _text(ROOT / "skills" / "one-man-band" / "SKILL.md")
    for sub in re.findall(r"^/one-man-band( \w+)?$", _section(_text(README), "Quick start"), re.M):
        assert not sub or f"`/one-man-band{sub}`" in skill, sub


def test_brand_assets_and_changelog():
    palette = _text(ROOT / "assets" / "palette.md")
    for hex_ in ("#B3261E", "#C9A227", "#2E4A7D", "#22252B", "#F4F1EA"):
        assert hex_ in palette
    svg = _text(ROOT / "assets" / "logo.svg")
    assert svg.startswith("<svg") and "<script" not in svg and "http" not in svg.replace("http://www.w3.org/2000/svg", "")
    assert re.search(r"^## \[?1\.0\.0\]?.*unreleased", _text(ROOT / "CHANGELOG.md"), re.I | re.M)
    assert (ROOT / ".github" / "workflows" / "wiki-sync.yml").is_file()
