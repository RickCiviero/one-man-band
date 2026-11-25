import time

import pytest
from onemanband.scope import Scope, glob_match, scope_of

CS, CI = True, False

# (pattern, path, case_sensitive, expected): every expected value is written by hand.
GLOB_CASES = [
    ("**", "a", CS, True),
    ("**", "a/b/c.py", CS, True),
    ("*", "a", CS, True),
    ("*", "a/b", CS, False),
    ("*.py", "x.py", CS, True),
    ("*.py", "src/x.py", CS, False),
    ("**/*.py", "x.py", CS, True),
    ("**/*.py", "src/x.py", CS, True),
    ("**/*.py", "a/b/c/x.py", CS, True),
    ("**/*.py", "a/b/x.pyc", CS, False),
    ("src/**", "src/a.py", CS, True),
    ("src/**", "src/a/b/c.py", CS, True),
    ("src/**", "lib/a.py", CS, False),
    ("src/**", "src", CS, True),
    ("src/**", "srcx/a.py", CS, False),
    ("src/*.py", "src/a.py", CS, True),
    ("src/*.py", "src/a/b.py", CS, False),
    ("a?c", "abc", CS, True),
    ("a?c", "ac", CS, False),
    ("a?c", "a/c", CS, False),
    ("[abc].md", "b.md", CS, True),
    ("[abc].md", "d.md", CS, False),
    ("[a-c].md", "b.md", CS, True),
    ("[!a].md", "b.md", CS, True),
    ("[!a].md", "a.md", CS, False),
    ("*.{py,ts}", "x.ts", CS, True),
    ("*.{py,ts}", "x.js", CS, False),
    ("{src,lib}/**/*.go", "lib/a/b.go", CS, True),
    ("{src,lib}/**/*.go", "bin/a.go", CS, False),
    ("a/**/b", "a/b", CS, True),
    ("a/**/b", "a/x/y/b", CS, True),
    ("a/**/b", "a/x/y/c", CS, False),
    ("**/a/**", "x/a/y", CS, True),
    ("**/a/**", "x/b/y", CS, False),
    ("docs/*.md", "docs/readme.md", CS, True),
    ("docs/*.md", "docs/.md", CS, True),
    ("*", ".hidden", CS, True),
    ("a*b", "ab", CS, True),
    ("a*b", "axxb", CS, True),
    ("a*b", "axxbc", CS, False),
    ("a*b*c", "abbbc", CS, True),
    ("*a*a*a*b", "aaaa", CS, False),
    ("src/**", "SRC/a.py", CI, True),
    ("src/**", "SRC/a.py", CS, False),
    ("*.PY", "x.py", CI, True),
    ("*.PY", "x.py", CS, False),
    ("Src/*.TS", "src/a.ts", CI, True),
    ("[A-C].md", "b.md", CI, True),
    ("[A-C].md", "b.md", CS, False),
    ("{A,B}/x", "b/x", CI, True),
    ("./src/*.py", "src/a.py", CS, True),
    ("src//a", "src/a", CS, True),
    ("a/b", "a/b/", CS, True),
    ("a/b", "a/b/c", CS, False),
    ("a", "a/b", CS, False),
    ("[", "[", CS, True),
    ("a[", "a[", CS, True),
    ("[]a]", "]", CS, True),
    ("[]a]", "b", CS, False),
    ("{a}", "a", CS, True),
    ("{a,b", "{a,b", CS, True),
]


def test_glob_match_table():
    assert len(GLOB_CASES) >= 60
    for pattern, path, cs, expected in GLOB_CASES:
        assert glob_match(pattern, path, case_sensitive=cs) is expected, (pattern, path, cs)


def test_backslash_rejected():
    with pytest.raises(ValueError):
        glob_match("a/*", "a\\b", case_sensitive=True)
    with pytest.raises(ValueError):
        glob_match("a\\*", "a/b", case_sensitive=True)


def test_brace_expansion_cap():
    ok = "{" + ",".join(str(i) for i in range(32)) + "}"
    assert glob_match(ok, "31", case_sensitive=True)
    over = "{" + ",".join(str(i) for i in range(33)) + "}"
    with pytest.raises(ValueError):
        glob_match(over, "1", case_sensitive=True)
    with pytest.raises(ValueError):  # 6 x 2 = 64 combinations
        glob_match("{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}", "aaaaaa", case_sensitive=True)
    assert Scope(frozenset({over})).covers(Scope(frozenset({"1"}))) is False  # conservative, no raise


def test_adversarial_inputs_are_fast():
    t = time.perf_counter()
    assert glob_match("/".join(["*"] * 30), "/".join(["a"] * 30), case_sensitive=True)
    assert not glob_match("/".join(["*"] * 30) + "/x", "/".join(["a"] * 29), case_sensitive=True)
    assert not glob_match("**/**/**/x", "/".join(["a"] * 20000), case_sensitive=True)
    assert glob_match("**/**/**/x", "/".join(["a"] * 20000) + "/x", case_sensitive=True)
    assert not glob_match("*a*a*a*a*a*a*a*a*b", "a" * 100_000, case_sensitive=True)
    assert not glob_match("**/*a*a*a*b", "a" * 100_000, case_sensitive=False)
    assert glob_match("**", "a/" * 50_000 + "z", case_sensitive=True)
    assert time.perf_counter() - t < 0.5


