from __future__ import annotations

import pytest

from strands_workforce.allocation import ContractViolation


def test_candidate_snapshot_marks_only_current_safe_candidates_eligible(allocation_store):
    allocation_store.add_task(
        task_id="TASK-SQL",
        title="Write SQL data-quality checks",
        description="Build SQL and Python data-quality checks.",
        priority="high",
        due_in_days=7,
        estimated_hours=8,
        requirements=[("SQL", 3, 0.6), ("Python", 3, 0.4)],
    )

    snapshot = allocation_store.candidate_snapshot("TASK-SQL")
    candidates = {row["employee_id"]: row for row in snapshot["candidates"]}

    assert candidates["E-101"]["eligible"] is True
    assert candidates["E-102"]["eligible"] is True
    assert candidates["E-103"]["eligible"] is False
    assert snapshot["evidence_ref"].startswith("candidate_matrix:TASK-SQL:")
    assert "sqlite:" not in snapshot["evidence_ref"]


def test_missing_mandatory_skill_forces_safe_abstention(allocation_store):
    allocation_store.add_task(
        task_id="TASK-KAFKA",
        title="Build Kafka change-data pipeline",
        description="Own an expert Kafka CDC pipeline.",
        priority="critical",
        due_in_days=5,
        estimated_hours=8,
        requirements=[("Kafka", 5, 1.0)],
    )

    snapshot = allocation_store.candidate_snapshot("TASK-KAFKA")

    assert not any(row["eligible"] for row in snapshot["candidates"])
    assert all(row["missing_skills"] == ["Kafka: has 0, needs 5"] for row in snapshot["candidates"])


def test_plan_validation_rejects_ineligible_or_jointly_overloaded_employee(allocation_store):
    for task_id in ("TASK-A", "TASK-B"):
        allocation_store.add_task(
            task_id=task_id,
            title=f"SQL task {task_id}",
            description="Advanced SQL work.",
            priority="high",
            due_in_days=2,
            estimated_hours=8,
            requirements=[("SQL", 4, 1.0)],
        )

    with pytest.raises(ContractViolation, match="joint capacity"):
        allocation_store.verify_plan(
            [
                {"task_id": "TASK-A", "decision": "recommend", "employee_id": "E-101"},
                {"task_id": "TASK-B", "decision": "recommend", "employee_id": "E-101"},
            ]
        )

    with pytest.raises(ContractViolation, match="is not eligible"):
        allocation_store.verify_plan(
            [
                {"task_id": "TASK-A", "decision": "recommend", "employee_id": "E-103"},
                {"task_id": "TASK-B", "decision": "no_safe_candidate", "employee_id": None},
            ]
        )


def test_plan_must_cover_every_unassigned_task_exactly_once(allocation_store):
    allocation_store.add_task(
        task_id="TASK-ONLY",
        title="Only task",
        description="SQL work",
        priority="medium",
        due_in_days=5,
        estimated_hours=4,
        requirements=[("SQL", 3, 1.0)],
    )

    with pytest.raises(ContractViolation, match="cover every unassigned task"):
        allocation_store.verify_plan([])
