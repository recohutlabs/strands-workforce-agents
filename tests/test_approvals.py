from __future__ import annotations

import json

from strands_workforce.approvals import ApprovalStore


def _add_sql_task(store):
    store.add_task(
        task_id="TASK-REVIEW",
        title="Review SQL warehouse controls",
        description="Review advanced SQL controls.",
        priority="high",
        due_in_days=7,
        estimated_hours=8,
        requirements=[("SQL", 3, 1.0)],
    )


def test_exact_approval_executes_once_and_emits_one_event(allocation_store):
    _add_sql_task(allocation_store)
    approvals = ApprovalStore(allocation_store)
    review = approvals.create_review("TASK-REVIEW", "E-101", "Best eligible fit")
    approvals.decide(
        review["review_id"],
        reviewer_user_id="U-APPROVER",
        expected_reviewer_user_id="U-APPROVER",
        decision="approve",
    )

    first = approvals.execute(review["review_id"])
    second = approvals.execute(review["review_id"])

    assert first["status"] == "executed"
    assert second["status"] == "already_executed"
    assert allocation_store.get_task("TASK-REVIEW")["assignee_id"] == "E-101"
    assert allocation_store.list_events("TASK-REVIEW") == [
        {
            "event_type": "task_assigned",
            "task_id": "TASK-REVIEW",
            "employee_id": "E-101",
            "review_id": review["review_id"],
        }
    ]


def test_rejection_and_unauthorized_reviewer_never_execute(allocation_store):
    _add_sql_task(allocation_store)
    approvals = ApprovalStore(allocation_store)
    review = approvals.create_review("TASK-REVIEW", "E-101", "Best eligible fit")

    denied = approvals.decide(
        review["review_id"],
        reviewer_user_id="U-OTHER",
        expected_reviewer_user_id="U-APPROVER",
        decision="approve",
    )
    assert denied["status"] == "denied"
    assert approvals.execute(review["review_id"])["status"] == "conflict"

    rejected = approvals.decide(
        review["review_id"],
        reviewer_user_id="U-APPROVER",
        expected_reviewer_user_id="U-APPROVER",
        decision="reject",
        feedback="Use someone with lower current workload.",
        replan_requested=True,
    )
    assert rejected["status"] == "rejected"
    assert rejected["replan_allowed"] is True
    assert allocation_store.get_task("TASK-REVIEW")["assignee_id"] is None


def test_only_one_replan_and_it_must_change_employee(allocation_store):
    _add_sql_task(allocation_store)
    approvals = ApprovalStore(allocation_store)
    first = approvals.create_review("TASK-REVIEW", "E-101", "First proposal")
    approvals.decide(
        first["review_id"],
        reviewer_user_id="U-APPROVER",
        expected_reviewer_user_id="U-APPROVER",
        decision="reject",
        feedback="Try another eligible person.",
        replan_requested=True,
    )

    import pytest

    with pytest.raises(ValueError, match="different employee"):
        approvals.create_review(
            "TASK-REVIEW", "E-101", "Same person", parent_review_id=first["review_id"]
        )

    second = approvals.create_review(
        "TASK-REVIEW", "E-102", "Second proposal", parent_review_id=first["review_id"]
    )
    approvals.decide(
        second["review_id"],
        reviewer_user_id="U-APPROVER",
        expected_reviewer_user_id="U-APPROVER",
        decision="reject",
        feedback="Close the task.",
        replan_requested=True,
    )
    assert approvals.get_review(second["review_id"])["replan_allowed"] is False


def test_changed_business_state_makes_approval_stale(allocation_store):
    _add_sql_task(allocation_store)
    approvals = ApprovalStore(allocation_store)
    review = approvals.create_review("TASK-REVIEW", "E-101", "Best eligible fit")
    approvals.decide(
        review["review_id"],
        reviewer_user_id="U-APPROVER",
        expected_reviewer_user_id="U-APPROVER",
        decision="approve",
    )
    allocation_store.set_task_estimate("TASK-REVIEW", 40)

    result = approvals.execute(review["review_id"])

    assert result["status"] == "stale"
    assert allocation_store.get_task("TASK-REVIEW")["assignee_id"] is None


def test_weight_only_requirement_change_makes_approval_stale(allocation_store):
    allocation_store.add_task(
        task_id="TASK-WEIGHTED",
        title="Review data controls",
        description="Review Python and SQL controls.",
        priority="high",
        due_in_days=7,
        estimated_hours=8,
        requirements=[("Python", 3, 0.7), ("SQL", 3, 0.3)],
    )
    approvals = ApprovalStore(allocation_store)
    review = approvals.create_review("TASK-WEIGHTED", "E-101", "Best eligible fit")
    with allocation_store.connect() as connection:
        stored = connection.execute(
            "SELECT proposal_snapshot_json FROM allocation_reviews WHERE review_id = ?",
            (review["review_id"],),
        ).fetchone()
    assert json.loads(stored["proposal_snapshot_json"])["requirements"] == [
        {"skill_name": "Python", "required_level": 3, "weight": 0.7},
        {"skill_name": "SQL", "required_level": 3, "weight": 0.3},
    ]
    approvals.decide(
        review["review_id"],
        reviewer_user_id="U-APPROVER",
        expected_reviewer_user_id="U-APPROVER",
        decision="approve",
    )

    # The candidate remains equally eligible and has the same rounded fit score;
    # only the business-owned weighting changed after the exact proposal was approved.
    with allocation_store.connect() as connection:
        connection.execute(
            "UPDATE task_skills SET weight = 0.6 WHERE task_id = ? AND skill_name = 'Python'",
            ("TASK-WEIGHTED",),
        )
        connection.execute(
            "UPDATE task_skills SET weight = 0.4 WHERE task_id = ? AND skill_name = 'SQL'",
            ("TASK-WEIGHTED",),
        )

    result = approvals.execute(review["review_id"])

    assert result["status"] == "stale"
    assert allocation_store.get_task("TASK-WEIGHTED")["assignee_id"] is None


def test_durable_review_is_unique_per_session_and_interrupt_binding_is_immutable(allocation_store):
    _add_sql_task(allocation_store)
    approvals = ApprovalStore(allocation_store)
    first = approvals.create_review(
        "TASK-REVIEW", "E-101", "Best eligible fit", session_id="session-1", tool_use_id="tool-1"
    )
    replay = approvals.create_review(
        "TASK-REVIEW", "E-101", "Best eligible fit", session_id="session-1", tool_use_id="tool-1"
    )
    assert replay["review_id"] == first["review_id"]

    approvals.bind_interrupt(first["review_id"], "interrupt-1")

    import pytest

    with pytest.raises(ValueError, match="another interrupt"):
        approvals.bind_interrupt(first["review_id"], "interrupt-2")
