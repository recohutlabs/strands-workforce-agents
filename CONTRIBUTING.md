# Contributing

Keep changes aligned with the repository's teaching contract: one visible business step at a time,
model proposals behind deterministic host validation, and honest proof labels.

Before opening a pull request:

```bash
python -m pytest
ruff check src tests scripts
python scripts/check_notebooks.py
```

Do not add real workforce data, credentials, Slack receipts, generated databases, session snapshots,
or notebook outputs containing private identifiers. New model-driven behavior needs a deterministic
contract test and an explicit statement of what remains unproven.

