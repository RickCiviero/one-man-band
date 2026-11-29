"""ClusterFuzzLite target: bytes given to the frontmatter parser and to the draft validator may only ever raise the declared errors
(FrontmatterError, ValidationError). build.sh puts the shipped runtime on PYTHONPATH."""

import json
import sys

import atheris
from gates_support import PRIVATE, check  # a fixture world built in memory: six rules in three files
from onemanband import frontmatter
from onemanband.schema import ValidationError


def TestOneInput(data: bytes) -> None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return
    try:
        frontmatter.parse(text)
    except frontmatter.FrontmatterError:
        pass
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        return
    try:
        check(doc, plan=PRIVATE)
    except ValidationError:
        pass


def main() -> None:
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
