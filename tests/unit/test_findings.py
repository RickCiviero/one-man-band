"""The finding codes live in one declared list (model.FINDING_CODES). Nothing the runtime code reports may use a code that is not in it."""

import ast
from pathlib import Path

from onemanband import model

PACKAGE = Path(model.__file__).parent
SEVERITIES = {"info", "warn", "fail"}

PLAN = (  # the Task 9 line of the plan, as written (secret:<rule> and shadowed:<surface> are prefixes)
    "hidden-unicode claude-agents-md-suppressed import-outside-root import-home import-too-deep import-cycle oversized truncated:antigravity "
    "codex-size-limit stale-path stale-script legacy-file case-variant link frontmatter-broken mdc-ignored jsonc-settings "
    "antigravity-rule-discarded fixture-like"
).split()
RULING_R4 = "double-load unreadable gemini-filename-invalid path-unsupported".split()  # already in use when Task 9 began
SKILL_CODES = "skill-unreadable skill-link skill-oversized skill-name-invalid skill-too-many skills-run-invalid".split()  # Tasks 9b and 13b
CHECK_CODES = "lock-missing lock-invalid new-instruction-file new-on-demand-file glue-changed mirror-drift budget-exceeded".split()  # Task 17
IN_USE_BEFORE_TASK_9 = "html-comment-stripped settings-json-invalid frontmatter-scope-unusable codex-fallback-invalid too-many-files".split()


def code_args(node: ast.AST):
    """(code or prefix, is_prefix) for the first argument of a report. A name is skipped: that code comes from a table declared on its own."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value, False
    elif isinstance(node, ast.JoinedStr):  # f"secret:{rule}": the constant head is the prefix
        head = node.values[0]
        yield (head.value if isinstance(head, ast.Constant) else ""), True
    elif isinstance(node, ast.IfExp):
        yield from code_args(node.body)
        yield from code_args(node.orelse)


def emitted(tree: ast.AST):
    """(line, code or prefix, is_prefix) for every `view.add(code, path, severity, detail)` and `Finding(code, path, line, severity, detail)`."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        is_add = name == "add" and len(node.args) >= 4 and isinstance(node.args[2], ast.Constant) and node.args[2].value in SEVERITIES
        if is_add or name == "Finding":
            for code, prefix in code_args(node.args[0]):
                yield node.lineno, code, prefix


def declared(code: str, *, prefix: bool = False) -> bool:
    if prefix:
        return code in model.FINDING_PREFIXES
    return code in model.FINDING_CODES or code.startswith(model.FINDING_PREFIXES)


def test_every_code_the_runtime_emits_is_declared():
    undeclared = []
    seen = 0
    for path in sorted(PACKAGE.rglob("*.py")):
        for line, code, prefix in emitted(ast.parse(path.read_text(encoding="utf-8"))):
            seen += 1
            if not declared(code, prefix=prefix):
                undeclared.append(f"{path.relative_to(PACKAGE).as_posix()}:{line} {code!r}")
    assert seen > 30  # the scan is not vacuous: resolvers, the view and the scan itself report through these two calls
    assert not undeclared, undeclared


def test_the_declared_list_has_the_plan_codes_the_rulings_and_the_codes_already_in_use():
    for code in (*PLAN, *RULING_R4, *IN_USE_BEFORE_TASK_9):
        assert code in model.FINDING_CODES, code
    assert model.FINDING_PREFIXES == ("secret:", "shadowed:")
    assert declared("secret:aws-access-key") and declared("shadowed:zed") and not declared("secret") and not declared("made-up")


def test_the_scan_adds_exactly_one_code_of_its_own_to_the_plan_and_the_rulings():
    known = {*PLAN, *RULING_R4, *IN_USE_BEFORE_TASK_9, *SKILL_CODES, *CHECK_CODES}
    assert set(model.FINDING_CODES) - known == {"unscanned-name"}  # R4: a Cline .txt rule the scan cannot read
