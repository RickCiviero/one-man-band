import time

import pytest
from onemanband.frontmatter import FrontmatterError, parse


def test_frontmatter_subset():
    src = (
        "---\n"
        "# a comment\n"
        'applyTo: "**/*.py"  # trailing\n'
        "globs: ['src/**', \"*.md\", plain]\n"
        "alwaysApply: true\n"
        "trigger: always_on\n"
        "description: 'it''s fine'\n"
        "off: No\n"
        "paths:\n"
        "  - a/b\n"
        '  - "c d"\n'
        "- e\n"
        "empty:\n"
        "---\n"
        "# Body\n"
    )
    fields, body, start, broken = parse(src)
    assert fields == {
        "applyTo": "**/*.py",
        "globs": ["src/**", "*.md", "plain"],
        "alwaysApply": True,
        "trigger": "always_on",
        "description": "it's fine",
        "off": False,
        "paths": ["a/b", "c d", "e"],
        "empty": "",
    }
    assert body == "# Body\n"
    assert start == 15
    assert broken is False


def test_no_frontmatter_unless_line_one():
    assert parse("\n---\na: b\n---\nx") == ({}, "\n---\na: b\n---\nx", 1, False)
    assert parse("--- \na: b\n---\nx")[0] == {}
    assert parse("") == ({}, "", 1, False)


@pytest.mark.parametrize(
    "block",
    ["a: &x 1", "a: *x", "a: !!str 1", "a:\n  b: 1", "a: b: c", "a: {x: 1}", "a: |\n", "a: [&x 1]", "- orphan", "a: 1\na: 2", "a: [[1]]", "a: 'open"],
)
def test_frontmatter_rejects_anchor_tag_nesting(block):
    with pytest.raises(FrontmatterError) as e:
        parse(f"---\n{block}\n---\nbody")
    assert "SECRETVALUE" not in str(e.value)


def test_limits_and_no_echo():
    with pytest.raises(FrontmatterError):
        parse("---\n" + "".join(f"k{i}: v\n" for i in range(65)) + "---\n")
    parse("---\n" + "".join(f"k{i}: v\n" for i in range(64)) + "---\n")
    with pytest.raises(FrontmatterError):
        parse("---\nk:\n" + "  - x\n" * 257 + "---\n")
    with pytest.raises(FrontmatterError):
        parse("---\nk: [" + ",".join("x" * 1 for _ in range(257)) + "]\n---\n")
    with pytest.raises(FrontmatterError):
        parse("---\nk: " + "x" * 16384 + "\n---\n")
    with pytest.raises(FrontmatterError) as e:
        parse("---\nSECRETKEY: 1\nSECRETKEY: SECRETVALUE\n---\n")
    assert "SECRET" not in str(e.value)


def test_frontmatter_broken_is_recorded():
    src = "---\na: b\nno close\n"
    assert parse(src) == ({}, src, 1, True)


def test_crlf_line_numbers():
    fields, body, start, broken = parse("---\r\na: b\r\nl: [x]\r\n---\r\nBody\r\n")
    assert fields == {"a": "b", "l": ["x"]}
    assert body == "Body\r\n"
    assert start == 5
    assert not broken


def test_frontmatter_redos_linear():
    n = 100_000
    cases = [
        "---\n" + "a:" + " " * n + "\n---\n",
        "---\n" + "a: '" + "\\" * n + "\n---\n",
        "---\n" + "a: [" + "'," * (n // 2) + "\n---\n",
        "---\n" + "-" + " " * n + "x\n---\n",
        "---\n" + "a: " + "# " * (n // 2) + "\n---\n",
        "---\n" + "x" * n + "\n---\n",
        "---\n" + "a: b" + " #" * (n // 2) + "\n---\n",
    ]
    t = time.perf_counter()
    for c in cases:
        try:
            parse(c)
        except FrontmatterError:
            pass
    assert time.perf_counter() - t < 0.5



def test_unquoted_globs_are_plain_scalars():
    f = parse("---\napplyTo: *.py\nglobs: **/*.ts\nl: [*.py, **/*.ts]\nb:\n  - *.md\n  - src/**\n---\n")[0]
    assert f == {"applyTo": "*.py", "globs": "**/*.ts", "l": ["*.py", "**/*.ts"], "b": ["*.md", "src/**"]}
    for bad in ("a: *alias", "a: [*alias]", "a:\n  - *alias"):
        with pytest.raises(FrontmatterError):
            parse(f"---\n{bad}\n---\n")
