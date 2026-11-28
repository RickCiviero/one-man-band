"""Text helpers shared by the scanners: normalisation, modality cues, hidden-Unicode detection.

Every regex is linear: no nested quantifiers, and lookbehinds keep mid-run starts from rescanning (tested in test_textutil.py).
"""

import re
import unicodedata

# shortcut: cue lists are plain word lists, not a parser; a prohibition without a cue word reads as info. Upgrade with real data.
_STOP = {
    "en": "a an the and or of to in on at is are was be for with as by it this that",
    "it": "il lo la i gli le un una e o di da in su per con che è sono del della dei delle al",
    "es": "el la los las un una y o de del en con por para que es son al se lo",
    "fr": "le la les un une et ou de du des en à au aux avec pour que est sont ce se",
    "de": "der die das ein eine und oder von zu in im mit für dass ist sind den dem des es",
}
STOP_WORDS = frozenset(w for v in _STOP.values() for w in v.split())

_NEG_WORDS = (
    "not|no|never|don't|doesn't|can't|cannot|won't|shouldn't|mustn't|"
    "non|mai|nessun|nessuna|né|nunca|jamás|ni|ne|pas|jamais|nicht|kein|keine|keinen|nie|niemals"
)
_MUST_WORDS = (
    "must|always|required|shall|never|don't|need to|have to|do not|must not|"
    "deve|devi|dovete|sempre|obbligatorio|mai|bisogna|non usare|non usate|non utilizzare|"
    "debe|debes|siempre|nunca|jamás|hay que|tienes que|"
    "doit|dois|devez|toujours|jamais|obligatoire|il faut|ne pas utiliser|"
    "muss|musst|müssen|immer|nie|niemals|erforderlich|pflicht|nicht verwenden|nicht benutzen"
)
_SHOULD_WORDS = (
    "should|prefer|preferably|recommended|ideally|try to|"
    "dovrebbe|dovresti|preferisci|preferire|consigliato|meglio|"
    "debería|deberías|prefiere|preferir|mejor|se recomienda|recomendado|"
    "devrait|devrais|préférez|préférer|privilégiez|privilégier|recommandé|de préférence|"
    "sollte|solltest|sollen|bevorzuge|bevorzugen|besser|empfohlen"
)
_AVOID_WORDS = "avoid|evita|evitare|evitar|évitez|éviter|vermeide|vermeiden"
_MAY_WORDS = (
    "may|can|cannot|can't|optional|puoi|può|possono|potete|opzionale|puede|puedes|pueden|opcional|"
    "peut|peux|pouvez|peuvent|optionnel|kann|kannst|können|darf|darfst"
)


def _cue(spec: str) -> re.Pattern[str]:
    alts = sorted(set(spec.split("|")), key=len, reverse=True)
    return re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, alts)) + r")(?!\w)")


_NEG, _MUST, _SHOULD, _AVOID, _MAY = (_cue(x) for x in (_NEG_WORDS, _MUST_WORDS, _SHOULD_WORDS, _AVOID_WORDS, _MAY_WORDS))

_MD = re.compile(r"(?m)^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+|[*~]+|(?<!\w)_+|(?<!_)_+(?!\w)")
_WS = re.compile(r"\s+")
_WORD = re.compile(r"\w+")
_SENT = re.compile(r"`[^`\n]*`|https?://[^\s`]*[^\s`.,;:!?)]|(?P<sep>[!?;\n]|\.(?=\s|$))|.", re.S)

_NUM_LISTS = {
    "en": "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty",
    "it": "zero uno due tre quattro cinque _ sette otto nove dieci undici dodici tredici quattordici quindici sedici diciassette diciotto diciannove venti",
    "es": "cero uno dos tres cuatro cinco seis siete ocho nueve diez _ doce trece catorce quince dieciséis diecisiete dieciocho diecinueve veinte",
    "fr": "zéro _ deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize dix-sept dix-huit dix-neuf vingt",
    "de": "null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn siebzehn achtzehn neunzehn zwanzig",
}  # "_" skips ambiguous words (un/une, sei, once)
_NUMS = {w: str(i) for lst in _NUM_LISTS.values() for i, w in enumerate(lst.split()) if w != "_"}
_NUMW = re.compile(
    r"(?<![\w/\\.@~])(?:" + "|".join(sorted(map(re.escape, _NUMS), key=len, reverse=True)) + r")(?![\w/\\@]|\.\w)",
    re.I,
)

PATTERNS = (_NEG, _MUST, _SHOULD, _AVOID, _MAY, _MD, _WS, _WORD, _SENT, _NUMW)


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).casefold().replace("’", "'")
    return _WS.sub(" ", _MD.sub("", s)).strip()


def tokens(s: str) -> frozenset[str]:
    return frozenset(w for w in _WORD.findall(normalize(s)) if w not in STOP_WORDS)


def sentences(s: str) -> list[str]:
    out, buf = [], []
    for m in _SENT.finditer(s):
        t = m.group()
        if m.group("sep"):
            out.append("".join(buf))
            buf = []
        else:
            buf.append(t)
    out.append("".join(buf))
    return [x.strip() for x in out if x.strip()]


def has_negation(s: str) -> bool:
    return bool(_NEG.search(normalize(s)))


def modality(s: str) -> str:
    t = normalize(s)
    neg = _NEG.search(t)
    must = _MUST.search(t)
    avoid = _AVOID.search(t)
    if must:
        return "must_not" if neg or (avoid and avoid.start() > must.start()) else "must"
    if avoid:
        return "should_not"
    if _SHOULD.search(t):
        return "should_not" if neg else "should"
    if _MAY.search(t):
        return "must_not" if neg else "may"
    # a sentence-initial imperative negation ("Do not push") is a prohibition; a mid-sentence "is not" is not
    return "should_not" if neg and t[: neg.start()].count(" ") <= 1 else "info"


def strength(modality: str) -> int:
    return {"must": 3, "must_not": 3, "should": 2, "should_not": 2, "may": 1}.get(modality, 0)


def number_words_to_digits(s: str) -> str:
    return _NUMW.sub(lambda m: _NUMS[m.group().casefold()], s)


def is_hidden(ch: str) -> bool:
    """The characters of spec S6: a control character except tab, line feed and carriage return, a format character (bidirectional overrides,
    zero-width characters, the byte order mark), a line or paragraph separator, a lone surrogate, and the tag characters U+E0000 to U+E007F."""
    cat = unicodedata.category(ch)
    return (cat == "Cc" and ch not in "\t\n\r") or cat in ("Cf", "Zl", "Zp", "Cs") or 0xE0000 <= ord(ch) <= 0xE007F


def hidden_unicode(s: str) -> list[tuple[int, str]]:
    """Offsets and names only, never surrounding text. A byte order mark at the very start is not reported."""
    return [(i, unicodedata.name(ch, "") or f"U+{ord(ch):04X}") for i, ch in enumerate(s) if is_hidden(ch) and not (ord(ch) == 0xFEFF and i == 0)]


_ASCII_HIDDEN = dict.fromkeys([*range(0, 9), 11, 12, *range(14, 32), 127])


def strip_hidden(s: str) -> str:
    """`s` without any character `is_hidden` names (a byte order mark at the start included)."""
    if s.isascii():  # the common case, at C speed
        return s.translate(_ASCII_HIDDEN)
    return "".join(c for c in s if not is_hidden(c))


def est_tokens(s: str) -> int:
    return -(-len(s) // 4)
