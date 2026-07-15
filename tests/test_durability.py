from __future__ import annotations

import json
from collections.abc import AsyncGenerator, AsyncIterable
from pathlib import Path
from typing import Any

from strands import Agent, tool
from strands.models.model import Model

from strands_workforce.approvals import ApprovalStore
from strands_workforce.durability import (
    DurableAgentRuntime,
    DurableApprovalHook,
    file_session_manager,
)
from strands_workforce.runtime import ToolTrace


class ScriptedToolModel(Model):
    """Deterministic model used only to exercise real Strands pause/resume mechanics."""

    def update_config(self, **model_config: Any) -> None:
        return None

    def get_config(self) -> dict[str, str]:
        return {"model_id": "scripted-tool-test"}

    async def structured_output(
        self, *args: Any, **kwargs: Any
    ) -> AsyncGenerator[dict[str, Any], None]:
        if False:
            yield {}
        raise NotImplementedError

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tool_specs: list[dict[str, Any]] | None = None,
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> AsyncIterable[dict[str, Any]]:
        has_tool_result = any(
            "toolResult" in content
            for message in messages
            for content in message.get("content", [])
        )
        yield {"messageStart": {"role": "assistant"}}
        if not has_tool_result:
            yield {
                "contentBlockStart": {
                    "start": {
                        "toolUse": {
                            "toolUseId": "durable-tool-use-1",
                            "name": "assign_task",
                        }
                    }
                }
            }
            yield {
                "contentBlockDelta": {
                    "delta": {
                        "toolUse": {
                            "input": json.dumps(
                                {
                                    "task_id": "TASK-DURABLE",
                                    "employee_id": "E-101",
                                    "rationale": "Best eligible fit",
                                }
                            )
                        }
                    }
                }
            }
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
            return
        yield {"contentBlockDelta": {"delta": {"text": "Review handled."}}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "end_turn"}}


def _add_durable_task(store):
    store.add_task(
        task_id="TASK-DURABLE",
        title="Write durable SQL checks",
        description="Write restart-safe SQL checks.",
        priority="high",
        due_in_days=7,
        estimated_hours=8,
        requirements=[("SQL", 3, 1.0)],
    )


def _runtime(allocation_store, tmp_path: Path, *, executed, builds):
    approvals = ApprovalStore(allocation_store)

    def build_agent(session_id: str, context: dict[str, Any], trace: ToolTrace) -> Agent:
        builds.append(session_id)

        def request_review(
            *,
            tool_input: dict[str, Any],
            parent_review_id: str | None,
            session_id: str,
            tool_use_id: str,
        ) -> dict[str, Any]:
            return approvals.create_review(
                str(tool_input["task_id"]),
                str(tool_input["employee_id"]),
                str(tool_input["rationale"]),
                parent_review_id=parent_review_id,
                session_id=session_id,
                tool_use_id=tool_use_id,
            )

        @tool
        def assign_task(task_id: str, employee_id: str, rationale: str) -> dict[str, Any]:
            review = approvals.find_for_session(session_id)
            exact = (
                review is not None
                and review["task_id"] == task_id
                and review["proposed_employee_id"] == employee_id
                and review["rationale"] == rationale
                and review["status"] == "approved"
            )
            if not exact:
                return {"status": "blocked"}
            executed.append({"task_id": task_id, "employee_id": employee_id})
            return approvals.execute(review["review_id"])

        return Agent(
            agent_id="durable-test-agent",
            model=ScriptedToolModel(),
            tools=[assign_task],
            hooks=[
                DurableApprovalHook(
                    tool_name="assign_task",
                    required_fields=("task_id", "employee_id", "rationale"),
                    interrupt_name="human_review",
                    session_id=session_id,
                    request_review=request_review,
                    find_review_for_session=approvals.find_for_session,
                    load_review=approvals.get_review,
                )
            ],
            session_manager=file_session_manager(session_id, storage_dir=tmp_path / "sessions"),
            callback_handler=trace,
            system_prompt="Call assign_task exactly once, then stop.",
        )

    def resume_response(review: dict[str, Any]) -> dict[str, Any]:
        return {
            "decision": "approve" if review["status"] == "approved" else "reject",
            "review_id": review["review_id"],
            "feedback": review.get("feedback") or "",
        }

    return approvals, DurableAgentRuntime(
        session_prefix="test",
        interrupt_name="human_review",
        tool_names=("assign_task",),
        build_agent=build_agent,
        persist_interrupt=approvals.bind_interrupt,
        load_review=approvals.get_review,
        resume_response=resume_response,
        waiting_status="waiting_for_review",
        no_interrupt_status="no_proposal",
    )


def test_real_strands_interrupt_resumes_same_session_in_fresh_agent_instance(
    allocation_store, tmp_path
):
    _add_durable_task(allocation_store)
    executed: list[dict[str, str]] = []
    builds: list[str] = []
    approvals, runtime = _runtime(allocation_store, tmp_path, executed=executed, builds=builds)

    pending = runtime.start("Assign TASK-DURABLE")

    assert pending["status"] == "waiting_for_review"
    assert approvals.get_review(pending["review_id"])["status"] == "pending"
    assert executed == []
    assert runtime.resume(pending["review_id"])["status"] == "waiting_for_review"

    approvals.decide(
        pending["review_id"],
        reviewer_user_id="U-APPROVER",
        expected_reviewer_user_id="U-APPROVER",
        decision="approve",
    )
    resumed = runtime.resume(pending["review_id"])

    assert resumed["stop_reason"] == "end_turn"
    assert resumed["status"] == "executed"
    assert executed == [{"task_id": "TASK-DURABLE", "employee_id": "E-101"}]
    assert len(builds) == 2
    assert builds[0] == builds[1] == pending["session_id"]


def test_rejected_interrupt_resumes_without_executing_the_tool(allocation_store, tmp_path):
    _add_durable_task(allocation_store)
    executed: list[dict[str, str]] = []
    builds: list[str] = []
    approvals, runtime = _runtime(allocation_store, tmp_path, executed=executed, builds=builds)
    pending = runtime.start("Assign TASK-DURABLE")
    approvals.decide(
        pending["review_id"],
        reviewer_user_id="U-APPROVER",
        expected_reviewer_user_id="U-APPROVER",
        decision="reject",
        feedback="Do not assign this task.",
    )

    resumed = runtime.resume(pending["review_id"])

    assert resumed["stop_reason"] == "end_turn"
    assert resumed["status"] == "rejected"
    assert executed == []
