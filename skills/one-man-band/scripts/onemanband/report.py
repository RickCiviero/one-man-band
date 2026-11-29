"""The token table (spec 9) and the run report. Paths, counts, ids and choices only: no instruction text, and no custom answer of the owner."""

from collections.abc import Sequence


def _change(before: int, after: int) -> str:
    if before == 0:
        return f"+{after:,}" if after else "-"
    return f"{round(100 * (after - before) / before):+d}%"


def token_table(rows: Sequence[tuple[str, int, int]]) -> str:
    """`rows` are (surface, before, after) in est. tokens of the always-on load. A surface whose cost rises is marked [amber]."""
    out = [f"{'Surface':<26}{'Before':>9}{'After':>9}{'Change':>9}"]
    for sid, before, after in rows:
        mark = "  [amber] the always-on cost rises: it now receives the shared rules" if after > before else ""
        out.append(f"{sid:<26}{before:>9,}{after:>9,}{_change(before, after):>9}{mark}")
    return "\n".join(out)


def break_even(analysis_tokens: int, surface: str, saved: int) -> str:
    if saved <= 0:
        return f"Break-even: {surface} saves nothing per session, so the analysis (~{analysis_tokens:,} est. tokens) does not pay back there."
    n = -(-analysis_tokens // max(1, saved))
    return f"Break-even: the analysis (~{analysis_tokens:,} est. tokens) pays back after ~{n} session(s) of {surface}."


def build(
    run_id: str, root: str, surfaces: Sequence[str], files: Sequence[tuple[str, str]], decisions: Sequence[tuple[str, str]], table: str,
    undo: bool = True,
) -> str:
    """`files` are (path, what happens to it), `decisions` (question id, choice)."""
    out = [f"# One Man Band run {run_id}", "", f"Project: {root}", f"Surfaces: {', '.join(surfaces) or 'none'}", "",
           "Gates: P1-P9 passed (the draft was validated).", "", "Files:"]
    out += [f"- {p} ({what})" for p, what in files] or ["- (none: already up to date)"]
    out += ["", "Decisions:"]
    out += [f"- {q}: {c}" for q, c in decisions] or ["- (none)"]
    out += ["", "Token table (est. tokens, always-on):", "", table, "", f"Backups: the state directory, runs/{run_id}/backup"]
    if undo:
        out.append(f"Undo with: one-man-band undo {run_id}")
    return "\n".join(out) + "\n"
