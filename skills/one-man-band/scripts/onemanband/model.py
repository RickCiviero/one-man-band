"""Shared data model. Later tasks add more types here."""

from dataclasses import dataclass
from typing import Literal

BlockType = Literal["heading", "bullet", "paragraph", "code", "table", "quote", "html-comment", "frontmatter", "blank"]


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
