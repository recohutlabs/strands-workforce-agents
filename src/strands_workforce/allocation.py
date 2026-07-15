"""Deterministic evidence and validation for allocation-agent proposals."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .contracts import ContractViolation


EMPLOYEES = (
    ("E-101", "Rohan Mehta", "Data Engineer"),
    ("E-102", "Neha Kapoor", "Data Engineer"),
    ("E-103", "Aisha Verma", "Manager"),
)

EMPLOYEE_SKILLS = (
    ("E-101", "Python", 5),
    ("E-101", "SQL", 5),
    ("E-101", "AWS", 3),
    ("E-101", "Digital Marketing", 1),
    ("E-102", "Python", 3),
    ("E-102", "SQL", 3),
    ("E-102", "AWS", 5),
    ("E-102", "Digital Marketing", 1),
    ("E-103", "Python", 1),
    ("E-103", "SQL", 1),
    ("E-103", "AWS", 1),
    ("E-103", "Digital Marketing", 3),
)


class AllocationStore:
    """SQLite system of record used by notebooks 01-03.

    The model may interpret evidence and propose a plan. This class owns eligibility,
    capacity, complete-plan validation, and the assignment transaction.
    """

    def __init__(self, db_path: str | Path, *, as_of: date | None = None) -> None:
        self.db_path = Path(db_path)
        self.as_of = as_of or date.today()

    def connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    @staticmethod
    def _rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
        return [dict(row) for row in cursor.fetchall()]

    def reset_demo(self) -> None:
        """Build a canonical synthetic workforce from scratch."""
        with self.connect() as connection:
            connection.executescript(
                """
                DROP TABLE IF EXISTS task_events;
                DROP TABLE IF EXISTS allocation_reviews;
                DROP TABLE IF EXISTS task_skills;
                DROP TABLE IF EXISTS tasks;
                DROP TABLE IF EXISTS employee_leave_dates;
                DROP TABLE IF EXISTS employee_skills;
                DROP TABLE IF EXISTS employees;

                CREATE TABLE employees (
                    employee_id TEXT PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    role TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    hours_per_day REAL NOT NULL DEFAULT 8
                );
                CREATE TABLE employee_skills (
                    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
                    skill_name TEXT NOT NULL,
                    proficiency INTEGER NOT NULL CHECK (proficiency BETWEEN 1 AND 5),
                    PRIMARY KEY (employee_id, skill_name)
                );
                CREATE TABLE employee_leave_dates (
                    employee_id TEXT NOT NULL REFERENCES employees(employee_id),
                    leave_date TEXT NOT NULL,
                    PRIMARY KEY (employee_id, leave_date)
                );
                CREATE TABLE tasks (
                    task_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    due_date TEXT NOT NULL,
                    estimated_hours REAL NOT NULL CHECK (estimated_hours > 0),
                    remaining_hours REAL NOT NULL CHECK (remaining_hours >= 0),
                    assignee_id TEXT REFERENCES employees(employee_id)
                );
                CREATE TABLE task_skills (
                    task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
                    skill_name TEXT NOT NULL,
                    required_level INTEGER NOT NULL CHECK (required_level BETWEEN 1 AND 5),
                    weight REAL NOT NULL CHECK (weight > 0 AND weight <= 1),
                    PRIMARY KEY (task_id, skill_name)
                );
                CREATE TABLE allocation_reviews (
                    review_id TEXT PRIMARY KEY,
                    parent_review_id TEXT REFERENCES allocation_reviews(review_id),
                    revision INTEGER NOT NULL DEFAULT 0 CHECK (revision BETWEEN 0 AND 1),
                    session_id TEXT,
                    tool_use_id TEXT,
                    interrupt_id TEXT,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id),
                    proposed_employee_id TEXT NOT NULL REFERENCES employees(employee_id),
                    employee_name TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (
                        status IN ('pending', 'approved', 'rejected', 'executed', 'stale', 'expired')
                    ),
                    proposal_sha256 TEXT NOT NULL,
                    proposal_snapshot_json TEXT NOT NULL,
                    reviewer_user_id TEXT,
                    feedback TEXT,
                    replan_requested INTEGER NOT NULL DEFAULT 0 CHECK (replan_requested IN (0, 1)),
                    slack_channel_id TEXT,
                    slack_message_ts TEXT,
                    created_at TEXT NOT NULL,
                    decided_at TEXT,
                    executed_at TEXT
                );
                CREATE UNIQUE INDEX allocation_reviews_session_id_uq
                    ON allocation_reviews(session_id) WHERE session_id IS NOT NULL;
                CREATE UNIQUE INDEX allocation_reviews_interrupt_id_uq
                    ON allocation_reviews(interrupt_id) WHERE interrupt_id IS NOT NULL;
                CREATE TABLE task_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    employee_id TEXT NOT NULL,
                    review_id TEXT NOT NULL UNIQUE REFERENCES allocation_reviews(review_id)
                );
                """
            )
            connection.executemany(
                "INSERT INTO employees(employee_id, full_name, role) VALUES (?, ?, ?)", EMPLOYEES
            )
            connection.executemany("INSERT INTO employee_skills VALUES (?, ?, ?)", EMPLOYEE_SKILLS)
            # Existing work is intentional: joint-plan validation must account for it.
            connection.executemany(
                """
                INSERT INTO tasks(
                    task_id, title, description, status, priority, due_date,
                    estimated_hours, remaining_hours, assignee_id
                ) VALUES (?, ?, ?, 'in_progress', 'high', ?, ?, ?, ?)
                """,
                (
                    (
                        "BASE-ROHAN",
                        "Maintain billing pipelines",
                        "Existing delivery work",
                        (self.as_of + timedelta(days=2)).isoformat(),
                        12.0,
                        12.0,
                        "E-101",
                    ),
                    (
                        "BASE-NEHA",
                        "Operate AWS data platform",
                        "Existing delivery work",
                        (self.as_of + timedelta(days=2)).isoformat(),
                        8.0,
                        8.0,
                        "E-102",
                    ),
                    (
                        "BASE-AISHA",
                        "Plan digital campaign",
                        "Existing delivery work",
                        (self.as_of + timedelta(days=2)).isoformat(),
                        6.0,
                        6.0,
                        "E-103",
                    ),
                ),
            )

    def add_task(
        self,
        *,
        task_id: str,
        title: str,
        description: str,
        priority: str,
        due_in_days: int,
        estimated_hours: float,
        requirements: Sequence[tuple[str, int, float]],
    ) -> None:
        if not task_id.strip() or due_in_days < 0 or estimated_hours <= 0:
            raise ValueError("task_id, a non-negative due window, and positive hours are required")
        if not requirements:
            raise ValueError("at least one skill requirement is required")
        weight_sum = sum(float(row[2]) for row in requirements)
        if abs(weight_sum - 1.0) > 1e-6:
            raise ValueError("requirement weights must sum to 1.0")
        due_date = (self.as_of + timedelta(days=due_in_days)).isoformat()
        with self.connect() as connection:
            connection.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))
            connection.execute(
                """
                INSERT INTO tasks(
                    task_id, title, description, status, priority, due_date,
                    estimated_hours, remaining_hours, assignee_id
                ) VALUES (?, ?, ?, 'unassigned', ?, ?, ?, ?, NULL)
                """,
                (task_id, title, description, priority, due_date, estimated_hours, estimated_hours),
            )
            connection.executemany(
                "INSERT INTO task_skills VALUES (?, ?, ?, ?)",
                [(task_id, skill, level, weight) for skill, level, weight in requirements],
            )

    def list_unassigned_tasks(self) -> list[dict[str, Any]]:
        with self.connect() as connection:
            return self._rows(
                connection.execute(
                    """
                    SELECT task_id, title, description, priority, due_date, estimated_hours
                    FROM tasks
                    WHERE status = 'unassigned' AND assignee_id IS NULL
                    ORDER BY CASE priority
                        WHEN 'critical' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END,
                        due_date, task_id
                    """
                )
            )

    def list_requirements(self, task_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            return self._rows(
                connection.execute(
                    """
                    SELECT skill_name, required_level, weight
                    FROM task_skills WHERE task_id = ? ORDER BY weight DESC, skill_name
                    """,
                    (task_id,),
                )
            )

    def get_task(self, task_id: str) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown task: {task_id}")
        return dict(row)

    def set_task_estimate(self, task_id: str, estimated_hours: float) -> None:
        with self.connect() as connection:
            updated = connection.execute(
                "UPDATE tasks SET estimated_hours = ?, remaining_hours = ? WHERE task_id = ?",
                (estimated_hours, estimated_hours, task_id),
            ).rowcount
        if updated != 1:
            raise ValueError(f"Unknown task: {task_id}")

    def _working_dates(self, through_date: date) -> list[date]:
        dates: list[date] = []
        current = self.as_of
        while current <= through_date:
            if current.weekday() < 5:
                dates.append(current)
            current += timedelta(days=1)
        return dates

    def availability_snapshot(self, employee_id: str, through_date: str) -> dict[str, Any]:
        end = date.fromisoformat(through_date)
        with self.connect() as connection:
            employee = connection.execute(
                "SELECT * FROM employees WHERE employee_id = ? AND status = 'active'",
                (employee_id,),
            ).fetchone()
            if employee is None:
                return {"status": "not_found", "employee_id": employee_id}
            leave_dates = {
                date.fromisoformat(row[0])
                for row in connection.execute(
                    "SELECT leave_date FROM employee_leave_dates WHERE employee_id = ?",
                    (employee_id,),
                )
            }
        working_dates = [day for day in self._working_dates(end) if day not in leave_dates]
        return {
            "status": "success",
            "employee_id": employee_id,
            "employee_name": employee["full_name"],
            "window": {"from": self.as_of.isoformat(), "through": end.isoformat()},
            "working_dates": [day.isoformat() for day in working_dates],
            "leave_dates": sorted(
                day.isoformat() for day in leave_dates if self.as_of <= day <= end
            ),
            "available_hours": len(working_dates) * float(employee["hours_per_day"]),
            "evidence_ref": f"availability:{employee_id}:{self.as_of.isoformat()}:{end.isoformat()}",
        }

    def existing_workload_hours(self, employee_id: str, through_date: str) -> float:
        with self.connect() as connection:
            value = connection.execute(
                """
                SELECT COALESCE(SUM(remaining_hours), 0)
                FROM tasks
                WHERE assignee_id = ? AND status IN ('assigned', 'in_progress') AND due_date <= ?
                """,
                (employee_id, through_date),
            ).fetchone()[0]
        return float(value or 0)

    def candidate_snapshot(self, task_id: str) -> dict[str, Any]:
        task = self.get_task(task_id)
        if task["status"] != "unassigned" or task["assignee_id"] is not None:
            return {"status": "not_found", "task_id": task_id}
        requirements = self.list_requirements(task_id)
        with self.connect() as connection:
            employees = self._rows(
                connection.execute(
                    "SELECT employee_id, full_name, role FROM employees WHERE status = 'active' ORDER BY employee_id"
                )
            )
            skill_rows = self._rows(
                connection.execute(
                    "SELECT employee_id, skill_name, proficiency FROM employee_skills"
                )
            )
        skills_by_employee: dict[str, dict[str, int]] = defaultdict(dict)
        for row in skill_rows:
            skills_by_employee[row["employee_id"]][row["skill_name"]] = int(row["proficiency"])

        candidates: list[dict[str, Any]] = []
        total_weight = sum(float(item["weight"]) for item in requirements) or 1.0
        for employee in employees:
            employee_id = employee["employee_id"]
            matched: list[str] = []
            missing: list[str] = []
            weighted_fit = 0.0
            for requirement in requirements:
                skill = requirement["skill_name"]
                required = int(requirement["required_level"])
                actual = skills_by_employee[employee_id].get(skill, 0)
                if actual >= required:
                    matched.append(f"{skill}: {actual}/{required}")
                else:
                    missing.append(f"{skill}: has {actual}, needs {required}")
                weighted_fit += float(requirement["weight"]) * min(actual / required, 1.25)
            availability = self.availability_snapshot(employee_id, task["due_date"])
            existing = self.existing_workload_hours(employee_id, task["due_date"])
            capacity_before = float(availability["available_hours"]) - existing
            capacity_after = capacity_before - float(task["estimated_hours"])
            exclusions = list(missing)
            if capacity_after < 0:
                exclusions.append(
                    f"capacity shortfall: needs {task['estimated_hours']}h, has {max(capacity_before, 0)}h"
                )
            candidates.append(
                {
                    "employee_id": employee_id,
                    "employee_name": employee["full_name"],
                    "role": employee["role"],
                    "eligible": not exclusions,
                    "skill_fit_score": round(100 * weighted_fit / total_weight, 1),
                    "matched_skills": matched,
                    "missing_skills": missing,
                    "available_hours_before_due": availability["available_hours"],
                    "existing_load_hours_before_due": existing,
                    "capacity_before_task_hours": capacity_before,
                    "capacity_after_task_hours": capacity_after,
                    "leave_dates": availability["leave_dates"],
                    "exclusion_reasons": exclusions,
                    "evidence_refs": [
                        f"employee:{employee_id}",
                        f"employee_skills:{employee_id}",
                        availability["evidence_ref"],
                        f"current_workload:{employee_id}:{task['due_date']}",
                    ],
                }
            )
        return {
            "status": "success",
            "task": {
                key: task[key]
                for key in ("task_id", "title", "priority", "due_date", "estimated_hours")
            },
            "requirements": requirements,
            "candidates": candidates,
            "evidence_ref": f"candidate_matrix:{task_id}:{self.as_of.isoformat()}",
        }

    def proposal_snapshot(self, task_id: str, employee_id: str) -> dict[str, Any]:
        task = next(
            (row for row in self.list_unassigned_tasks() if row["task_id"] == task_id), None
        )
        if task is None:
            raise ValueError(f"{task_id} is not a current unassigned task")
        matrix = self.candidate_snapshot(task_id)
        candidate = next(
            (row for row in matrix["candidates"] if row["employee_id"] == employee_id), None
        )
        if candidate is None:
            raise ValueError(f"{employee_id} is not a current candidate for {task_id}")
        if not candidate["eligible"]:
            raise ValueError(
                f"{employee_id} is not eligible for {task_id}: {candidate['exclusion_reasons']}"
            )
        requirements = [
            {
                "skill_name": str(requirement["skill_name"]),
                "required_level": int(requirement["required_level"]),
                "weight": float(requirement["weight"]),
            }
            for requirement in sorted(
                matrix["requirements"], key=lambda item: str(item["skill_name"])
            )
        ]
        return {
            "as_of": self.as_of.isoformat(),
            "task": task,
            "requirements": requirements,
            "candidate": {
                key: candidate[key]
                for key in (
                    "employee_id",
                    "employee_name",
                    "skill_fit_score",
                    "matched_skills",
                    "capacity_before_task_hours",
                    "capacity_after_task_hours",
                    "existing_load_hours_before_due",
                    "leave_dates",
                    "evidence_refs",
                )
            },
        }

    def verify_plan(self, proposals: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
        plan = [dict(item) for item in proposals]
        expected = {row["task_id"] for row in self.list_unassigned_tasks()}
        received = [str(row.get("task_id", "")) for row in plan]
        if len(received) != len(set(received)) or set(received) != expected:
            raise ContractViolation("the plan must cover every unassigned task exactly once")

        recommendations: list[tuple[str, str]] = []
        for row in plan:
            task_id = row["task_id"]
            decision = row.get("decision")
            matrix = self.candidate_snapshot(task_id)
            eligible = {
                item["employee_id"]: item for item in matrix["candidates"] if item["eligible"]
            }
            if decision == "no_safe_candidate":
                if eligible:
                    raise ContractViolation(
                        f"{task_id} has eligible candidates and cannot be abstained"
                    )
                continue
            if decision != "recommend" or not row.get("employee_id"):
                raise ContractViolation(f"{task_id} has an invalid decision contract")
            employee_id = str(row["employee_id"])
            if employee_id not in eligible:
                raise ContractViolation(f"{employee_id} is not eligible for {task_id}")
            recommendations.append((task_id, employee_id))

        by_employee: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for task_id, employee_id in recommendations:
            by_employee[employee_id].append(self.get_task(task_id))
        for employee_id, tasks in by_employee.items():
            for task in sorted(tasks, key=lambda row: row["due_date"]):
                planned = sum(
                    float(other["estimated_hours"])
                    for other in tasks
                    if other["due_date"] <= task["due_date"]
                )
                availability = self.availability_snapshot(employee_id, task["due_date"])[
                    "available_hours"
                ]
                existing = self.existing_workload_hours(employee_id, task["due_date"])
                if planned > float(availability) - existing:
                    raise ContractViolation(
                        f"joint capacity exceeded for {employee_id} by {task['due_date']}"
                    )
        return plan

    def list_events(self, task_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            return self._rows(
                connection.execute(
                    """
                    SELECT event_type, task_id, employee_id, review_id
                    FROM task_events WHERE task_id = ? ORDER BY event_id
                    """,
                    (task_id,),
                )
            )

    @staticmethod
    def canonical_json(value: Mapping[str, Any]) -> str:
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
