"""Materialise tests/fixtures/repos/<name>/**/*.fx into a temp tree. Fixtures end in `.fx` so no agent loads them as live instructions.

Top-level `{{HOME}}` and `{{PARENT}}` directories in a fixture land in `<dst>.parent/home` and `<dst>.parent` instead of the repo.
Use a fresh subdirectory as `dst` (for example `tmp_path / "repo"`), never `tmp_path` itself.

A file without markers is copied byte for byte. These markers are expanded when a file is materialised, so that no secret, hidden character or
huge file is ever committed (the corpora are built here, at test time):
  {{SECRET:name}}   a fake secret from tests/secrets_corpus.py (`github-pat`, `private-key-block`, `github-pat#fine`, ...)
  {{CP:200B}}       the character with that hexadecimal code point
  {{LINE:text:n}}   `text` and a newline, n times
  {{REPEAT:text:n}} `text`, n times, with no newline
"""

import re
from pathlib import Path

from secrets_corpus import SECRETS

REPOS = Path(__file__).parent / "fixtures" / "repos"
_MARK = re.compile(rb"\{\{(SECRET|CP|LINE|REPEAT):([^{}\n]+)\}\}")


def _expand(data: bytes) -> bytes:
    def one(m: re.Match) -> bytes:
        kind, arg = m.group(1).decode(), m.group(2).decode("utf-8")
        if kind == "SECRET":
            return SECRETS[arg].encode("utf-8")
        if kind == "CP":
            return chr(int(arg, 16)).encode("utf-8")
        text, _, n = arg.rpartition(":")
        return (text + ("\n" if kind == "LINE" else "")).encode("utf-8") * int(n)

    return _MARK.sub(one, data)


def make(name: str, dst: Path) -> Path:
    src, dst = REPOS / name, Path(dst)
    if not src.is_dir():
        raise FileNotFoundError(name)
    places = {"{{HOME}}": dst.parent / "home", "{{PARENT}}": dst.parent}
    dst.mkdir(parents=True, exist_ok=True)
    (dst / ".git").mkdir(exist_ok=True)
    for f in sorted(p for p in src.rglob("*") if p.is_file()):
        rel = f.relative_to(src)
        base = places.get(rel.parts[0], dst)
        target = base.joinpath(*(rel.parts[1:] if rel.parts[0] in places else rel.parts))
        if target.name.endswith(".fx"):
            target = target.with_name(target.name[:-3])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_expand(f.read_bytes()))  # bytes kept as they are, except for the markers above
    return dst
