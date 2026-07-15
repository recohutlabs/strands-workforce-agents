from __future__ import annotations

import sqlite3

import pytest

from strands_workforce.skill_development import (
    AWS_COST_TASK_ID,
    ContractViolation,
    SkillDevelopmentStore,
)


PASSING_SQL = """
WITH monthly AS (
    SELECT
        service,
        SUM(CASE WHEN month = '2026-06' THEN amount ELSE 0 END) AS june,
        SUM(CASE WHEN month = '2026-07' THEN amount ELSE 0 END) AS july
    FROM aws_costs
    GROUP BY service
)
SELECT
    service,
    ROUND((july - june) * 100.0 / june, 1) AS growth_pct
FROM monthly
WHERE july >= june * 1.2
ORDER BY service
"""


@pytest.fixture
def store(tmp_path):
    result = SkillDevelopmentStore(tmp_path / "skill-development.db")
    result.reset_demo()
    return result


def _publish_aws_cost_profile(store: SkillDevelopmentStore) -> None:
    store.publish_task_profile(
        AWS_COST_TASK_ID,
        [
            {"skill_id": "SK-AWS", "required_level": 5, "weight": 0.6},
            {"skill_id": "SK-SQL", "required_level": 4, "weight": 0.4},
        ],
    )


def _reach_assessment(store: SkillDevelopmentStore) -> tuple[str, str]:
    _publish_aws_cost_profile(store)
    store.record_allocation_decision(
        AWS_COST_TASK_ID,
        decision="no_safe_candidate",
        employee_id=None,
        rationale="No employee currently satisfies both required levels.",
    )
    assignment = store.assign_course(
        employee_id="E-102",
        course_id="COURSE-SQL-4",
        task_id=AWS_COST_TASK_ID,
        rationale="Neha is one SQL level short and already has the required AWS level.",
    )
    store.mark_course_completed(assignment["assignment_id"], employee_id="E-102")
    assessment = store.create_assessment(assignment["assignment_id"])
    return assignment["assignment_id"], assessment["assessment_id"]


def test_seeded_business_state_forces_a_safe_abstention(store: SkillDevelopmentStore) -> None:
    employees = store.list_employees()
    assert [(row["full_name"], row["role"]) for row in employees] == [
        ("Rohan Mehta", "Data Engineer"),
        ("Neha Kapoor", "Data Engineer"),
        ("Aisha Verma", "Manager"),
    ]
    matrix = {
        (row["employee_id"], row["skill_id"]): row["proficiency"]
        for row in store.read_employee_skill_matrix()
    }
    assert {
        skill: matrix[("E-101", skill)] for skill in ("SK-PY", "SK-SQL", "SK-AWS", "SK-DM")
    } == {
        "SK-PY": 5,
        "SK-SQL": 5,
        "SK-AWS": 3,
        "SK-DM": 1,
    }
    assert {
        skill: matrix[("E-102", skill)] for skill in ("SK-PY", "SK-SQL", "SK-AWS", "SK-DM")
    } == {
        "SK-PY": 3,
        "SK-SQL": 3,
        "SK-AWS": 5,
        "SK-DM": 1,
    }
    assert matrix[("E-103", "SK-DM")] == 3

    assert store.list_tasks_pending_skill_profile() == [
        {
            "task_id": AWS_COST_TASK_ID,
            "title": "Investigate AWS cost anomalies",
            "description": (
                "Investigate abnormal AWS service-cost growth with expert AWS judgment "
                "and advanced, audit-ready SQL."
            ),
            "estimated_hours": 6.0,
            "profile_status": "pending",
        }
    ]
    assert store.read_task_skill_matrix(AWS_COST_TASK_ID) == []
    with pytest.raises(ContractViolation, match="no published skill profile"):
        store.candidate_snapshot(AWS_COST_TASK_ID)

    assert {row["skill_id"] for row in store.list_skill_catalog()} == {
        "SK-PY",
        "SK-SQL",
        "SK-AWS",
        "SK-DM",
    }
    task_context = store.get_task_context(AWS_COST_TASK_ID)
    assert task_context["profile_status"] == "pending"
    _publish_aws_cost_profile(store)

    requirements = store.read_task_skill_matrix(AWS_COST_TASK_ID)
    assert {(row["skill_id"], row["required_level"]) for row in requirements} == {
        ("SK-AWS", 5),
        ("SK-SQL", 4),
    }

    candidates = store.candidate_snapshot(AWS_COST_TASK_ID)
    assert not any(row["eligible"] for row in candidates)
    neha = next(row for row in candidates if row["employee_id"] == "E-102")
    assert neha["skill_gaps"] == [{"skill_id": "SK-SQL", "current_level": 3, "required_level": 4}]

    with pytest.raises(ContractViolation, match="not eligible"):
        store.record_allocation_decision(
            AWS_COST_TASK_ID,
            decision="recommend",
            employee_id="E-102",
            rationale="Close enough",
        )

    abstention = store.record_allocation_decision(
        AWS_COST_TASK_ID,
        decision="no_safe_candidate",
        employee_id=None,
        rationale="Nobody currently meets every skill requirement.",
    )
    assert abstention["decision"] == "no_safe_candidate"


