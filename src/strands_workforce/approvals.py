"""Persisted exact-proposal approval and idempotent execution."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from .allocation import AllocationStore


class ApprovalStore:
    """Own the review lifecycle; Slack and Strands are adapters to this authority."""

    def __init__(self, allocation: AllocationStore) -> None:
        self.allocation = allocation

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _review(row: Any) -> dict[str, Any]:
        review = dict(row)
        review["replan_requested"] = bool(review["replan_requested"])
        review["replan_allowed"] = bool(review["replan_requested"] and review["revision"] < 1)
        # Public callers get proposal identity, not the potentially sensitive raw snapshot.
        review.pop("proposal_snapshot_json", None)
        return review

    def get_review(self, review_id: str) -> dict[str, Any]:
        with self.allocation.connect() as connection:
            row = connection.execute(
                "SELECT * FROM allocation_reviews WHERE review_id = ?", (review_id,)
            ).fetchone()
        if row is None:
            raise ValueError(f"Unknown allocation review: {review_id}")
        return self._review(row)

    def find_for_session(self, session_id: str) -> dict[str, Any] | None:
        with self.allocation.connect() as connection:
            row = connection.execute(
                "SELECT * FROM allocation_reviews WHERE session_id = ?", (session_id,)
            ).fetchone()
        return self._review(row) if row is not None else None

    def create_review(
        self,
        task_id: str,
        employee_id: str,
        rationale: str,
        *,
        parent_review_id: str | None = None,
        session_id: str | None = None,
        tool_use_id: str | None = None,
    ) -> dict[str, Any]:
        if not rationale.strip():
            raise ValueError("rationale is required")
        if bool(session_id) != bool(tool_use_id):
            raise ValueError("session_id and tool_use_id must be provided together")
        if session_id:
            existing = self.find_for_session(session_id)
            if existing is not None:
                same = (
                    existing["tool_use_id"] == tool_use_id
                    and existing["task_id"] == task_id
                    and existing["proposed_employee_id"] == employee_id
                    and existing["rationale"] == rationale
                    and existing["parent_review_id"] == parent_review_id
                )
                if not same:
                    raise ValueError(f"Durable session {session_id} already owns another proposal")
                return existing

        snapshot = self.allocation.proposal_snapshot(task_id, employee_id)
        snapshot_json = self.allocation.canonical_json(snapshot)
        snapshot_hash = hashlib.sha256(snapshot_json.encode()).hexdigest()
        revision = 0
        with self.allocation.connect() as connection:
            if parent_review_id:
                parent = connection.execute(
                    "SELECT * FROM allocation_reviews WHERE review_id = ?", (parent_review_id,)
                ).fetchone()
                if parent is None:
                    raise ValueError(f"Unknown parent review: {parent_review_id}")
                if parent["task_id"] != task_id:
                    raise ValueError("a revised review must target the same task")
                if parent["status"] != "rejected" or not parent["replan_requested"]:
                    raise ValueError("the parent review did not request replanning")
                if int(parent["revision"]) >= 1:
                    raise ValueError("only one revised recommendation is allowed")
                if parent["proposed_employee_id"] == employee_id:
                    raise ValueError("a revised recommendation must propose a different employee")
                revision = int(parent["revision"]) + 1
            review_id = str(uuid4())
            connection.execute(
                """
                INSERT INTO allocation_reviews(
                    review_id, parent_review_id, revision, session_id, tool_use_id,
                    task_id, proposed_employee_id, employee_name, rationale, status,
                    proposal_sha256, proposal_snapshot_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (
                    review_id,
                    parent_review_id,
                    revision,
                    session_id,
                    tool_use_id,
                    task_id,
                    employee_id,
                    snapshot["candidate"]["employee_name"],
                    rationale.strip(),
                    snapshot_hash,
                    snapshot_json,
                    self._now(),
                ),
            )
        return self.get_review(review_id)

    def bind_interrupt(self, review_id: str, interrupt_id: str) -> dict[str, Any]:
        if not interrupt_id.strip():
            raise ValueError("interrupt_id is required")
        with self.allocation.connect() as connection:
            row = connection.execute(
                "SELECT session_id, interrupt_id FROM allocation_reviews WHERE review_id = ?",
                (review_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown allocation review: {review_id}")
            if row["session_id"] is None:
                raise ValueError("only a durable-session review can bind an interrupt")
            if row["interrupt_id"] not in {None, interrupt_id}:
                raise ValueError(f"Review {review_id} is already bound to another interrupt")
            connection.execute(
                "UPDATE allocation_reviews SET interrupt_id = ? WHERE review_id = ?",
                (interrupt_id, review_id),
            )
        return self.get_review(review_id)

    def attach_slack_receipt(
        self, review_id: str, *, channel_id: str, message_ts: str
    ) -> dict[str, Any]:
        with self.allocation.connect() as connection:
            updated = connection.execute(
                """
                UPDATE allocation_reviews SET slack_channel_id = ?, slack_message_ts = ?
                WHERE review_id = ? AND status = 'pending'
                """,
                (channel_id, message_ts, review_id),
            ).rowcount
        if updated != 1:
            raise ValueError(f"Review {review_id} is not pending")
        return self.get_review(review_id)

    def decide(
        self,
        review_id: str,
        *,
        reviewer_user_id: str,
        expected_reviewer_user_id: str,
        decision: str,
        feedback: str = "",
        replan_requested: bool = False,
    ) -> dict[str, Any]:
        if reviewer_user_id != expected_reviewer_user_id:
            return {"status": "denied", "reason": "unexpected_reviewer", "review_id": review_id}
        if decision not in {"approve", "reject"}:
            raise ValueError("decision must be approve or reject")
        if decision == "reject" and not feedback.strip():
            raise ValueError("rejection feedback is required")
        with self.allocation.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM allocation_reviews WHERE review_id = ?", (review_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown allocation review: {review_id}")
            if row["status"] == "executed":
                return {"status": "already_executed", "review_id": review_id}
            target = "approved" if decision == "approve" else "rejected"
            if row["status"] == target:
                return self._review(row)
            if row["status"] != "pending":
                return {
                    "status": "conflict",
                    "current_status": row["status"],
                    "review_id": review_id,
                }
            allowed = bool(decision == "reject" and replan_requested and int(row["revision"]) < 1)
            connection.execute(
                """
                UPDATE allocation_reviews
                SET status = ?, reviewer_user_id = ?, feedback = ?, replan_requested = ?, decided_at = ?
                WHERE review_id = ?
                """,
                (
                    target,
                    reviewer_user_id,
                    feedback.strip() or None,
                    int(allowed),
                    self._now(),
                    review_id,
                ),
            )
        return self.get_review(review_id)

    def expire(self, review_id: str, reason: str) -> dict[str, Any]:
        with self.allocation.connect() as connection:
            connection.execute(
                """
                UPDATE allocation_reviews SET status = 'expired', feedback = ?, decided_at = ?
                WHERE review_id = ? AND status = 'pending'
                """,
                (reason, self._now(), review_id),
            )
        return self.get_review(review_id)

    def execute(self, review_id: str) -> dict[str, Any]:
        with self.allocation.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM allocation_reviews WHERE review_id = ?", (review_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"Unknown allocation review: {review_id}")
            if row["status"] == "executed":
                return {
                    "status": "already_executed",
                    "review_id": review_id,
                    "task_id": row["task_id"],
                    "employee_id": row["proposed_employee_id"],
                }
            if row["status"] != "approved":
                return {
                    "status": "conflict",
                    "current_status": row["status"],
                    "review_id": review_id,
                }
            try:
                current = self.allocation.proposal_snapshot(
                    row["task_id"], row["proposed_employee_id"]
                )
                current_hash = hashlib.sha256(
                    self.allocation.canonical_json(current).encode()
                ).hexdigest()
            except ValueError as error:
                current_hash = ""
                reason = str(error)
            else:
                reason = "task, skill, availability, or workload evidence changed"
            if current_hash != row["proposal_sha256"]:
                connection.execute(
                    "UPDATE allocation_reviews SET status = 'stale', feedback = ? WHERE review_id = ?",
                    (reason, review_id),
                )
                return {"status": "stale", "reason": reason, "review_id": review_id}
            updated = connection.execute(
                """
                UPDATE tasks SET assignee_id = ?, status = 'assigned'
                WHERE task_id = ? AND assignee_id IS NULL AND status = 'unassigned'
                """,
                (row["proposed_employee_id"], row["task_id"]),
            ).rowcount
            if updated != 1:
                connection.execute(
                    "UPDATE allocation_reviews SET status = 'stale', feedback = ? WHERE review_id = ?",
                    ("task is no longer unassigned", review_id),
                )
                return {
                    "status": "stale",
                    "reason": "task is no longer unassigned",
                    "review_id": review_id,
                }
            connection.execute(
                "UPDATE allocation_reviews SET status = 'executed', executed_at = ? WHERE review_id = ?",
                (self._now(), review_id),
            )
            connection.execute(
                """
                INSERT INTO task_events(event_type, task_id, employee_id, review_id)
                VALUES ('task_assigned', ?, ?, ?)
                """,
                (row["task_id"], row["proposed_employee_id"], review_id),
            )
        return {
            "status": "executed",
            "review_id": review_id,
            "task_id": row["task_id"],
            "employee_id": row["proposed_employee_id"],
            "employee_name": row["employee_name"],
        }