def S(*g):
    return Scope(frozenset(g))


def test_covers_conservative():
    assert S("**").covers(S("a/b/*.py", "x"))
    assert Scope.ROOT.covers(Scope.ROOT)
    assert S("a/**").covers(S("a/b/**"))
    assert S("a/**").covers(S("a/*.py"))
    assert S("a/**").covers(S("a/**"))
    assert S("**/*.py").covers(S("src/x.py"))
    assert S("**/*.py").covers(S("**/*.py"))
    assert S("*").covers(S("*.py"))
    assert S("{a,b}/**").covers(S("b/x"))
    assert S("a/**", "b/**").covers(S("a/x", "b/y"))
    # the False side: unprovable or untrue
    assert not S("a/**").covers(S("**/a/*.py"))
    assert not S("a/**").covers(S("ab/x"))
    assert not S("a/b/**").covers(S("a/**"))
    assert not S("*.py").covers(S("src/**"))
    assert not S("src/*.py").covers(S("src/**"))
    assert not S("docs/*.md").covers(S("docs/**/*.md"))
    assert not S("**/*.py").covers(S("**/*.py.bak"))
    assert not S("a/**").covers(S("a/x", "b/y"))
    assert not S("a/**").covers(Scope.ROOT)


def test_disjoint_provable():
    assert S("src/**").disjoint(S("lib/**"))
    assert S("*.py").disjoint(S("*.js"))
    assert S("src/*.py").disjoint(S("docs/*.md"))
    assert S("**/*.ts").disjoint(S("**/*.tsx"))
    assert S("a.{py,js}").disjoint(S("*.md"))
    assert S("src/**", "lib/**").disjoint(S("docs/**"))
    # the False side
    assert not S("*.py").disjoint(S("src/**"))
    assert not S("**/*.py").disjoint(S("**/*.py"))
    assert not S("*.p*").disjoint(S("*.js"))
    assert not S("**/x").disjoint(S("a/**"))
    assert not S("src/*.py").disjoint(S("*.py"))
    assert not S("Src/**").disjoint(S("src/**"))  # case-insensitive file systems
    assert not S("**").disjoint(S("src/**"))
    assert not S("src/**", "lib/**").disjoint(S("lib/x"))


def test_union_normalizes():
    assert S("a/**").union(S("a/b/*.py")) == S("a/**")
    assert S("a/**").union(Scope.ROOT) == Scope.ROOT
    assert S("./a//b/**").normalized() == S("a/b/**")
    assert S("{x,y}/**").normalized() == S("x/**", "y/**")
    assert S("a/**").union(S("b/**")) == S("a/**", "b/**")
    assert S("a/**").union(S("a/**")) == S("a/**")
    assert S("**/*.py", "src/*.py").normalized() == S("**/*.py")


def test_scope_of_each_kind():
    assert scope_of("AGENTS.md", {}, "root") == Scope.ROOT
    assert scope_of("packages/legacy/AGENTS.md", {}, "nested") == S("packages/legacy/**")
    assert scope_of("AGENTS.md", {}, "nested") == Scope.ROOT
    assert scope_of("packages/legacy/CLAUDE.md", {}, "root") == Scope.ROOT
    # Copilot applyTo: comma-separated string, braces keep their commas
    fm = {"applyTo": "**/*.py, src/{a,b}/**"}
    assert scope_of(".github/instructions/x.instructions.md", fm, "path-scoped") == S("**/*.py", "src/a/**", "src/b/**")
    # Cursor globs: list, or string; alwaysApply wins
    assert scope_of(".cursor/rules/x.mdc", {"globs": ["src/**", "*.md"]}, "cursor-rule") == S("src/**", "*.md")
    assert scope_of(".cursor/rules/x.mdc", {"globs": "src/**"}, "cursor-rule") == S("src/**")
    assert scope_of(".cursor/rules/x.mdc", {"alwaysApply": True, "globs": ["src/**"]}, "cursor-rule") == Scope.ROOT
    assert scope_of(".cursor/rules/x.mdc", {"alwaysApply": False}, "cursor-rule") == Scope.ROOT
    # Claude rules: paths
    assert scope_of(".claude/rules/x.md", {"paths": ["docs/**"]}, "claude-rule") == S("docs/**")
    # a nested file with its own globs stays inside its directory
    assert scope_of("pkg/AGENTS.md", {"globs": ["*.py"]}, "nested") == S("pkg/*.py")
    assert scope_of("pkg/AGENTS.md", {"applyTo": "**"}, "nested") == S("pkg/**")
    # non-list, non-string values are ignored; bad patterns raise rather than widen
    assert scope_of("a.md", {"globs": True, "paths": "", "applyTo": []}, "root") == Scope.ROOT
    with pytest.raises(ValueError):
        scope_of("a.md", {"globs": ["../x/**"]}, "root")
    with pytest.raises(ValueError):
        scope_of("a.md", {"globs": ["a\\b"]}, "root")
