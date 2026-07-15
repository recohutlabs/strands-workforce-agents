# Evidence and proof labels

This repository separates deterministic contract proof from integrations that require a live model or
human reviewer.

## Current checked evidence

Validated on 2026-07-15 from a fresh local virtual environment:

- `38 passed` in the deterministic test suite;
- Ruff and the four-notebook public-safety contract passed;
- notebooks 01 and 04 executed top to bottom in a bounded local model lane, with monotonic execution
  counts, no error outputs, and all host assertions green; the public artifacts omit provider receipts,
  so this is operator-reported rather than independently verifiable live-model proof; and
- notebooks 02 and 03 remain intentionally unexecuted public artifacts because real Slack decisions
  are a credentialed manual integration lane.

## Deterministic CI

```bash
python -m pytest
ruff check src tests scripts
python scripts/check_notebooks.py
```

This lane proves fixture reset, eligibility, abstention, joint capacity, proposal identity, reviewer
authorization, requirement-weight stale-state detection, idempotent execution, bounded rejection,
interrupt/session contracts, restart-safe grading discovery, immutable assessment submissions,
constant-output rejection across multiple fixtures, failed-attempt audit, pass-only evidence, and
matrix updates. It does not prove model quality or a real Slack installation.

## Live model notebook proof

Notebooks 01 and 04 are designed for top-to-bottom execution with a configured OpenAI-compatible
model. A valid report names the provider, model, executed notebook, observed tool path, final typed
result, and whether host verification passed. Cleaned notebook output must not contain credentials,
private IDs, raw review snapshots, or runtime paths.

## Manual Slack integration proof

Notebooks 02 and 03 require a real reviewer action. A valid redacted receipt records:

- notebook and scenario;
- approve or reject path;
- authoritative final review status;
- task mutation or confirmed non-mutation;
- durable session restored from a fresh runtime for notebook 03; and
- replay result.

Slack member IDs, channel IDs, message timestamps, proposal hashes, and full snapshots stay local.

## Honest boundary

A deterministic scripted model around real Strands interrupts proves the pause/resume harness, not
live-model reliability. A rendered button proves UI transport, not authorization or execution. Only
the highest completed gate should be reported.
