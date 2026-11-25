import time

from onemanband.markdown import block_sentences, segment


def types(blocks):
    return [b.type for b in blocks]


def test_segment_lists_paragraphs_code_tables():
    body = (
        "# Title\n\nIntro line one\ncontinues here.\n\n## Rules\n"
        "- Always use pnpm\n  and keep going\n- Second\n\n"
        "```py\nx = 1\n\nprint(x)\n```\n\n"
        "| a | b |\n|---|---|\n| 1 | 2 |\n\n> quoted\n> more\n"
    )
    bs = segment("F1", body, first_line=10)
    assert types(bs) == ["heading", "paragraph", "heading", "bullet", "bullet", "code", "table", "quote"]
    assert [b.id for b in bs] == [f"F1:B{i}" for i in range(1, 9)]
    assert bs[1].text == "Intro line one\ncontinues here."
    assert (bs[1].start, bs[1].end) == (12, 13)
    assert bs[3].text == "- Always use pnpm\n  and keep going"
    assert bs[3].heading_path == ("Title", "Rules")
    assert bs[0].heading_path == ("Title",)
    assert bs[5].text.startswith("```py") and bs[5].text.endswith("```")
    assert (bs[6].start, bs[6].end) == (26, 28)
    assert block_sentences(bs[5]) == ["```py", "x = 1", "print(x)", "```"]
    assert block_sentences(bs[6]) == ["| a | b |", "|---|---|", "| 1 | 2 |"]
    assert len(block_sentences(bs[3])) >= 1


def test_segment_html_comment_blocks():
    bs = segment("F2", "<!-- one -->\n\ntext\n\n<!--\nmulti\n-->\nafter\n\n<!-- open\nnever closed\n", first_line=1)
    assert types(bs) == ["html-comment", "paragraph", "html-comment", "paragraph", "paragraph"]
    assert bs[2].text == "<!--\nmulti\n-->"
    assert bs[4].text == "<!-- open\nnever closed"


def test_block_ids_stable_across_runs():
    body = "# A\n\n- x\n- y\n\npara\n\n```\nc\n```\n"
    a, b = segment("F3", body, first_line=1), segment("F3", body, first_line=1)
    assert a == b
    assert [x.id for x in a] == ["F3:B1", "F3:B2", "F3:B3", "F3:B4", "F3:B5"]


def test_crlf_line_numbers():
    bs = segment("F1", "# H\r\n\r\npara\r\nmore\r\n\r\n- item\r\n", first_line=5)
    assert [(b.start, b.end) for b in bs] == [(5, 5), (7, 8), (10, 10)]
    assert "\r" not in "".join(b.text for b in bs)


def test_nested_lists_are_one_block_per_item():
    bs = segment("F1", "- a\n  - b\n    - c\n- d\n1. one\n2) two\n", first_line=1)
    assert types(bs) == ["bullet"] * 6
    assert [b.text for b in bs][:3] == ["- a", "  - b", "    - c"]


def test_fence_inside_list_item():
    body = "- run:\n  ```sh\n  - not an item\n\n  # not heading\n  ```\n- next\n"
    bs = segment("F1", body, first_line=1)
    assert types(bs) == ["bullet", "bullet"]
    assert "# not heading" in bs[0].text and bs[0].end == 6
    assert bs[1].start == 7


def test_unterminated_fence_runs_to_end():
    bs = segment("F1", "```\ncode\n# nope\n- nope\n", first_line=1)
    assert types(bs) == ["code"]
    assert bs[0].end == 4


def test_fence_hides_rules_and_comments():
    body = "````md\n---\n<!-- c -->\n```\n---\n````\n\nafter\n"
    bs = segment("F1", body, first_line=1)
    assert types(bs) == ["code", "paragraph"]
    assert bs[0].end == 6


def test_segment_linear():
    t = time.perf_counter()
    segment("F1", "|" * 100_000 + "\n" + "-" * 100_000 + "\n", first_line=1)
    segment("F1", "- " + " " * 100_000 + "x\n" + "#" * 100_000, first_line=1)
    segment("F1", "\n".join(["- a"] * 20_000), first_line=1)
    assert time.perf_counter() - t < 0.5



def test_segment_adversarial_whitespace_linear():
    n = 100_000
    sp, tb = " " * n, "\t" * n
    cases = [
        "#" + sp + "x", "#" + tb + "x", "# " + sp + "#", "#" + sp,
        "a|b\n" + sp + "x", "a|b\n|" + sp + "x", "a|b\n-" + sp + "x", "a|b\n:" + sp + "-x", "a|b\n" + "|" * n, "a|b\n" + "|-" * (n // 2),
        "-" + sp + "x", "1." + sp, "-" + tb, "1)" + tb + "x", sp + "- x",
        "```" + sp, "`" * n, "~" * n + "\nx\n" + "~" * n, "- x\n  ```" + sp, ">" * n, "<!--" + sp, "<!--\n" * 20_000,
    ]
    for c in cases:
        t = time.perf_counter()
        segment("F1", c, first_line=1)
        assert time.perf_counter() - t < 0.5, c[:12]
