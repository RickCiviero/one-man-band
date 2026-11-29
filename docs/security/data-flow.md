# Data flow

Project instruction files (and, only on request, user-level ones) are read by One Man Band, which only reads. They become redacted, fenced batches in a private temporary directory. The batches go to the AI provider that the harness already uses, through that harness. The answer comes back as JSON, is validated locally, and becomes local files.

Those files were already sent to that provider in every session. The exception is a user-level file of another tool, which is why `--user-level analyze` is opt-in. The installed-skill pass adds one flow: the matched paragraph of each candidate skill, and only that, goes to the model for labelling, through the same harness and provider.

One Man Band itself makes no network call (S2) and has no runtime dependencies (S1).

```mermaid
flowchart LR
    subgraph local["Local machine"]
        F["Project instruction files<br/>(read-only)"]
        U["User-level files<br/>(only with --user-level analyze)"]
        R["One Man Band runtime<br/>stdlib only, no network"]
        T["Private temp dir<br/>redacted, fenced batches"]
        V["Local validation<br/>gates P0-P9"]
        W["Allow-listed project files<br/>diff, approval code, backup, atomic write"]
    end
    H["Harness (the tool the user already runs)"]
    P["AI provider the harness already uses"]
    F --> R
    U -.opt-in.-> R
    R -->|"S5 redact"| T
    T --> H
    H <-->|"the harness own connection"| P
    H -->|"JSON answer"| V
    V -->|"only if every gate passes"| W
```

| Step | What happens | Control |
|---|---|---|
| Read | Project files only, inside the project root; links that leave it are reported, not followed | S4 |
| Redact | Secrets are replaced before batching; a secret is a finding with a place, never a value | S5, S11 |
| Batch | Written to a private directory; deleted by `clean` and on failure | S8 |
| Send | By the harness, to its own provider; `preview` shows exactly what is sent | S9 |
| Validate | Schema and gates P0 to P9; hidden Unicode and risky directives screened | S6 |
| Write | Allow-listed targets only, from the hash-pinned dry run, after an approval | S7, S13 |

Not in the flow: any other network endpoint, telemetry, a cache outside the run directory, and any file outside the allow-list.
