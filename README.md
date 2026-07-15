# Strands Workforce Agents

[![CI](https://github.com/recohutlabs/strands-workforce-agents/actions/workflows/ci.yml/badge.svg)](https://github.com/recohutlabs/strands-workforce-agents/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Maturity: reference implementation](https://img.shields.io/badge/maturity-reference%20implementation-6b7280.svg)](#scope-and-limits)

![A responsible allocation agent pauses an unsafe match and opens an evidence-backed path to readiness](docs/assets/social-preview.jpg)

**Companion article:** [The Best Thing Our Task-Allocation Agent Did Was Refuse](https://medium.com/recohut-ai-labs/the-best-thing-our-task-allocation-agent-did-was-refuse-2c68a8754c49)

An executable teaching repository for a useful Strands progression:

> evidence-grounded recommendation → exact Slack approval → durable pause/resume → verified skill development → safe recommendation

The central behavior is refusal. When a task needs AWS level 5 and SQL level 4, the allocator does
not choose the closest person. It abstains until evidence proves that someone meets both requirements.

![Independent agents coordinate through persisted business state](docs/assets/architecture.png)

## What is here

| Notebook | Business capability | Strands capability |
| --- | --- | --- |
| [`01-task-allocation.ipynb`](notebooks/01-task-allocation.ipynb) | Recommend only eligible employees, or abstain | Agent loop, tools, structured output |
| [`02-slack-hitl.ipynb`](notebooks/02-slack-hitl.ipynb) | Assign only after an exact reviewer approval | Human-in-the-loop intervention + Slack buttons |
| [`03-durable-approval.ipynb`](notebooks/03-durable-approval.ipynb) | Resume the reviewed tool call after a process boundary | Interrupts + file-backed sessions |
| [`04-skill-development-loop.ipynb`](notebooks/04-skill-development-loop.ipynb) | Turn a skill gap into verified readiness | Five specialized, human-stepped agents |

All four notebooks use one synthetic workforce: two data engineers and one manager. Every notebook
creates its own disposable SQLite database; no runtime database or session is committed.

## Quick start

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[all]'
cp .env.example .env
jupyter lab
```

Configure any OpenAI-compatible endpoint supported by the Strands OpenAI adapter:

```dotenv
MODEL_API_KEY=...
MODEL_BASE_URL=https://your-provider.example/v1
MODEL_ID=your-model-id
```

Start with notebook 01. Notebooks 02 and 03 also need a Slack app; follow
[`docs/slack-setup.md`](docs/slack-setup.md) before running their connection cells.

## The boundary that makes the demo useful

The model interprets task language, chooses tools, explains trade-offs, and proposes actions. The host
application owns facts and consequences.

| Model may decide | Host must enforce |
| --- | --- |
| Which catalogued skills a task implies | Skill IDs, level bounds, and weights |
| Which eligible employee is the best fit | Eligibility, workload, and joint capacity |
| Whether no safe candidate exists | Complete plan coverage and valid abstention |
| Which course closes the smallest real gap | Employee/task/course compatibility |
| When to request and grade an assessment | Bounded assignment, immutable submission, and multi-fixture read-only grading |
| Which verified evidence should update a skill | Evidence ceiling and monotonic matrix update |

Slack is only the decision transport. A stored review binds approval to the exact task requirements,
candidate, and evidence snapshot. Execution revalidates current state and is idempotent. Strands owns
the durable pause and resume; SQLite remains the business authority.

See [`docs/architecture.md`](docs/architecture.md) for the complete boundary and
[`docs/evidence.md`](docs/evidence.md) for proof labels and validation commands.

## Run deterministic checks

```bash
python -m pytest
ruff check src tests scripts
python scripts/check_notebooks.py
```

These checks do not call a model or Slack. Live-model notebook runs and real Slack button flows are
separate manual smoke lanes because credentials and human input are intentionally not part of CI.

## Scope and limits

This is a reference implementation, not a production workforce platform.

- The dataset is synthetic and intentionally small.
- SQLite is used to make every state transition inspectable.
- Course completion and learner submission are explicit product/human events.
- The SQL assessment is deliberately narrow and executes only read-only statements against multiple
  reproducible fixtures; it is not secure remote proctoring.
- Notebook 04 is a visible sequential workflow of five model-driven specialists, not a graph, swarm,
  or autonomous orchestrator.
- Recommendation quality still needs domain-specific evaluation before operational use.
- Employment decisions require legal, fairness, privacy, and organizational review beyond this demo.

## Project layout

```text
notebooks/                 agent-specific prompts, tools, contracts, and run/observe cells
src/strands_workforce/     reusable storage, policy, transport, durability, and assessment code
tests/                     deterministic contract and regression tests
scripts/                   public-safety and output-normalization checks
docs/                      architecture, Slack setup, evidence, and media
```

## Security and support

Never commit `.env`, Slack receipts, runtime databases, WAL/SHM files, or Strands session snapshots.
See [`SECURITY.md`](SECURITY.md) for reporting and [`SUPPORT.md`](SUPPORT.md) for usage questions.

## License

Apache-2.0. See [`LICENSE`](LICENSE).
