"""The renderer (spec 5.4, 6.2): a validated draft becomes the canonical `AGENTS.md` text and the tool-private files. Pure: it writes nothing."""

import re

from . import textutil
from .batch import model_text
from .emit import md_escape
from .model import Draft, Rule
from .scan import Inventory
from .schema import SECTIONS

_EN = ("Overview", "Commands", "Conventions", "Architecture and boundaries", "Testing", "Git and pull requests", "Security and safety", "Notes",
       "Scoped rules", "Tool notes")
# shortcut: four more languages by word list, the same as the cue lists of textutil; a mixed repository takes the language with the most stop words
_HEADINGS = {
    "en": _EN,
    "it": ("Panoramica", "Comandi", "Convenzioni", "Architettura e confini", "Test", "Git e pull request", "Sicurezza", "Note", "Regole per percorso",
           "Note sugli strumenti"),
    "es": ("Resumen", "Comandos", "Convenciones", "Arquitectura y límites", "Pruebas", "Git y pull requests", "Seguridad", "Notas",
           "Reglas con alcance",
           "Notas de herramientas"),
    "fr": ("Aperçu", "Commandes", "Conventions", "Architecture et limites", "Tests", "Git et pull requests", "Sécurité", "Notes",
           "Règles par périmètre",
           "Notes sur les outils"),
    "de": ("Überblick", "Befehle", "Konventionen", "Architektur und Grenzen", "Tests", "Git und Pull Requests", "Sicherheit", "Notizen",
           "Regeln nach Pfad", "Hinweise zu Werkzeugen"),
}
_STOPS = {k: frozenset(v.split()) for k, v in textutil._STOP.items()}
_WORD = re.compile(r"\w+")
_FRONT = {
    "claude-code": "",
    "copilot": '---\napplyTo: "**"\n---\n', "cursor": "---\nalwaysApply: true\n---\n", "antigravity": "---\ntrigger: always_on\n---\n",
}


def _language(inv: Inventory) -> str:
    """The dominant language of the project's own files, by stop words; English unless another language has strictly more."""
    count = dict.fromkeys(_STOPS, 0)
    for f in inv.files:
        if f.trust != "project":
            continue
        for b in f.blocks:
            for w in _WORD.findall(b.text.casefold()):
                for k, s in _STOPS.items():
                    count[k] += w in s
    best = max(count, key=lambda k: (count[k], k == "en"))
    return best if count[best] > count["en"] else "en"


def _eol(inv: Inventory) -> str:
    """The line ending of the target: CRLF when the project's `AGENTS.md` (else any root file) uses it."""
    root = [f for f in inv.files if "/" not in f.path and f.trust == "project"]
    f = next((f for f in inv.files if f.path == "AGENTS.md"), None) or next(iter(root), None)
    return "\r\n" if f and f.meta.eol == "\r\n" else "\n"


def _inline(s: str) -> str:
    """Item text with the markup escaped outside the backtick spans (the draft screen guarantees the backticks are balanced)."""
    return "`".join(p if i % 2 else md_escape(p) for i, p in enumerate(s.split("`")))


def _globs(globs) -> str:
    return ", ".join(f"`{g}`" for g in globs)


def _bullets(items) -> list[str]:
    return [f"- {_inline(i.text)}" for i in items]


def render_canonical(draft: Draft, rules: list[Rule], inv: Inventory) -> str:
    """Sections in the fixed order, then the scoped groups, then the tool notes. Verbatim blocks are copied from the source as the owner sees it
    (`model_text` without the `<<<` rewrite: no secret, no hidden character, nothing else changed), with the line endings of the target."""
    names = _HEADINGS[_language(inv)]
    text = {b.id: model_text(b.text, neutral=False) for f in inv.files for b in f.blocks}
    parts: list[str] = []
    for n, name in enumerate(SECTIONS):
        items, verb = draft.sections.get(name, []), [text[v.block] for v in draft.verbatim if v.section == name]
        if items or verb:
            parts += ["\n".join([f"## {names[n]}", *_bullets(items)]), *verb]
    groups = [f"### {_globs(grp.globs)}\n" + "\n".join(_bullets(grp.items)) for grp in draft.scoped if grp.items]
    if groups:
        parts.append(f"## {names[8]}\n" + "\n\n".join(groups))
    if draft.tool_notes:
        parts.append("\n".join([f"## {names[9]}", *_bullets(draft.tool_notes)]))
    return ("\n\n".join(parts) + "\n").replace("\n", _eol(inv)) if parts else ""


def render_private(draft: Draft, surface: str) -> str | None:
    """The file of the items private to one tool, with the frontmatter that makes the tool load it. None when the tool has no private item."""
    if surface not in _FRONT:
        raise ValueError(f"no private file for {surface!r}")
    items = draft.private.get(surface)
    return _FRONT[surface] + "".join(f"{b}\n" for b in _bullets(items)) if items else None