def test_passed_assessment_closes_the_loop_exactly_once(store: SkillDevelopmentStore) -> None:
    _, assessment_id = _reach_assessment(store)
    assessment = store.get_assessment(assessment_id)
    assert "AWS cost" in assessment["prompt"]
    assert "aws_costs(service, month, amount)" in assessment["prompt"]

    submission = store.record_learner_submission(
        assessment_id,
        employee_id="E-102",
        answer=PASSING_SQL,
    )
    assert store.list_pending_skill_updates() == []

    first_grade = store.grade_submission(submission["submission_id"])
    replayed_grade = store.grade_submission(submission["submission_id"])
    assert first_grade["passed"] is True
    assert replayed_grade["status"] == "existing"
    assert replayed_grade["attempt_id"] == first_grade["attempt_id"]
    assert replayed_grade["evidence_id"] == first_grade["evidence_id"]

    assessment_evidence = [
        row for row in store.list_verified_skill_evidence() if row["source_type"] == "assessment"
    ]
    assert len(assessment_evidence) == 1
    assert assessment_evidence[0]["source_ref"] == submission["submission_id"]

    updates = store.list_pending_skill_updates()
    assert [
        (row["employee_id"], row["skill_id"], row["demonstrated_level"]) for row in updates
    ] == [("E-102", "SK-SQL", 4)]
    published = store.publish_evidence_to_matrix(first_grade["evidence_id"])
    assert published["proficiency"] == 4

    fresh_candidates = store.candidate_snapshot(AWS_COST_TASK_ID)
    neha = next(row for row in fresh_candidates if row["employee_id"] == "E-102")
    assert neha["eligible"] is True
    recommendation = store.record_allocation_decision(
        AWS_COST_TASK_ID,
        decision="recommend",
        employee_id="E-102",
        rationale="Fresh matrix state proves AWS 5 and SQL 4.",
    )
    assert recommendation["employee_id"] == "E-102"
    assert recommendation["iteration"] == 2


def test_fresh_store_discovers_submission_ready_for_grading(
    store: SkillDevelopmentStore,
) -> None:
    _, assessment_id = _reach_assessment(store)
    submission = store.record_learner_submission(
        assessment_id,
        employee_id="E-102",
        answer=PASSING_SQL,
    )

    fresh_store = SkillDevelopmentStore(store.db_path)

    assert fresh_store.list_submissions_ready_for_grading() == [
        {
            "submission_id": submission["submission_id"],
            "assessment_id": assessment_id,
            "employee_id": "E-102",
            "submission_version": 1,
            "skill_id": "SK-SQL",
            "target_level": 4,
            "assessment_status": "pending",
            "submitted_at": fresh_store.get_submission(submission["submission_id"])["submitted_at"],
        }
    ]

    fresh_store.grade_submission(submission["submission_id"])
    assert fresh_store.list_submissions_ready_for_grading() == []


