"""Zed resolver (spec 6.1): the first match only of a fixed list, at the top level of the worktree.

From Zed's source (zed-industries/zed, read 2026-11-26): `RULES_FILE_NAMES` holds these nine names in this order, and the loader takes the first
name whose entry is a file. A directory is skipped (the source says a `.clinerules` directory is not supported) and nothing checks that the file
is not empty, so an empty `.rules` still hides the rest. Every later candidate is `shadowed`, reason `first-match:<winner>`.

Two things here are new for a consumer of the activations. It reads `state`, not the reason: `empty` marks a not-loaded file for Codex but an
`always` one for Zed. And `dup_of` sits on a `shadowed` activation, where elsewhere it is set on a loaded copy (Copilot CLI): it says the shadowed
file has the winner's text, so the mirror read first costs nothing.
"""

from ..view import ProjectView, is_candidate
from . import Activation, Collector, ResolveContext, is_dir, read_noting

NAME = "zed"
NAMES = (
    ".rules", ".cursorrules", ".windsurfrules", ".clinerules", ".github/copilot-instructions.md", "AGENT.md", "AGENTS.md", "CLAUDE.md", "GEMINI.md",
)


def _text(text: str) -> str:
    """What the model gets: line endings normalised, the ends trimmed (Zed trims the text). [builder call: the probe decides]"""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _look(view: ProjectView, name: str) -> tuple[bool, str | None, str | None]:
    """(is there a file, its text, why it cannot be read). A file we cannot read still counts: Zed would pick it."""
    if name in view.files:  # the exact name, read from the view: a disk that ignores case would also answer for `agents.md`
        return True, view.read(name), None
    if is_dir(view, name):
        return False, None, None
    if is_candidate(name):  # a Markdown name that is not in the view is absent, or was skipped: `from_disk` has reported it and `unread` says why
        why = view.unread(name)
        return why is not None, None, why
    text = read_noting(view, name)  # any other name is looked up by name, and a finding says why when it cannot be read
    why = None if text is not None else view.unread(name)
    return text is not None or why is not None, text, why


def resolve(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    """The working directory does not matter: the rules file is looked up at the top level of the worktree, which is the project root here."""
    out = Collector(NAME)
    winner: tuple[str, str | None] | None = None
    for name in NAMES:
        found, text, why = _look(view, name)
        if not found:
            continue
        if winner is None:
            winner = (name, text)
            out.add(name, "always", reason=why if text is None else "empty" if not text.strip() else None)
        else:
            same = text is not None and winner[1] is not None and _text(text) == _text(winner[1])  # an identical copy (the mirror): Zed loses nothing
            out.add(name, "shadowed", dup_of=winner[0] if same else None, reason=f"first-match:{winner[0]}")
    return out.items
