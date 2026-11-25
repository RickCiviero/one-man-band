"""Materialise tests/fixtures/repos/<name>/**/*.fx into a temp tree. Fixtures end in `.fx` so no agent loads them as live instructions.

Top-level `{{HOME}}` and `{{PARENT}}` directories in a fixture land in `<dst>.parent/home` and `<dst>.parent` instead of the repo.
Use a fresh subdirectory as `dst` (for example `tmp_path / "repo"`), never `tmp_path` itself.
"""

import shutil
from pathlib import Path

REPOS = Path(__file__).parent / "fixtures" / "repos"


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
        shutil.copyfile(f, target)  # bytes kept as they are
    return dst
