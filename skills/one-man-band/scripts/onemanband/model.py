"""Shared data model. Later tasks add more types here."""

from dataclasses import dataclass
from typing import Literal

from .imports import ImportEdge
from .safe_io import FileMeta
from .scope import Scope

BlockType = Literal["heading", "bullet", "paragraph", "code", "table", "quote", "html-comment", "frontmatter", "blank"]

# Every code a finding may carry, in one place. `secret:<rule>` and `shadowed:<surface>` are prefixes: the rest of the code names a redaction
# rule or a surface. tests/unit/test_findings.py fails when the runtime code reports a code that is not declared here.
FINDING_PREFIXES = ("secret:", "shadowed:")
FINDING_CODES = frozenset(
    # the Task 9 list of the plan
    "hidden-unicode claude-agents-md-suppressed import-outside-root import-home import-too-deep import-cycle oversized truncated:antigravity "
    "codex-size-limit stale-path stale-script legacy-file case-variant link frontmatter-broken mdc-ignored jsonc-settings "
    "antigravity-rule-discarded fixture-like "
    # added by ruling R4: already in use when Task 9 began
    "double-load unreadable gemini-filename-invalid path-unsupported "
    # in use since Tasks 6 to 8, and in neither of the two lines above
    "html-comment-stripped settings-json-invalid frontmatter-scope-unusable codex-fallback-invalid too-many-files "
    # new in Task 9: a file in a rules folder that the scan does not read, for example a Cline `.txt` rule
    "unscanned-name "
    # Task 9b: the installed-skill inventory
    "skill-unreadable skill-link skill-oversized skill-name-invalid skill-too-many "
    # Task 13b: a skills run whose record cannot be used
    "skills-run-invalid "
    # Task 17: what `check` reports against the lock
    "lock-missing lock-invalid new-instruction-file new-on-demand-file glue-changed mirror-drift budget-exceeded".split()
)
# `stale-path` and `stale-script` are reported by evidence.stale_refs (Task 10).


@dataclass(frozen=True)
class Block:
    id: str
    file_id: str
    start: int
    end: int
    type: BlockType
    heading_path: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class Finding:
    """Ids, counts and paths only: never instruction text."""

    code: str
    path: str
    line: int | None
    severity: Literal["info", "warn", "fail"]
    detail: str


@dataclass
class SourceFile:
    """One instruction file. `kind` is the registry's kind for the file (root, nested, rule, legacy, ...). `scope` is where its rules apply; an
    empty scope means the frontmatter that sets it is broken or not understood, so the file is never taken for a root file. `path` is
    repo-relative, or absolute for a user or managed file."""

    id: str
    path: str
    kind: str
    scope: Scope
    frontmatter: dict
    frontmatter_broken: bool
    meta: FileMeta
    trust: Literal["project", "user", "managed", "vendored", "submodule"]
    blocks: list[Block]
    imports: tuple[ImportEdge, ...] = ()  # the `@` references the file itself contains, with what each resolves to (spec 5.2)


@dataclass
class Rule:
    """One atomic rule the model extracted (spec 5.2). `scope` None means the rule inherits the scope of its file."""

    id: str
    blocks: tuple[str, ...]
    quote: str
    statement: str
    kind: Literal["command", "convention", "constraint", "workflow", "fact", "pointer", "persona", "tooling"]
    topic: str
    keys: dict[str, str]
    modality: str
    scope: Scope | None
    audience: Literal["all"] | tuple[str, ...]
    safety: bool


@dataclass
class Plan:
    """The validated plan (spec 7.2). Each entry is the plain dict the model wrote, checked by `schema.validate_plan`."""

    merges: list[dict]
    conflicts: list[dict]
    drops: list[dict]
    private: list[dict]
    verbatim: list[dict]


@dataclass(frozen=True)
class Cluster:
    """Rules that say the same thing: equal normalised statements (`exact`), token Jaccard >= 0.8 on one topic (`near`), or one key and value."""

    id: str
    rules: tuple[str, ...]
    kind: Literal["exact", "near", "key"]


@dataclass(frozen=True)
class Conflict:
    """Rules that disagree (spec 7.2). `surfaces_view[s]` is what surface `s` does today: a rule id it favours, `undefined`, or `only:<rule id>`
    when it loads only one side."""

    id: str
    rules: tuple[str, ...]
    key: str | None
    values: tuple[str, ...]
    candidate_class: str
    evidence: tuple[str, ...]
    surfaces_view: dict[str, str]


@dataclass
class Item:
    """One line of the output (spec 5.2). `rules` are the ids it carries."""

    id: str
    text: str
    rules: tuple[str, ...]
    modality: str


@dataclass(frozen=True)
class Verbatim:
    """A source block copied byte-exact into `section`."""

    id: str
    block: str
    section: str


@dataclass
class ScopedGroup:
    globs: tuple[str, ...]
    items: list[Item]


@dataclass
class Draft:
    """The validated draft (spec 5.2). `review` maps an item id to the names of the risky patterns its text matches."""

    sections: dict[str, list[Item]]
    scoped: list[ScopedGroup]
    tool_notes: list[Item]
    private: dict[str, list[Item]]
    verbatim: list[Verbatim]
    review: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class Disposition:
    """What became of one rule. `kind`: kept, merged, scoped, private, superseded, stale, dropped. `item` is the carrying item (or the verbatim
    block id), `by` the winning rule of a supersession, `decision` the id of the question that backs it."""

    kind: str
    item: str | None = None
    by: str | None = None
    decision: str | None = None
    surface: str | None = None
