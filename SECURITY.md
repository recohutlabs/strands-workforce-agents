# Security policy

## Supported version

This reference implementation supports the latest `main` revision only.

## Report a vulnerability

Please use GitHub private vulnerability reporting for this repository. Do not open a public issue
containing credentials, personal data, Slack receipts, or exploit details.

## Local-data rules

- Keep model and Slack credentials in an untracked `.env` file.
- Never commit generated databases, WAL/SHM files, Strands sessions, notebook checkpoints, or raw
  interaction receipts.
- Use only synthetic workforce data in public examples.
- Treat model tool inputs as untrusted. Host validation remains mandatory before every write.
- Do not use this reference implementation for real employment decisions without an independent
  legal, privacy, fairness, and security review.

