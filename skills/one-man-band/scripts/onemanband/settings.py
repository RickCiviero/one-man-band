"""User config + admin policy. The merge only ever NARROWS what policy allows."""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import paths
from .safe_io import read_text

DEFAULT_MAX_BATCHES = 10
USER_LEVELS = ("off", "report", "analyze")  # ordered: each is a wider reach into user-level files
SKILL_RUNS = ("off", "list", "run")  # ordered: off hides the skills pass, list shows the checklist only, run may select
KEYS = ("deny_surfaces", "user_level", "max_batches", "require_lossless", "skill_run")


@dataclass
class Settings:
    deny_surfaces: frozenset[str]
    user_level: str  # off | report | analyze; a policy value is an upper bound
    max_batches: int
    require_lossless: bool
    sources: dict[str, str]  # key -> default | policy | config | policy+config
    skill_run: str = "run"  # off | list | run; a policy value is an upper bound


def _read(path: Path, label: str) -> dict:
    if not path.is_file():
        return {}
    try:
        data = tomllib.loads(read_text(path))
    except (tomllib.TOMLDecodeError, OSError, UnicodeError) as e:
        raise ValueError(f"{label}: cannot read {path}") from e
    for k, v in data.items():
        if k not in KEYS:
            raise ValueError(f"{label}: unknown key {k!r}")
        ok = {
            "deny_surfaces": isinstance(v, list) and all(isinstance(x, str) for x in v),
            "user_level": v in USER_LEVELS,
            "max_batches": isinstance(v, int) and not isinstance(v, bool) and v >= 1,
            "require_lossless": isinstance(v, bool),
            "skill_run": v in SKILL_RUNS,
        }[k]
        if not ok:
            raise ValueError(f"{label}: bad value for {k!r}")
    return data


def load_settings(
    env: Mapping[str, str], platform: str, *, policy: Path | None = None, config: Path | None = None
) -> Settings:
    # No env var may redirect the policy file: it must not be replaceable by the user it constrains.
    pol = _read(policy or paths.policy_file(env, platform), "policy file")
    cfg = _read(config or paths.config_dir(env, platform) / "config.toml", "config file")

    def src(key: str) -> str:
        return "+".join(n for n, d in (("policy", pol), ("config", cfg)) if key in d) or "default"

    levels = [d["user_level"] for d in (pol, cfg) if "user_level" in d]
    runs = [d["skill_run"] for d in (pol, cfg) if "skill_run" in d]
    batches = [d["max_batches"] for d in (pol, cfg) if "max_batches" in d]
    return Settings(
        deny_surfaces=frozenset(pol.get("deny_surfaces", [])) | frozenset(cfg.get("deny_surfaces", [])),
        user_level=min(levels, key=USER_LEVELS.index) if levels else "analyze",
        max_batches=min(batches) if batches else DEFAULT_MAX_BATCHES,
        require_lossless=bool(pol.get("require_lossless") or cfg.get("require_lossless")),
        sources={k: src(k) for k in KEYS},
        skill_run=min(runs, key=SKILL_RUNS.index) if runs else "run",
    )
