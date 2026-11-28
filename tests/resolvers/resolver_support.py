"""Shared helpers for the Task 7 resolver tests: build a tree in tmp_path, run one resolver, read states back."""

from onemanband.surfaces import RESOLVERS, ResolveContext
from onemanband.view import ProjectView


def put(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))  # exact bytes: no newline translation on Windows


def build(tmp_path, files):
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        put(root, rel, text)
    return root


def run(root, sid, *, cwd=None, touched=(), home=None, opts=None):
    """`home` stands in for the user's home (a tmp directory); the machine's real home is never read. The view holds the files of the registry the
    resolver is given (`opts["registry"]`, for a test that replaces it), the shipped one otherwise."""
    view = ProjectView.from_disk(root, home=root.parent, registry=(opts or {}).get("registry"))
    ctx = ResolveContext(cwd=cwd or root, touched=tuple(root / t for t in touched), env={"HOME": str(home or root.parent / "nohome")}, platform="linux")
    return RESOLVERS[sid](view, ctx, **(opts or {})), view


def state(acts, f):
    return [a.state for a in acts if a.file == f]


def act(acts, f):
    (a,) = [a for a in acts if a.file == f]
    return a


def codes(view):
    return [f.code for f in view.findings]
