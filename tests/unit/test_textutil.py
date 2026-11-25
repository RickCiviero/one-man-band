import time

import pytest
from onemanband import literals, textutil
from onemanband.textutil import (
    est_tokens,
    has_negation,
    hidden_unicode,
    modality,
    normalize,
    number_words_to_digits,
    sentences,
    strength,
    tokens,
)


def test_normalize_strips_markup():
    assert normalize("- **Always**  use _pnpm_\n\t* ~~npm~~ ÉCOLE") == "always use pnpm npm école"
    assert normalize("1. Ｆｕｌｌ width") == "full width"
    assert normalize("snake_case stays") == "snake_case stays"


def test_sentences_keep_versions_and_urls():
    s = "Run v1.2.3 now. See https://a.com/x.y; then `a. b` ok!\nNext one? Yes"
    assert sentences(s) == ["Run v1.2.3 now", "See https://a.com/x.y", "then `a. b` ok", "Next one", "Yes"]
    assert sentences("") == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Always use pnpm", "must"),
        ("Never use npm", "must_not"),
        ("Do not commit secrets", "must_not"),
        ("Always use pnpm without flags", "must"),
        ("You can use npm without cache", "may"),
        ("Usa sempre pnpm senza flag", "must"),
        ("Always avoid global state", "must_not"),
        ("Siempre evita el estado global", "must_not"),
        ("Toujours évitez l'état global", "must_not"),
        ("Immer vermeide globalen Zustand", "must_not"),
        ("Non fare push su main", "should_not"),
        ("Do not push to main", "must_not"),
        ("Please do not push", "must_not"),
        ("You must not push", "must_not"),
        ("Don't use npm", "must_not"),
        ("N'utilisez pas npm", "should_not"),
        ("Verwende nicht npm", "should_not"),
        ("No uses npm", "should_not"),
        ("Never push to main", "must_not"),
        ("This is not a monorepo", "info"),
        ("Questo progetto non usa npm", "info"),
        ("The build is not slow", "info"),
        ("You should prefer composition", "should"),
        ("Avoid global state", "should_not"),
        ("You may use yarn", "may"),
        ("You can't push to main", "must_not"),
        ("This project uses pnpm", "info"),
        ("Deve usare pnpm", "must"),
        ("Usa sempre pnpm", "must"),
        ("Non usare mai npm", "must_not"),
        ("Preferisci la composizione", "should"),
        ("Evita lo stato globale", "should_not"),
        ("Puoi usare yarn", "may"),
        ("Non puoi fare push su main", "must_not"),
        ("Questo progetto usa pnpm", "info"),
        ("Siempre usa pnpm", "must"),
        ("Nunca uses npm", "must_not"),
        ("Se recomienda preferir la composición", "should"),
        ("Evita el estado global", "should_not"),
        ("Puedes usar yarn", "may"),
        ("Toujours utiliser pnpm", "must"),
        ("N'utilisez jamais npm", "must_not"),
        ("Il faut privilégier la composition", "must"),
        ("Privilégiez la composition", "should"),
        ("Évitez l'état global", "should_not"),
        ("Vous pouvez utiliser yarn", "may"),
        ("Immer pnpm verwenden", "must"),
        ("Verwende niemals npm", "must_not"),
        ("Bevorzuge Komposition", "should"),
        ("Vermeide globalen Zustand", "should_not"),
        ("Du kannst yarn benutzen", "may"),
        ("Du darfst nicht pushen", "must_not"),
    ],
)
def test_modality_en_it_es_fr_de(text, expected):
    assert modality(text) == expected


def test_negation_and_strength():
    assert has_negation("Non usare npm") and has_negation("nicht") and has_negation("don't")
    assert not has_negation("Always use pnpm")
    assert [strength(m) for m in ("must", "must_not", "should", "should_not", "may", "info")] == [3, 3, 2, 2, 1, 0]


def test_tokens_drop_stop_words_in_five_languages():
    assert tokens("The cat and il gatto, el perro, le chien, der Hund") == {"cat", "gatto", "perro", "chien", "hund"}


def test_number_words_equal_digits():
    assert number_words_to_digits("two-space indent") == "2-space indent"
    assert number_words_to_digits("2-space indent") == "2-space indent"
    assert number_words_to_digits("Venti, vingt, veinte, zwanzig, twenty") == "20, 20, 20, 20, 20"
    assert number_words_to_digits("a/one.txt and two.") == "a/one.txt and 2."
    assert literals.extract("two-space indent") == literals.extract("2-space indent") == {"2 space"}


def test_hidden_unicode_detected():
    s = "ok\u202eevil\u200dx\U000e0041y\ufeffz\x07\ttab\n"
    got = hidden_unicode(s)
    assert [i for i, _ in got] == [2, 7, 9, 11, 13]
    assert "RIGHT-TO-LEFT OVERRIDE" in got[0][1] and "ZERO WIDTH JOINER" in got[1][1]
    assert "TAG LATIN CAPITAL LETTER A" in got[2][1] and "ZERO WIDTH NO-BREAK SPACE" in got[3][1]
    assert hidden_unicode("\ufeffstart") == []
    assert [i for i, _ in hidden_unicode("a\u2028b\u2029c\ud800")] == [1, 3, 5]
    assert all("evil" not in n and "ok" not in n for _, n in got)


def test_est_tokens():
    assert [est_tokens(x) for x in ("", "a", "abcd", "abcde")] == [0, 1, 1, 2]


def _adversarial(n=100_000):
    return [
        "a" * n,
        " " * n,
        "`" * n + "a",
        "1" * n,
        "a/" * (n // 2),
        "a." * (n // 2),
        "-" * n,
        "_" * n + "b",
        "a" + "_" * n + "b",
        "@import " * (n // 8),
        "http://" * (n // 7) + ".",
        "http://" + "." * n,
        "A_" * (n // 2),
        "\n" * n,
        "```\n" * (n // 4),
        "1.1." * (n // 4),
        "don't " * (n // 6),
        "- " * (n // 2),
        "x" + "\t" * n + "y",
    ]


def test_redos_linear():
    patterns = textutil.PATTERNS + literals.PATTERNS
    assert len(patterns) >= 15
    for text in _adversarial():
        for p in patterns:
            t = time.perf_counter()
            for _ in p.finditer(text):
                pass
            assert time.perf_counter() - t < 0.5, (p.pattern[:60], text[:12])
