# Architecture

## One rule

Models propose; host code validates and executes.

That rule stays unchanged as the notebooks add approval, durability, and more specialized agents.
The model never becomes the database, policy engine, authorization layer, or evidence authority.

## Business-state architecture

The agents in notebook 04 do not call one another. They coordinate through persisted, typed business
state. Each downstream agent sees only the records needed for its responsibility.

```mermaid
flowchart LR
    T["New task"] --> TSA["Task Skill Agent"]
    TSA --> TSM[("Task Skill Matrix")]
    TSM --> AA1["Allocation Agent"]
    ESM[("Employee Skill Matrix")] --> AA1
    AA1 -->|"no safe candidate + exact gaps"| GAP[("Allocation decision")]
    GAP --> UA["Upskilling Agent"]
    ESM --> UA
    C[("Course catalog")] --> UA
    UA --> CA[("Course assignment")]
    CA --> HC["Employee completion"]
    HC --> ASA["Assessment Agent"]
    ASA --> AS[("Customized assignment")]
    AS --> HS["Immutable learner submission"]
    HS --> ASA2["Assessment Agent"]
    ASA2 -->|"pass only"| EV[("Verified evidence")]
    EV --> ESA["Employee Skill Agent"]
    ESA --> ESM
    ESM --> AA2["Fresh Allocation Agent"]
    TSM --> AA2
    AA2 -->|"safe recommendation"| R[("Allocation plan")]
```

The two allocation boxes are intentionally fresh agent instances. The second decision must come from
current persisted state, not from clearing or reusing the first agent's conversation.

## Notebook progression

### 01 — Evidence-grounded recommendation

Three read tools expose unassigned work, task requirements, and current candidate evidence. The model
must cover the active queue exactly once. Deterministic verification rejects unknown employees,
ineligible recommendations, invalid abstention, and combined recommendations that exceed capacity.

### 02 — Exact Slack approval

The single write tool is guarded by a Slack decision. Before the message is sent, the host persists a
review containing the exact task, employee, rationale, normalized skill requirements, and candidate
evidence in a proposal snapshot. The Slack adapter enforces the configured reviewer before recording a
decision; execution then revalidates the current snapshot and assigns exactly once.

Reject can close the proposal or request one different alternative. A second rejection stops. An
unexpected reviewer, timeout, stale snapshot, duplicate click, or unsupported action fails closed.

### 03 — Durable approval

A Strands `BeforeToolCallEvent` hook interrupts immediately before the write. The persisted review is
bound to the Strands session, tool-use ID, and interrupt ID. The start call returns rather than holding
a process open. After the human decision, a fresh agent restores the file-backed session and resumes
the exact pending tool call.

### 04 — Evidence-driven skill development

The AWS-cost task needs AWS 5 and SQL 4. Nobody initially qualifies. Neha has AWS 5 and SQL 3, so the
system assigns a SQL-4 course. Completion does not change her matrix. An assessment is created, the
learner submits an immutable answer, and a read-only evaluator checks it across multiple reproducible
fixtures and records every attempt. Failure creates no evidence. A pass creates one evidence row, the
Employee Skill Agent publishes the one-level delta, and a fresh allocator can finally recommend Neha.

## Authority table

| Concern | Authority |
| --- | --- |
| Task, skill, workload, course, submission, evidence | SQLite business state |
| Semantic interpretation and next tool choice | Strands model loop |
| Proposal schema | Pydantic model in the notebook |
| Eligibility, capacity, and skill/evidence invariants | Host modules |
| Human decision | Persisted review decision |
| Human interaction transport | Slack Socket Mode |
| Pause/resume mechanics | Strands interrupt + session manager |
| Side effect | Idempotent host transaction |

## Why no graph

The learning objective is to observe each responsibility and state transition. A graph would hide the
exact point where a recommendation becomes a gap, a course becomes completion, and a pass becomes
evidence. The notebook therefore uses explicit run → observe pairs. Orchestration is a later concern,
after the business contracts are understood.
