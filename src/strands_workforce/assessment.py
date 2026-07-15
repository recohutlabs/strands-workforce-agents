"""Host-owned assessment, immutable submission, grading, and attempt contracts."""

from __future__ import annotations

import json
import random
import re
import sqlite3
from typing import Any

from .skills import ContractViolation


ASSESSMENT_DROP_SQL = """
DROP TRIGGER IF EXISTS assessment_submissions_no_update;
DROP TRIGGER IF EXISTS assessment_submissions_no_delete;
DROP TABLE IF EXISTS assessment_attempts;
DROP TABLE IF EXISTS assessment_submissions;
DROP TABLE IF EXISTS assessments;
"""

ASSESSMENT_SCHEMA_SQL = """
CREATE TABLE assessments (
    assessment_id TEXT PRIMARY KEY,
    assignment_id TEXT NOT NULL UNIQUE REFERENCES course_assignments(assignment_id),
    skill_id TEXT NOT NULL REFERENCES skills(skill_id),
    target_level INTEGER NOT NULL CHECK (target_level BETWEEN 1 AND 5),
    prompt TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'failed', 'passed')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE assessment_submissions (
    submission_id TEXT PRIMARY KEY,
    assessment_id TEXT NOT NULL REFERENCES assessments(assessment_id),
    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
    submission_version INTEGER NOT NULL CHECK (submission_version > 0),
    answer TEXT NOT NULL,
    submitted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (assessment_id, submission_version)
);
CREATE TRIGGER assessment_submissions_no_update
BEFORE UPDATE ON assessment_submissions
BEGIN
    SELECT RAISE(ABORT, 'assessment submissions are immutable');
END;
CREATE TRIGGER assessment_submissions_no_delete
BEFORE DELETE ON assessment_submissions
BEGIN
    SELECT RAISE(ABORT, 'assessment submissions are immutable');
END;
CREATE TABLE assessment_attempts (
    attempt_id TEXT PRIMARY KEY,
    submission_id TEXT NOT NULL UNIQUE REFERENCES assessment_submissions(submission_id),
    passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
    score REAL NOT NULL CHECK (score BETWEEN 0 AND 1),
    details_json TEXT NOT NULL,
    evidence_id TEXT REFERENCES employee_skill_evidence(evidence_id),
    evaluated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

_BASELINE_ASSESSMENT_FIXTURE = [
    ("EC2", "2026-06", 100.0),
    ("EC2", "2026-07", 135.0),
    ("S3", "2026-06", 100.0),
    ("S3", "2026-07", 115.0),
    ("Redshift", "2026-06", 200.0),
    ("Redshift", "2026-07", 260.0),
]
_BASELINE_EXPECTED_ROWS = [("EC2", 35.0), ("Redshift", 30.0)]
_GENERATED_FIXTURE_SEEDS = (41_237, 98_311)
_GENERATED_SERVICES = ("Athena", "CloudFront", "DynamoDB", "Lambda", "RDS", "SageMaker")
_FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|attach|detach|pragma|vacuum|replace|create)\b",
    flags=re.IGNORECASE,
)


def _generated_assessment_fixture(
    seed: int,
) -> tuple[list[tuple[str, str, float]], list[tuple[str, float]]]:
    """Build a reproducible fixture that is withheld from the learner prompt.

    Multiple generated cases make the assessment check the query's behaviour,
    not whether its output happens to match one published example dataset.
    """

    generator = random.Random(seed)
    services = generator.sample(_GENERATED_SERVICES, 4)
    june_totals = generator.sample((100.0, 200.0, 300.0, 400.0), 4)
    growth_rates = [10.0, 15.0, 20.0, 35.0]
    generator.shuffle(growth_rates)

    rows: list[tuple[str, str, float]] = []
    expected: list[tuple[str, float]] = []
    for service, june_total, growth_pct in zip(services, june_totals, growth_rates, strict=True):
        july_total = june_total * (1 + growth_pct / 100)
        # Split each month across two rows so a query must aggregate the source data.
        rows.extend(
            [
                (service, "2026-05", june_total * 0.25),
                (service, "2026-06", june_total * 0.4),
                (service, "2026-06", june_total * 0.6),
                (service, "2026-07", july_total * 0.25),
                (service, "2026-07", july_total * 0.75),
            ]
        )
        if growth_pct >= 20:
            expected.append((service, growth_pct))

    return rows, sorted(expected)


class AssessmentOperations:
    """Assessment methods mixed into the public store facade."""

    def create_assessment(self, assignment_id: str) -> dict[str, Any]:
        """Create the host-defined SQL assessment for a completed course assignment."""

        with self._connect() as connection:
            assignment = connection.execute(
                """SELECT a.*, c.skill_id, c.target_level, t.title AS task_title
                   FROM course_assignments a
                   JOIN courses c USING (course_id)
                   JOIN tasks t USING (task_id)
                   WHERE a.assignment_id = ?""",
                (assignment_id,),
            ).fetchone()
            if assignment is None:
                raise ContractViolation(f"unknown course assignment: {assignment_id}")
            if assignment["status"] != "completed":
                raise ContractViolation("course must be completed before assessment")
            existing = connection.execute(
                "SELECT assessment_id, prompt FROM assessments WHERE assignment_id = ?",
                (assignment_id,),
            ).fetchone()
            if existing is not None:
                return {
                    "status": "existing",
                    "assessment_id": existing["assessment_id"],
                    "prompt": existing["prompt"],
                }
            if assignment["skill_id"] != "SK-SQL" or int(assignment["target_level"]) != 4:
                raise ContractViolation("this demo implements only the SQL level-4 assessment")
            number = int(connection.execute("SELECT COUNT(*) FROM assessments").fetchone()[0]) + 1
            assessment_id = f"ASMT-{number:03d}"
            prompt = (
                f"For the task '{assignment['task_title']}', query "
                "aws_costs(service, month, amount). Compare 2026-06 with 2026-07 and return only "
                "services whose spend grew by at least 20%. Return service and growth_pct rounded "
                "to one decimal, ordered by service."
            )
            connection.execute(
                """INSERT INTO assessments
                   (assessment_id, assignment_id, skill_id, target_level, prompt)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    assessment_id,
                    assignment_id,
                    assignment["skill_id"],
                    assignment["target_level"],
                    prompt,
                ),
            )
        return {"status": "created", "assessment_id": assessment_id, "prompt": prompt}

    def get_assessment(self, assessment_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT a.*, ca.employee_id, ca.task_id
                   FROM assessments a JOIN course_assignments ca USING (assignment_id)
                   WHERE a.assessment_id = ?""",
                (assessment_id,),
            ).fetchone()
        if row is None:
            raise ContractViolation(f"unknown assessment: {assessment_id}")
        return dict(row)

    def record_learner_submission(
        self,
        assessment_id: str,
        *,
        employee_id: str,
        answer: str,
    ) -> dict[str, Any]:
        """Append an immutable employee-originated answer with a host-derived version."""

        if not answer.strip():
            raise ContractViolation("learner submission cannot be empty")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            assessment = connection.execute(
                """SELECT a.status, ca.employee_id
                   FROM assessments a JOIN course_assignments ca USING (assignment_id)
                   WHERE a.assessment_id = ?""",
                (assessment_id,),
            ).fetchone()
            if assessment is None:
                raise ContractViolation(f"unknown assessment: {assessment_id}")
            if assessment["employee_id"] != employee_id:
                raise ContractViolation(
                    f"assessment belongs to {assessment['employee_id']}, not {employee_id}"
                )
            if assessment["status"] == "passed":
                raise ContractViolation("assessment has already passed")
            awaiting_grade = connection.execute(
                """SELECT s.submission_id
                   FROM assessment_submissions s
                   LEFT JOIN assessment_attempts at USING (submission_id)
                   WHERE s.assessment_id = ? AND at.attempt_id IS NULL""",
                (assessment_id,),
            ).fetchone()
            if awaiting_grade is not None:
                raise ContractViolation(
                    f"submission {awaiting_grade['submission_id']} must be graded before a new version"
                )
            version = (
                int(
                    connection.execute(
                        """SELECT COALESCE(MAX(submission_version), 0)
                       FROM assessment_submissions WHERE assessment_id = ?""",
                        (assessment_id,),
                    ).fetchone()[0]
                )
                + 1
            )
            submission_id = f"SUB-{assessment_id}-V{version:03d}"
            connection.execute(
                """INSERT INTO assessment_submissions
                   (submission_id, assessment_id, employee_id, submission_version, answer)
                   VALUES (?, ?, ?, ?, ?)""",
                (submission_id, assessment_id, employee_id, version, answer),
            )
        return {
            "status": "submitted",
            "submission_id": submission_id,
            "assessment_id": assessment_id,
            "employee_id": employee_id,
            "submission_version": version,
        }

    def get_submission(self, submission_id: str) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM assessment_submissions WHERE submission_id = ?",
                (submission_id,),
            ).fetchone()
        if row is None:
            raise ContractViolation(f"unknown learner submission: {submission_id}")
        return dict(row)

    def list_submissions_ready_for_grading(
        self, assessment_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Read persisted learner submissions that do not yet have a grading attempt."""

        query = """SELECT s.submission_id, s.assessment_id, s.employee_id,
                          s.submission_version, a.skill_id, a.target_level,
                          a.status AS assessment_status, s.submitted_at
                   FROM assessment_submissions s
                   JOIN assessments a USING (assessment_id)
                   LEFT JOIN assessment_attempts at USING (submission_id)
                   WHERE at.attempt_id IS NULL"""
        params: tuple[Any, ...] = ()
        if assessment_id is not None:
            query += " AND s.assessment_id = ?"
            params = (assessment_id,)
        query += " ORDER BY s.assessment_id, s.submission_version"
        with self._connect() as connection:
            return self._rows(connection.execute(query, params))

    @staticmethod
    def _evaluate_sql(answer: str) -> dict[str, Any]:
        normalized = answer.strip()
        if not normalized.lower().startswith(("select ", "with ")) or _FORBIDDEN_SQL.search(
            normalized
        ):
            return {
                "passed": False,
                "score": 0.0,
                "details": "Only a read-only SELECT or WITH query is accepted.",
            }

        fixture_cases = [
            (_BASELINE_ASSESSMENT_FIXTURE, _BASELINE_EXPECTED_ROWS),
            *[_generated_assessment_fixture(seed) for seed in _GENERATED_FIXTURE_SEEDS],
        ]
        baseline_columns: list[str] = []
        baseline_actual: list[tuple[str, float]] = []
        passed_cases = 0
        for case_number, (fixture_rows, expected_rows) in enumerate(fixture_cases, start=1):
            fixture = sqlite3.connect(":memory:")
            try:
                fixture.execute(
                    "CREATE TABLE aws_costs("
                    "service TEXT NOT NULL, month TEXT NOT NULL, amount REAL NOT NULL)"
                )
                fixture.executemany("INSERT INTO aws_costs VALUES (?, ?, ?)", fixture_rows)
                fixture.execute("PRAGMA query_only = ON")
                progress_calls = 0

                def stop_expensive_query() -> int:
                    nonlocal progress_calls
                    progress_calls += 1
                    return int(progress_calls > 100)

                fixture.set_progress_handler(stop_expensive_query, 1_000)
                cursor = fixture.execute(answer)
                columns = [item[0] for item in cursor.description or []]
                actual = [(str(row[0]), float(row[1])) for row in cursor.fetchall()]
            except (sqlite3.Error, IndexError, TypeError, ValueError) as exc:
                return {
                    "passed": False,
                    "score": 0.0,
                    "details": f"Execution failed on fixture case {case_number}: {exc}",
                }
            finally:
                fixture.close()

            if case_number == 1:
                baseline_columns = columns
                baseline_actual = actual
            if columns == ["service", "growth_pct"] and actual == expected_rows:
                passed_cases += 1

        passed = passed_cases == len(fixture_cases)
        return {
            "passed": passed,
            "score": 1.0 if passed else 0.0,
            "details": {
                "columns": baseline_columns,
                "rows": baseline_actual,
                "expected_rows": _BASELINE_EXPECTED_ROWS,
                "passed_fixture_cases": passed_cases,
                "validated_fixture_cases": len(fixture_cases),
            },
        }

    def grade_submission(self, submission_id: str) -> dict[str, Any]:
        """Grade the persisted answer and atomically record the attempt and pass evidence."""

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT * FROM assessment_attempts WHERE submission_id = ?",
                (submission_id,),
            ).fetchone()
            if existing is not None:
                return {
                    "status": "existing",
                    "attempt_id": existing["attempt_id"],
                    "submission_id": submission_id,
                    "passed": bool(existing["passed"]),
                    "score": float(existing["score"]),
                    "details": json.loads(existing["details_json"]),
                    "evidence_id": existing["evidence_id"],
                }

            submission = connection.execute(
                """SELECT s.*, a.skill_id, a.target_level, a.assignment_id
                   FROM assessment_submissions s
                   JOIN assessments a USING (assessment_id)
                   WHERE s.submission_id = ?""",
                (submission_id,),
            ).fetchone()
            if submission is None:
                raise ContractViolation(f"unknown learner submission: {submission_id}")

            evaluation = self._evaluate_sql(submission["answer"])
            evidence_id: str | None = None
            if evaluation["passed"]:
                evidence_id = f"EVID-{submission_id}"
                connection.execute(
                    """INSERT INTO employee_skill_evidence
                       (evidence_id, employee_id, skill_id, demonstrated_level,
                        source_type, source_ref, summary, verified)
                       VALUES (?, ?, ?, ?, 'assessment', ?, ?, 1)""",
                    (
                        evidence_id,
                        submission["employee_id"],
                        submission["skill_id"],
                        submission["target_level"],
                        submission_id,
                        f"Passed executable assessment {submission['assessment_id']} "
                        f"with immutable submission {submission_id}",
                    ),
                )

            attempt_id = f"ATTEMPT-{submission_id}"
            connection.execute(
                """INSERT INTO assessment_attempts
                   (attempt_id, submission_id, passed, score, details_json, evidence_id)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    attempt_id,
                    submission_id,
                    int(evaluation["passed"]),
                    float(evaluation["score"]),
                    json.dumps(evaluation["details"], default=str),
                    evidence_id,
                ),
            )
            connection.execute(
                "UPDATE assessments SET status = ? WHERE assessment_id = ?",
                ("passed" if evaluation["passed"] else "failed", submission["assessment_id"]),
            )

        return {
            "status": "graded",
            "attempt_id": attempt_id,
            "submission_id": submission_id,
            "passed": bool(evaluation["passed"]),
            "score": float(evaluation["score"]),
            "details": evaluation["details"],
            "evidence_id": evidence_id,
        }

    def list_assessment_attempts(self, assessment_id: str | None = None) -> list[dict[str, Any]]:
        query = """SELECT at.*, s.assessment_id, s.employee_id, s.submission_version,
                          s.answer, s.submitted_at
                   FROM assessment_attempts at
                   JOIN assessment_submissions s USING (submission_id)"""
        params: tuple[Any, ...] = ()
        if assessment_id is not None:
            query += " WHERE s.assessment_id = ?"
            params = (assessment_id,)
        query += " ORDER BY s.assessment_id, s.submission_version"
        with self._connect() as connection:
            rows = self._rows(connection.execute(query, params))
        for row in rows:
            row["passed"] = bool(row["passed"])
            row["details"] = json.loads(row.pop("details_json"))
        return rows


__all__ = ["ASSESSMENT_DROP_SQL", "ASSESSMENT_SCHEMA_SQL", "AssessmentOperations"]
