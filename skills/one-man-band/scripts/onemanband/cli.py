import sys

from . import __version__


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--version"]:
        print(f"one-man-band {__version__}")
        return 0
    print("usage: one-man-band --version", file=sys.stderr)
    return 2
