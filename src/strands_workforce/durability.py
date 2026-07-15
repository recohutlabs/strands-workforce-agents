"""Generic Strands interrupt and durable-review runtime helpers."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Any

from strands.hooks import BeforeToolCallEvent, HookRegistry
from strands.session import FileSessionManager

from .runtime import ToolTrace, new_session_id


Review = dict[str, Any]
RunContext = Mapping[str, Any]
BuildAgent = Callable[[str, RunContext, ToolTrace], Any]
LoadReview = Callable[[str], Review]
PersistInterrupt = Callable[[str, str], Review]
ResumeResponse = Callable[[Review], dict[str, Any]]
BeforeRun = Callable[[RunContext], None]
RequestReview = Callable[..., Review]


def file_session_manager(
    session_id: str,
    *,
    storage_dir: str | Path = ".strands_sessions",
) -> FileSessionManager:
    """Create the file-backed Strands session used by start and resume calls."""

    directory = Path(storage_dir)
    directory.mkdir(parents=True, exist_ok=True)
    return FileSessionManager(session_id=session_id, storage_dir=str(directory))


class DurableApprovalHook:
    """Interrupt one configured write tool until its persisted review is approved."""

    def __init__(
        self,
        *,
        tool_name: str,
        required_fields: Collection[str],
        interrupt_name: str,
        session_id: str,
        request_review: RequestReview,
        find_review_for_session: Callable[[str], Review | None],
        load_review: LoadReview,
        parent_review_id: str | None = None,
        approved_status: str = "approved",
    ) -> None:
        if not tool_name or not interrupt_name or not session_id:
            raise ValueError("tool_name, interrupt_name, and session_id are required")
        if not required_fields:
            raise ValueError("at least one required tool field is required")
        self.tool_name = tool_name
        self.required_fields = tuple(required_fields)
        self.interrupt_name = interrupt_name
        self.session_id = session_id
        self.request_review = request_review
        self.find_review_for_session = find_review_for_session
        self.load_review = load_review
        self.parent_review_id = parent_review_id
        self.approved_status = approved_status

    def register_hooks(self, registry: HookRegistry) -> None:
        registry.add_callback(BeforeToolCallEvent, self.before_tool_call)

    def before_tool_call(self, event: BeforeToolCallEvent) -> None:
        if event.tool_use["name"] != self.tool_name:
            return

        tool_input = event.tool_use.get("input", {})
        missing = [
            name for name in self.required_fields if not str(tool_input.get(name, "")).strip()
        ]
        if missing:
            event.cancel_tool = f"Missing required fields: {', '.join(missing)}"
            return

        tool_use_id = event.tool_use["toolUseId"]
        review = self.find_review_for_session(self.session_id)
        if review is not None and review["tool_use_id"] != tool_use_id:
            event.cancel_tool = "This durable run already created its one allowed proposal"
            return

        if review is None:
            review = self.request_review(
                tool_input=tool_input,
                parent_review_id=self.parent_review_id,
                session_id=self.session_id,
                tool_use_id=tool_use_id,
            )

        response = event.interrupt(
            self.interrupt_name,
            reason={"review_id": review["review_id"], "session_id": self.session_id},
        )
        authoritative = self.load_review(review["review_id"])
        exact_approval = (
            isinstance(response, dict)
            and response.get("decision") == "approve"
            and response.get("review_id") == review["review_id"]
            and authoritative["status"] == self.approved_status
        )
        if not exact_approval:
            event.cancel_tool = "The reviewer did not approve this exact tool call"


class DurableAgentRuntime:
    """Start and resume an Agent whose write is guarded by a durable review."""

    def __init__(
        self,
        *,
        session_prefix: str,
        interrupt_name: str,
        tool_names: Collection[str],
        build_agent: BuildAgent,
        persist_interrupt: PersistInterrupt,
        load_review: LoadReview,
        resume_response: ResumeResponse,
        before_start: BeforeRun | None = None,
        before_resume: BeforeRun | None = None,
        waiting_status: str = "waiting_for_review",
        no_interrupt_status: str = "completed",
    ) -> None:
        self.session_prefix = session_prefix
        self.interrupt_name = interrupt_name
        self.tool_names = tuple(tool_names)
        self.build_agent = build_agent
        self.persist_interrupt = persist_interrupt
        self.load_review = load_review
        self.resume_response = resume_response
        self.before_start = before_start
        self.before_resume = before_resume
        self.waiting_status = waiting_status
        self.no_interrupt_status = no_interrupt_status

    def start(self, prompt: str, *, context: RunContext | None = None) -> dict[str, Any]:
        run_context = dict(context or {})
        if self.before_start is not None:
            self.before_start(run_context)

        session_id = new_session_id(self.session_prefix)
        trace = ToolTrace(self.tool_names)
        agent = self.build_agent(session_id, run_context, trace)
        result = agent(prompt)
        if result.stop_reason != "interrupt":
            return {
                "status": self.no_interrupt_status,
                "session_id": session_id,
                "stop_reason": result.stop_reason,
                "output": str(result),
                "tool_trace": trace.names,
            }

        interrupt = self._one_interrupt(result)
        reason = interrupt.reason if isinstance(interrupt.reason, dict) else {}
        if reason.get("session_id") != session_id or not reason.get("review_id"):
            raise ValueError("The returned interrupt does not belong to this durable session")
        review = self.persist_interrupt(reason["review_id"], interrupt.id)
        return {
            "status": self.waiting_status,
            "session_id": session_id,
            "review_id": review["review_id"],
            "interrupt_id": review["interrupt_id"],
            "review": review,
            "tool_trace": trace.names,
        }

    def resume(self, review_id: str) -> dict[str, Any]:
        review = self.load_review(review_id)
        if review["status"] == "pending":
            return {"status": self.waiting_status, "review_id": review_id, "review": review}
        if review["status"] == "executed":
            return {"status": "already_executed", "review_id": review_id, "review": review}
        if review["status"] not in {"approved", "rejected"}:
            return {
                "status": "blocked",
                "review_status": review["status"],
                "review_id": review_id,
                "review": review,
            }

        if self.before_resume is not None:
            self.before_resume(review)
        session_id = review["session_id"]
        if not session_id:
            raise ValueError("The review is not bound to a durable session")
        trace = ToolTrace(self.tool_names)
        # Building here is deliberate: the original in-memory Agent is not reused.
        agent = self.build_agent(session_id, review, trace)
        result = agent(self._interrupt_response(review))
        refreshed = self.load_review(review_id)
        return {
            "status": refreshed["status"],
            "review_id": review_id,
            "session_id": session_id,
            "stop_reason": result.stop_reason,
            "output": str(result),
            "review": refreshed,
            "tool_trace": trace.names,
        }

    def _one_interrupt(self, result: Any) -> Any:
        interrupts = [item for item in result.interrupts if item.name == self.interrupt_name]
        if len(interrupts) != 1:
            raise ValueError(f"Expected one {self.interrupt_name} interrupt, got {len(interrupts)}")
        return interrupts[0]

    def _interrupt_response(self, review: Review) -> list[dict[str, Any]]:
        if not review.get("interrupt_id"):
            raise ValueError("The review is not bound to a Strands interrupt")
        return [
            {
                "interruptResponse": {
                    "interruptId": review["interrupt_id"],
                    "response": self.resume_response(review),
                }
            }
        ]
