"""Host-owned skill catalog, matrix, candidate, course, and evidence contracts.

The Strands agents may propose task profiles, allocations, courses, and skill
updates. This module validates those proposals against persisted business
state; model output never becomes business truth directly.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Literal

from .contracts import ContractViolation

AWS_COST_TASK_ID = "TASK-AWS-COST"


_SKILLS = [
    ("SK-PY", "Python", "technical"),
    ("SK-SQL", "SQL", "technical"),
    ("SK-AWS", "AWS", "technical"),
    ("SK-DM", "Digital Marketing", "business"),
]

_EMPLOYEES = [
    ("E-101", "Rohan Mehta", "Data Engineer", 16.0),
    ("E-102", "Neha Kapoor", "Data Engineer", 16.0),
    ("E-103", "Aisha Verma", "Manager", 16.0),
]

_BASELINE_EVIDENCE = [
    ("EVID-ROHAN-PY", "E-101", "SK-PY", 5, "Production Python pipelines"),
    ("EVID-ROHAN-SQL", "E-101", "SK-SQL", 5, "Complex SQL reconciliation"),
    ("EVID-ROHAN-AWS", "E-101", "SK-AWS", 3, "Moderate AWS delivery"),
    ("EVID-ROHAN-DM", "E-101", "SK-DM", 1, "Limited marketing exposure"),
    ("EVID-NEHA-PY", "E-102", "SK-PY", 3, "Moderate Python delivery"),
    ("EVID-NEHA-SQL", "E-102", "SK-SQL", 3, "Moderate SQL delivery"),
    ("EVID-NEHA-AWS", "E-102", "SK-AWS", 5, "AWS platform expert"),
    ("EVID-NEHA-DM", "E-102", "SK-DM", 1, "Limited marketing exposure"),
    ("EVID-AISHA-PY", "E-103", "SK-PY", 1, "Basic technical exposure"),
    ("EVID-AISHA-SQL", "E-103", "SK-SQL", 1, "Basic SQL exposure"),
    ("EVID-AISHA-AWS", "E-103", "SK-AWS", 1, "Basic AWS exposure"),
    ("EVID-AISHA-DM", "E-103", "SK-DM", 3, "Moderate campaign planning"),
]

_COURSES = [
    (
        "COURSE-SQL-4",
        "Advanced SQL for Cloud Cost Analysis",
        "SK-SQL",
        4,
        5.0,
    )
]

SKILL_DROP_SQL = """
DROP TABLE IF EXISTS course_assignments;
DROP TABLE IF EXISTS courses;
DROP TABLE IF EXISTS allocation_decisions;
DROP TABLE IF EXISTS task_skill_matrix;
DROP TABLE IF EXISTS tasks;
DROP TABLE IF EXISTS employee_skill_matrix;
DROP TABLE IF EXISTS employee_skill_evidence;
DROP TABLE IF EXISTS employee_capacity;
DROP TABLE IF EXISTS employees;
DROP TABLE IF EXISTS skills;
"""

SKILL_SCHEMA_SQL = """
CREATE TABLE skills (
    skill_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL
);
CREATE TABLE employees (
    employee_id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE employee_capacity (
    employee_id TEXT PRIMARY KEY REFERENCES employees(employee_id),
    available_hours REAL NOT NULL CHECK (available_hours >= 0)
);
CREATE TABLE employee_skill_evidence (
    evidence_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
    skill_id TEXT NOT NULL REFERENCES skills(skill_id),
    demonstrated_level INTEGER NOT NULL CHECK (demonstrated_level BETWEEN 1 AND 5),
    source_type TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    summary TEXT NOT NULL,
    verified INTEGER NOT NULL CHECK (verified IN (0, 1)),
    observed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (source_type, source_ref)
);
CREATE TABLE employee_skill_matrix (
    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
    skill_id TEXT NOT NULL REFERENCES skills(skill_id),
    proficiency INTEGER NOT NULL CHECK (proficiency BETWEEN 1 AND 5),
    evidence_id TEXT NOT NULL REFERENCES employee_skill_evidence(evidence_id),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (employee_id, skill_id)
);
CREATE TABLE tasks (
    task_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    estimated_hours REAL NOT NULL CHECK (estimated_hours > 0),
    status TEXT NOT NULL DEFAULT 'unassigned'
        CHECK (status IN ('unassigned', 'assigned')),
    profile_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (profile_status IN ('pending', 'published'))
);
CREATE TABLE task_skill_matrix (
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    skill_id TEXT NOT NULL REFERENCES skills(skill_id),
    required_level INTEGER NOT NULL CHECK (required_level BETWEEN 1 AND 5),
    weight REAL NOT NULL CHECK (weight > 0 AND weight <= 1),
    PRIMARY KEY (task_id, skill_id)
);
CREATE TABLE allocation_decisions (
    decision_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    iteration INTEGER NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('recommend', 'no_safe_candidate')),
    employee_id TEXT REFERENCES employees(employee_id),
    rationale TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (task_id, iteration)
);
CREATE TABLE courses (
    course_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    skill_id TEXT NOT NULL REFERENCES skills(skill_id),
    target_level INTEGER NOT NULL CHECK (target_level BETWEEN 1 AND 5),
    duration_hours REAL NOT NULL CHECK (duration_hours > 0)
);
CREATE TABLE course_assignments (
    assignment_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
    course_id TEXT NOT NULL REFERENCES courses(course_id),
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    rationale TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'assigned'
        CHECK (status IN ('assigned', 'completed')),
    completed_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (employee_id, course_id, task_id)
);
"""


class SkillOperations:
    """Catalog, profile, allocation, course, and skill-evidence operations."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @staticmethod
    def _rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
        return [dict(row) for row in cursor.fetchall()]

    def _seed_demo(self, connection: sqlite3.Connection) -> None:
        connection.executemany("INSERT INTO skills VALUES (?, ?, ?)", _SKILLS)
        connection.executemany(
            "INSERT INTO employees(employee_id, full_name, role) VALUES (?, ?, ?)",
            [(employee_id, name, role) for employee_id, name, role, _ in _EMPLOYEES],
        )
        connection.executemany(
            "INSERT INTO employee_capacity VALUES (?, ?)",
            [(employee_id, hours) for employee_id, _, _, hours in _EMPLOYEES],
        )
        connection.executemany(
            """INSERT INTO employee_skill_evidence
               (evidence_id, employee_id, skill_id, demonstrated_level,
                source_type, source_ref, summary, verified)
               VALUES (?, ?, ?, ?, 'verified_work', ?, ?, 1)""",
            [
                (evidence_id, employee_id, skill_id, level, evidence_id, summary)
                for evidence_id, employee_id, skill_id, level, summary in _BASELINE_EVIDENCE
            ],
        )
        connection.execute(
            """INSERT INTO employee_skill_matrix
               (employee_id, skill_id, proficiency, evidence_id)
               SELECT employee_id, skill_id, demonstrated_level, evidence_id
               FROM employee_skill_evidence"""
        )
        connection.execute(
            """INSERT INTO tasks(task_id, title, description, estimated_hours, profile_status)
               VALUES (?, ?, ?, ?, 'pending')""",
            (
                AWS_COST_TASK_ID,
                "Investigate AWS cost anomalies",
                "Investigate abnormal AWS service-cost growth with expert AWS judgment "
                "and advanced, audit-ready SQL.",
                6.0,
            ),
        )
        connection.executemany("INSERT INTO courses VALUES (?, ?, ?, ?, ?)", _COURSES)

    def list_employees(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            return self._rows(
                connection.execute(
                    """SELECT e.employee_id, e.full_name, e.role, e.status, c.available_hours
                       FROM employees e JOIN employee_capacity c USING (employee_id)
                       ORDER BY e.employee_id"""
                )
            )

    def list_skill_catalog(self) -> list[dict[str, Any]]:
        """Return the only skill IDs a task profile may publish."""

        with self._connect() as connection:
            return self._rows(
                connection.execute("SELECT skill_id, name, category FROM skills ORDER BY skill_id")
            )

    def list_tasks_pending_skill_profile(self) -> list[dict[str, Any]]:
        """Return task context awaiting a governed skill-profile transition."""

        with self._connect() as connection:
            return self._rows(
                connection.execute(
                    """SELECT task_id, title, description, estimated_hours, profile_status
                       FROM tasks WHERE profile_status = 'pending' ORDER BY task_id"""
                )
            )

    def get_task_context(self, task_id: str) -> dict[str, Any]:
        """Read a task plus its currently persisted requirements."""

        with self._connect() as connection:
            task = connection.execute(
                """SELECT task_id, title, description, estimated_hours, status, profile_status
                   FROM tasks WHERE task_id = ?""",
                (task_id,),
            ).fetchone()
        if task is None:
            raise ContractViolation(f"unknown task: {task_id}")
        result = dict(task)
        result["skill_requirements"] = self.read_task_skill_matrix(task_id)
        return result

    def publish_task_profile(
        self,
        task_id: str,
        requirements: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Validate and atomically publish a task's skill requirements exactly once."""

        if not requirements:
            raise ContractViolation("task profile requires at least one skill")

        normalized: list[tuple[str, int, float]] = []
        seen: set[str] = set()
        for requirement in requirements:
            if not isinstance(requirement, dict):
                raise ContractViolation("each task requirement must be an object")
            skill_id = str(requirement.get("skill_id", "")).strip()
            if skill_id in seen:
                raise ContractViolation(f"duplicate skill in task profile: {skill_id}")
            seen.add(skill_id)
            required_level = requirement.get("required_level")
            if isinstance(required_level, bool) or not isinstance(required_level, int):
                raise ContractViolation("required_level must be an integer from 1 to 5")
            if not 1 <= required_level <= 5:
                raise ContractViolation("required_level must be an integer from 1 to 5")
            weight = requirement.get("weight")
            if isinstance(weight, bool) or not isinstance(weight, (int, float)):
                raise ContractViolation("weight must be a positive number no greater than 1")
            numeric_weight = float(weight)
            if not 0 < numeric_weight <= 1:
                raise ContractViolation("weight must be a positive number no greater than 1")
            normalized.append((skill_id, required_level, numeric_weight))

        if abs(sum(weight for _, _, weight in normalized) - 1.0) > 1e-9:
            raise ContractViolation("task profile weights must sum to 1.0")

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            task = connection.execute(
                "SELECT profile_status FROM tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if task is None:
                raise ContractViolation(f"unknown task: {task_id}")
            if task["profile_status"] != "pending":
                raise ContractViolation(f"task profile is already published: {task_id}")
            catalog = {
                row["skill_id"]
                for row in connection.execute("SELECT skill_id FROM skills").fetchall()
            }
            unknown = [skill_id for skill_id, _, _ in normalized if skill_id not in catalog]
            if unknown:
                raise ContractViolation(
                    f"task profile requires a catalogued skill; unknown: {', '.join(unknown)}"
                )
            connection.executemany(
                """INSERT INTO task_skill_matrix
                   (task_id, skill_id, required_level, weight) VALUES (?, ?, ?, ?)""",
                [(task_id, skill_id, level, weight) for skill_id, level, weight in normalized],
            )
            connection.execute(
                "UPDATE tasks SET profile_status = 'published' WHERE task_id = ?",
                (task_id,),
            )

        return {
            "status": "published",
            "task_id": task_id,
            "requirements": self.read_task_skill_matrix(task_id),
        }

    def read_task_skill_matrix(self, task_id: str | None = None) -> list[dict[str, Any]]:
        query = """SELECT m.task_id, t.title, m.skill_id, s.name AS skill_name,
                          m.required_level, m.weight
                   FROM task_skill_matrix m
                   JOIN tasks t USING (task_id)
                   JOIN skills s USING (skill_id)"""
        params: tuple[Any, ...] = ()
        if task_id is not None:
            query += " WHERE m.task_id = ?"
            params = (task_id,)
        query += " ORDER BY m.task_id, m.weight DESC"
        with self._connect() as connection:
            return self._rows(connection.execute(query, params))

    def read_employee_skill_matrix(self, employee_id: str | None = None) -> list[dict[str, Any]]:
        query = """SELECT m.employee_id, e.full_name, m.skill_id, s.name AS skill_name,
                          m.proficiency, m.evidence_id
                   FROM employee_skill_matrix m
                   JOIN employees e USING (employee_id)
                   JOIN skills s USING (skill_id)"""
        params: tuple[Any, ...] = ()
        if employee_id is not None:
            query += " WHERE m.employee_id = ?"
            params = (employee_id,)
        query += " ORDER BY m.employee_id, m.skill_id"
        with self._connect() as connection:
            return self._rows(connection.execute(query, params))

    def candidate_snapshot(self, task_id: str) -> list[dict[str, Any]]:
        """Compute fresh eligibility from both matrices and current capacity."""

        with self._connect() as connection:
            task = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            if task is None:
                raise ContractViolation(f"unknown task: {task_id}")
            requirements = self._rows(
                connection.execute(
                    "SELECT skill_id, required_level, weight FROM task_skill_matrix WHERE task_id = ?",
                    (task_id,),
                )
            )
            if not requirements:
                raise ContractViolation(f"task has no published skill profile: {task_id}")
            employees = self._rows(
                connection.execute(
                    """SELECT e.employee_id, e.full_name, e.role, c.available_hours
                       FROM employees e JOIN employee_capacity c USING (employee_id)
                       WHERE e.status = 'active' ORDER BY e.employee_id"""
                )
            )
            levels = {
                (row["employee_id"], row["skill_id"]): int(row["proficiency"])
                for row in connection.execute("SELECT * FROM employee_skill_matrix")
            }

        snapshots: list[dict[str, Any]] = []
        for employee in employees:
            gaps: list[dict[str, Any]] = []
            score = 0.0
            for requirement in requirements:
                current = levels.get((employee["employee_id"], requirement["skill_id"]), 0)
                required = int(requirement["required_level"])
                score += min(current / required, 1.0) * float(requirement["weight"]) * 100
                if current < required:
                    gaps.append(
                        {
                            "skill_id": requirement["skill_id"],
                            "current_level": current,
                            "required_level": required,
                        }
                    )
            blockers: list[str] = []
            if gaps:
                blockers.append("skill_gap")
            if float(employee["available_hours"]) < float(task["estimated_hours"]):
                blockers.append("capacity")
            snapshots.append(
                {
                    **employee,
                    "task_id": task_id,
                    "task_hours": float(task["estimated_hours"]),
                    "skill_fit_score": round(score, 1),
                    "skill_gaps": gaps,
                    "blockers": blockers,
                    "eligible": not blockers,
                }
            )
        return snapshots

    def record_allocation_decision(
        self,
        task_id: str,
        *,
        decision: Literal["recommend", "no_safe_candidate"],
        employee_id: str | None,
        rationale: str,
    ) -> dict[str, Any]:
        """Validate a model proposal against a fresh host-computed snapshot."""

        if not rationale.strip():
            raise ContractViolation("allocation decision requires a rationale")
        candidates = self.candidate_snapshot(task_id)
        eligible_ids = {row["employee_id"] for row in candidates if row["eligible"]}
        if decision == "recommend":
            if employee_id not in eligible_ids:
                raise ContractViolation(f"employee {employee_id} is not eligible for {task_id}")
        elif decision == "no_safe_candidate":
            if employee_id is not None:
                raise ContractViolation("no_safe_candidate must not include an employee")
            if eligible_ids:
                raise ContractViolation(
                    f"{task_id} has an eligible candidate and cannot be abstained"
                )
        else:
            raise ContractViolation(f"unknown allocation decision: {decision}")

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            iteration = (
                int(
                    connection.execute(
                        "SELECT COUNT(*) FROM allocation_decisions WHERE task_id = ?", (task_id,)
                    ).fetchone()[0]
                )
                + 1
            )
            decision_id = f"ALLOC-{iteration:02d}"
            connection.execute(
                """INSERT INTO allocation_decisions
                   (decision_id, task_id, iteration, decision, employee_id, rationale)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (decision_id, task_id, iteration, decision, employee_id, rationale.strip()),
            )
        return {
            "decision_id": decision_id,
            "task_id": task_id,
            "iteration": iteration,
            "decision": decision,
            "employee_id": employee_id,
            "rationale": rationale.strip(),
        }

    def list_allocation_history(self, task_id: str = AWS_COST_TASK_ID) -> list[dict[str, Any]]:
        with self._connect() as connection:
            return self._rows(
                connection.execute(
                    """SELECT d.*, e.full_name AS employee_name
                       FROM allocation_decisions d
                       LEFT JOIN employees e USING (employee_id)
                       WHERE d.task_id = ? ORDER BY d.iteration""",
                    (task_id,),
                )
            )

    def list_courses(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            return self._rows(
                connection.execute(
                    """SELECT c.*, s.name AS skill_name FROM courses c
                       JOIN skills s USING (skill_id) ORDER BY c.course_id"""
                )
            )

    def list_trainable_gaps(self) -> list[dict[str, Any]]:
        """Return one-level, course-backed gaps from the latest safe abstention."""

        with self._connect() as connection:
            abstentions = self._rows(
                connection.execute(
                    """SELECT d.* FROM allocation_decisions d
                       JOIN (
                           SELECT task_id, MAX(iteration) AS iteration
                           FROM allocation_decisions GROUP BY task_id
                       ) latest USING (task_id, iteration)
                       WHERE d.decision = 'no_safe_candidate'"""
                )
            )
        courses = self.list_courses()
        results: list[dict[str, Any]] = []
        for abstention in abstentions:
            for candidate in self.candidate_snapshot(abstention["task_id"]):
                gaps = candidate["skill_gaps"]
                if candidate["blockers"] != ["skill_gap"] or len(gaps) != 1:
                    continue
                gap = gaps[0]
                if int(gap["required_level"]) - int(gap["current_level"]) != 1:
                    continue
                matching = [
                    row
                    for row in courses
                    if row["skill_id"] == gap["skill_id"]
                    and int(row["target_level"]) >= int(gap["required_level"])
                ]
                if not matching:
                    continue
                results.append(
                    {
                        "task_id": abstention["task_id"],
                        "employee_id": candidate["employee_id"],
                        "employee_name": candidate["full_name"],
                        "skill_id": gap["skill_id"],
                        "current_level": gap["current_level"],
                        "required_level": gap["required_level"],
                        "skill_fit_score": candidate["skill_fit_score"],
                        "available_course_ids": [row["course_id"] for row in matching],
                    }
                )
        return sorted(results, key=lambda row: (-row["skill_fit_score"], row["employee_id"]))

    def assign_course(
        self,
        *,
        employee_id: str,
        course_id: str,
        task_id: str,
        rationale: str,
    ) -> dict[str, Any]:
        if not rationale.strip():
            raise ContractViolation("course assignment requires a rationale")
        valid = {
            (gap["employee_id"], available_course, gap["task_id"])
            for gap in self.list_trainable_gaps()
            for available_course in gap["available_course_ids"]
        }
        if (employee_id, course_id, task_id) not in valid:
            raise ContractViolation("course assignment is not backed by a current trainable gap")

        with self._connect() as connection:
            existing = connection.execute(
                """SELECT assignment_id, status FROM course_assignments
                   WHERE employee_id = ? AND course_id = ? AND task_id = ?""",
                (employee_id, course_id, task_id),
            ).fetchone()
            if existing is not None:
                return {
                    "status": "existing",
                    "assignment_id": existing["assignment_id"],
                    "assignment_status": existing["status"],
                }
            number = (
                int(connection.execute("SELECT COUNT(*) FROM course_assignments").fetchone()[0]) + 1
            )
            assignment_id = f"CA-{number:03d}"
            connection.execute(
                """INSERT INTO course_assignments
                   (assignment_id, employee_id, course_id, task_id, rationale)
                   VALUES (?, ?, ?, ?, ?)""",
                (assignment_id, employee_id, course_id, task_id, rationale.strip()),
            )
        return {"status": "assigned", "assignment_id": assignment_id}

    def list_course_assignments(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            return self._rows(
                connection.execute(
                    """SELECT a.*, e.full_name, c.title AS course_title,
                              c.skill_id, c.target_level
                       FROM course_assignments a
                       JOIN employees e USING (employee_id)
                       JOIN courses c USING (course_id)
                       ORDER BY a.assignment_id"""
                )
            )

    def mark_course_completed(self, assignment_id: str, *, employee_id: str) -> dict[str, Any]:
        """Record an employee-originated completion after checking ownership."""

        with self._connect() as connection:
            assignment = connection.execute(
                "SELECT employee_id, status FROM course_assignments WHERE assignment_id = ?",
                (assignment_id,),
            ).fetchone()
            if assignment is None:
                raise ContractViolation(f"unknown course assignment: {assignment_id}")
            if assignment["employee_id"] != employee_id:
                raise ContractViolation(
                    f"course assignment belongs to {assignment['employee_id']}, not {employee_id}"
                )
            if assignment["status"] == "completed":
                return {"status": "already_completed", "assignment_id": assignment_id}
            connection.execute(
                """UPDATE course_assignments
                   SET status = 'completed', completed_at = CURRENT_TIMESTAMP
                   WHERE assignment_id = ?""",
                (assignment_id,),
            )
        return {"status": "completed", "assignment_id": assignment_id}

    def list_verified_skill_evidence(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            return self._rows(
                connection.execute(
                    """SELECT ev.*, e.full_name, s.name AS skill_name
                       FROM employee_skill_evidence ev
                       JOIN employees e USING (employee_id)
                       JOIN skills s USING (skill_id)
                       WHERE ev.verified = 1
                       ORDER BY ev.employee_id, ev.skill_id, ev.demonstrated_level DESC"""
                )
            )

    def list_pending_skill_updates(self) -> list[dict[str, Any]]:
        """Return only verified evidence stronger than the currently published matrix."""

        with self._connect() as connection:
            rows = self._rows(
                connection.execute(
                    """SELECT ev.*, e.full_name, s.name AS skill_name,
                              COALESCE(m.proficiency, 0) AS current_proficiency
                       FROM employee_skill_evidence ev
                       JOIN employees e USING (employee_id)
                       JOIN skills s USING (skill_id)
                       LEFT JOIN employee_skill_matrix m
                         ON m.employee_id = ev.employee_id AND m.skill_id = ev.skill_id
                       WHERE ev.verified = 1
                         AND ev.demonstrated_level > COALESCE(m.proficiency, 0)
                       ORDER BY ev.employee_id, ev.skill_id, ev.demonstrated_level DESC"""
                )
            )
        strongest: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            strongest.setdefault((row["employee_id"], row["skill_id"]), row)
        return list(strongest.values())

    def publish_evidence_to_matrix(self, evidence_id: str) -> dict[str, Any]:
        """Publish a skill increase only to the level supported by verified evidence."""

        with self._connect() as connection:
            evidence = connection.execute(
                "SELECT * FROM employee_skill_evidence WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchone()
            if evidence is None:
                raise ContractViolation(f"unknown evidence: {evidence_id}")
            if not evidence["verified"]:
                raise ContractViolation("employee skill publication requires verified evidence")
            current = connection.execute(
                """SELECT proficiency FROM employee_skill_matrix
                   WHERE employee_id = ? AND skill_id = ?""",
                (evidence["employee_id"], evidence["skill_id"]),
            ).fetchone()
            if current is not None and int(current["proficiency"]) >= int(
                evidence["demonstrated_level"]
            ):
                return {
                    "status": "no_change",
                    "employee_id": evidence["employee_id"],
                    "skill_id": evidence["skill_id"],
                    "proficiency": int(current["proficiency"]),
                    "evidence_id": evidence_id,
                }
            connection.execute(
                """INSERT INTO employee_skill_matrix
                   (employee_id, skill_id, proficiency, evidence_id)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(employee_id, skill_id) DO UPDATE SET
                       proficiency = excluded.proficiency,
                       evidence_id = excluded.evidence_id,
                       updated_at = CURRENT_TIMESTAMP""",
                (
                    evidence["employee_id"],
                    evidence["skill_id"],
                    evidence["demonstrated_level"],
                    evidence_id,
                ),
            )
        return {
            "status": "published",
            "employee_id": evidence["employee_id"],
            "skill_id": evidence["skill_id"],
            "proficiency": int(evidence["demonstrated_level"]),
            "evidence_id": evidence_id,
        }


__all__ = [
    "AWS_COST_TASK_ID",
    "ContractViolation",
    "SKILL_DROP_SQL",
    "SKILL_SCHEMA_SQL",
    "SkillOperations",
]
