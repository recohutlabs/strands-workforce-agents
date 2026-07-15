"""Backward-compatible facade for the evidence-driven skill-development loop."""

from __future__ import annotations

from pathlib import Path

from .assessment import ASSESSMENT_DROP_SQL, ASSESSMENT_SCHEMA_SQL, AssessmentOperations
from .skills import (
    AWS_COST_TASK_ID,
    SKILL_DROP_SQL,
    SKILL_SCHEMA_SQL,
    SkillOperations,
)
from .contracts import ContractViolation


class SkillDevelopmentStore(SkillOperations, AssessmentOperations):
    """Compose focused host contracts behind the original public store API."""

    def __init__(self, db_path: str | Path) -> None:
        super().__init__(db_path)

    def reset_demo(self) -> None:
        """Reset one deterministic, evidence-backed business scenario."""

        with self._connect() as connection:
            connection.executescript(
                ASSESSMENT_DROP_SQL + SKILL_DROP_SQL + SKILL_SCHEMA_SQL + ASSESSMENT_SCHEMA_SQL
            )
            self._seed_demo(connection)


__all__ = ["AWS_COST_TASK_ID", "ContractViolation", "SkillDevelopmentStore"]