def test_failed_submission_is_immutable_auditable_and_creates_no_evidence(
    store: SkillDevelopmentStore,
) -> None:
    _, assessment_id = _reach_assessment(store)
    failed_submission = store.record_learner_submission(
        assessment_id,
        employee_id="E-102",
        answer="SELECT service, 0.0 AS growth_pct FROM aws_costs GROUP BY service ORDER BY service",
    )
    with pytest.raises(ContractViolation, match="must be graded before a new version"):
        store.record_learner_submission(
            assessment_id,
            employee_id="E-102",
            answer=PASSING_SQL,
        )
    failed_grade = store.grade_submission(failed_submission["submission_id"])

    assert failed_grade["passed"] is False
    attempts = store.list_assessment_attempts(assessment_id)
    assert len(attempts) == 1
    assert attempts[0]["submission_id"] == failed_submission["submission_id"]
    assert attempts[0]["submission_version"] == 1
    assert attempts[0]["evidence_id"] is None
    assert [
        row for row in store.list_verified_skill_evidence() if row["source_type"] == "assessment"
    ] == []
    assert store.list_pending_skill_updates() == []

    with sqlite3.connect(store.db_path) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute(
                "UPDATE assessment_submissions SET answer = ? WHERE submission_id = ?",
                (PASSING_SQL, failed_submission["submission_id"]),
            )

    corrected = store.record_learner_submission(
        assessment_id,
        employee_id="E-102",
        answer=PASSING_SQL,
    )
    assert corrected["submission_version"] == 2
    assert corrected["submission_id"] != failed_submission["submission_id"]
    assert (
        store.get_submission(failed_submission["submission_id"])["answer"]
        .strip()
        .startswith("SELECT service, 0.0")
    )
    assert store.grade_submission(corrected["submission_id"])["passed"] is True


def test_host_enforces_course_and_submission_ownership(store: SkillDevelopmentStore) -> None:
    _publish_aws_cost_profile(store)
    store.record_allocation_decision(
        AWS_COST_TASK_ID,
        decision="no_safe_candidate",
        employee_id=None,
        rationale="No safe candidate.",
    )
    assignment = store.assign_course(
        employee_id="E-102",
        course_id="COURSE-SQL-4",
        task_id=AWS_COST_TASK_ID,
        rationale="Close Neha's one-level SQL gap.",
    )

    with pytest.raises(ContractViolation, match="belongs to E-102"):
        store.mark_course_completed(assignment["assignment_id"], employee_id="E-101")

    store.mark_course_completed(assignment["assignment_id"], employee_id="E-102")
    assessment_id = store.create_assessment(assignment["assignment_id"])["assessment_id"]
    with pytest.raises(ContractViolation, match="belongs to E-102"):
        store.record_learner_submission(
            assessment_id,
            employee_id="E-101",
            answer=PASSING_SQL,
        )


def test_read_only_sql_gate_records_rejection_without_evidence(
    store: SkillDevelopmentStore,
) -> None:
    _, assessment_id = _reach_assessment(store)
    submission = store.record_learner_submission(
        assessment_id,
        employee_id="E-102",
        answer="DROP TABLE aws_costs",
    )
    result = store.grade_submission(submission["submission_id"])

    assert result["passed"] is False
    assert "read-only SELECT" in result["details"]
    assert store.list_assessment_attempts(assessment_id)[0]["evidence_id"] is None


def test_task_profile_publication_is_validated_and_one_way(store: SkillDevelopmentStore) -> None:
    with pytest.raises(ContractViolation, match="catalogued skill"):
        store.publish_task_profile(
            AWS_COST_TASK_ID,
            [{"skill_id": "SK-NOPE", "required_level": 4, "weight": 1.0}],
        )
    with pytest.raises(ContractViolation, match="sum to 1.0"):
        store.publish_task_profile(
            AWS_COST_TASK_ID,
            [
                {"skill_id": "SK-AWS", "required_level": 5, "weight": 0.6},
                {"skill_id": "SK-SQL", "required_level": 4, "weight": 0.3},
            ],
        )
    with pytest.raises(ContractViolation, match="duplicate skill"):
        store.publish_task_profile(
            AWS_COST_TASK_ID,
            [
                {"skill_id": "SK-AWS", "required_level": 5, "weight": 0.5},
                {"skill_id": "SK-AWS", "required_level": 4, "weight": 0.5},
            ],
        )

    _publish_aws_cost_profile(store)
    assert store.get_task_context(AWS_COST_TASK_ID)["profile_status"] == "published"
    assert store.list_tasks_pending_skill_profile() == []
    with pytest.raises(ContractViolation, match="already published"):
        _publish_aws_cost_profile(store)
