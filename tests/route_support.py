"""A whole run for the route tests: a small repository, `scan`, and the three gates, through the command line like the skill does it."""

import json
import os
import sys

from fs_support import build
from onemanband import cli, paths

FILES = {
    "AGENTS.md": "- Always run `pnpm test` before pushing.\n",
    "CLAUDE.md": "- Always use `vitest` for tests.\n",
    ".cursorrules": "- Always keep `eslint` happy.\n",
}
SURFACES = "claude-code,codex,cursor"


def state_runs():
    return paths.state_dir(os.environ, sys.platform) / "runs"


def validated_run(tmp_path, monkeypatch, files=None, surfaces=SURFACES, scan_args=(), setup=None):
    """(project root, run dir) after scan, validate rules, validate plan and validate draft all passed. One rule and one item per bullet."""
    root = build(tmp_path, FILES if files is None else files)
    if setup:
        setup(root)
    monkeypatch.chdir(root)
    run = tmp_path / "run"
    assert cli.main(["scan", "--surfaces", surfaces, "--user-level", "off", "--out", str(run), *scan_args]) == 0
    inv = json.loads((run / "inventory.json").read_text(encoding="utf-8"))
    rules, items = [], []
    for f in inv["files"]:
        for b in f["blocks"]:
            if b["type"] != "bullet":
                continue
            n = len(rules) + 1
            text = _bullet(root / f["path"], b["start"])
            rules.append({"id": f"R{n}", "blocks": [b["id"]], "quote": text, "statement": text, "keys": {}, "kind": "convention", "topic": "tooling",
                          "modality": "must", "scope": None, "audience": "all", "safety": False})
            items.append({"id": f"I{n}", "text": text, "rules": [f"R{n}"], "modality": "must"})
    write = lambda name, obj: (tmp_path / name).write_text(json.dumps(obj), encoding="utf-8")  # noqa: E731
    write("rules.json", {"rules": rules, "skipped": []})
    write("plan.json", {"version": 1, "merges": [], "conflicts": [], "drops": [], "private": [], "verbatim": []})
    write("draft.json", {"version": 1, "sections": [{"name": "commands", "items": items}], "scoped": [], "tool_notes": [], "private": {}, "verbatim": []})
    rules_file = str(tmp_path / "rules.json")
    assert cli.main(["validate", "rules", rules_file]) == 0
    assert cli.main(["validate", "plan", str(tmp_path / "plan.json"), "--rules", rules_file]) == 0
    assert cli.main(["validate", "draft", str(tmp_path / "draft.json"), "--rules", rules_file]) == 0
    return root, run


def _bullet(path, line):
    return path.read_text(encoding="utf-8").splitlines()[line - 1][2:]


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file() and ".git" not in p.parts}


def applied(tmp_path, monkeypatch, surfaces=SURFACES, claude="none", files=None, scan_args=()):
    """(project root, Lock) after a whole run: scan, the gates, dry run and apply (no terminal, so the code is passed)."""
    from onemanband import lock as lockmod
    from onemanband import route
    from onemanband.writers import GlueOptions

    root, run = validated_run(tmp_path, monkeypatch, files=files, surfaces=surfaces, scan_args=scan_args)
    opts = GlueOptions(surfaces.split(","), claude, "import", "--keep-scoped" in scan_args)
    rec = route.dry_run(run, options=opts, env=os.environ, platform=sys.platform)
    route.apply(rec.run_id, rec.code, interactive=False, env=os.environ, platform=sys.platform)
    return root, lockmod.load(root / lockmod.NAME)
