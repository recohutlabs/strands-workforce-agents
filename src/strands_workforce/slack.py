"""Slack Socket Mode transport for persisted workforce approvals."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from html import escape
from typing import Any

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from .approvals import ApprovalStore


_BOLT_ENV_LOCK = threading.Lock()


def _mrkdwn(value: Any, *, limit: int = 2800) -> str:
    """Escape Slack control markup before rendering model or database text."""

    return escape(str(value), quote=False)[:limit]


def parse_tool_prompt(prompt: str) -> dict[str, str]:
    """Extract the proposed write from a Strands intervention prompt."""

    marker = "Input: "
    if marker not in prompt:
        raise ValueError("The review prompt does not contain tool input")
    try:
        payload = json.loads(prompt.split(marker, 1)[1])
    except json.JSONDecodeError as error:
        raise ValueError("The review prompt contains invalid tool input") from error
    if not isinstance(payload, dict):
        raise ValueError("The review prompt tool input must be an object")
    required = ("task_id", "employee_id", "rationale")
    missing = [name for name in required if not str(payload.get(name, "")).strip()]
    if missing:
        raise ValueError(f"Missing review fields: {', '.join(missing)}")
    return {name: str(payload[name]).strip() for name in required}


def decision_approves(response: Any, **_: Any) -> bool:
    """Allow a write only for the explicit structured approval value."""

    return (
        isinstance(response, dict)
        and response.get("decision") == "approve"
        and bool(str(response.get("review_id", "")).strip())
    )


def _build_static_token_app(bot_token: str) -> App:
    """Build a single-workspace Bolt app without ambient OAuth auto-configuration."""

    if not bot_token:
        raise ValueError("Slack bot token is required")
    with _BOLT_ENV_LOCK:
        oauth_env = {
            name: os.environ.pop(name)
            for name in ("SLACK_CLIENT_ID", "SLACK_CLIENT_SECRET")
            if name in os.environ
        }
        try:
            return App(token=bot_token)
        finally:
            os.environ.update(oauth_env)


@dataclass
class _PendingDecision:
    review_id: str
    task_id: str
    employee_id: str
    event: threading.Event = field(default_factory=threading.Event)
    response: dict[str, Any] | None = None


class SlackApprovalBridge:
    """Deliver reviews by DM and pass authorized button decisions to ApprovalStore."""

    APPROVE_ACTION = "workforce_review_approve"
    REJECT_ACTION = "workforce_review_reject"
    REJECT_MODAL = "workforce_review_reject_modal"

    def __init__(
        self,
        *,
        approvals: ApprovalStore,
        bot_token: str,
        app_token: str,
        approver_user_id: str,
        timeout_seconds: int = 600,
    ) -> None:
        if not bot_token or not app_token or not approver_user_id:
            raise ValueError("Slack bot token, app token, and approver user id are required")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.approvals = approvals
        self.app_token = app_token
        self.approver_user_id = approver_user_id
        self.timeout_seconds = timeout_seconds
        self.app = _build_static_token_app(bot_token)
        self.handler: SocketModeHandler | None = None
        self._lock = threading.Lock()
        self._pending: dict[str, _PendingDecision] = {}
        self._approved_by_proposal: dict[tuple[str, str], str] = {}
        self._parent_by_task: dict[str, str] = {}
        self._active_task_id: str | None = None
        self._proposal_used = False
        self._last_decision: dict[str, Any] | None = None
        self._register_handlers()

    @classmethod
    def from_environment(
        cls,
        *,
        approvals: ApprovalStore,
        timeout_seconds: int = 600,
    ) -> "SlackApprovalBridge":
        return cls(
            approvals=approvals,
            bot_token=os.getenv("SLACK_BOT_TOKEN", ""),
            app_token=os.getenv("SLACK_APP_TOKEN", ""),
            approver_user_id=os.getenv("SLACK_APPROVER_USER_ID", ""),
            timeout_seconds=timeout_seconds,
        )

    def _register_handlers(self) -> None:
        self.app.action(self.APPROVE_ACTION)(self._handle_approve)
        self.app.action(self.REJECT_ACTION)(self._handle_reject)
        self.app.view(self.REJECT_MODAL)(self._handle_reject_submission)

    def start(self) -> None:
        """Connect Socket Mode without blocking the notebook kernel."""

        if self.handler is not None:
            return
        self.handler = SocketModeHandler(self.app, self.app_token)
        self.handler.connect()

    def stop(self) -> None:
        if self.handler is not None:
            self.handler.disconnect()
            self.handler = None

    def begin_run(self, task_id: str, *, parent_review_id: str | None = None) -> None:
        """Scope one model run to one proposal for one task."""

        with self._lock:
            self._active_task_id = task_id
            self._proposal_used = False
            self._last_decision = None
            if parent_review_id is None:
                self._parent_by_task.pop(task_id, None)
            else:
                self._parent_by_task[task_id] = parent_review_id

    def _claim_proposal(self, task_id: str) -> None:
        with self._lock:
            if self._active_task_id != task_id:
                raise RuntimeError(f"This run is scoped to {self._active_task_id}, not {task_id}")
            if self._proposal_used:
                raise RuntimeError("Only one proposal is allowed in a model run")
            self._proposal_used = True

    @property
    def last_decision(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._last_decision) if self._last_decision else None

    def consume_approved_review(self, task_id: str, employee_id: str) -> str | None:
        with self._lock:
            return self._approved_by_proposal.pop((task_id, employee_id), None)

    def request_review(
        self,
        task_id: str,
        employee_id: str,
        rationale: str,
        *,
        parent_review_id: str | None = None,
        session_id: str,
        tool_use_id: str,
    ) -> dict[str, Any]:
        """Persist and deliver a durable review without blocking the Agent invocation."""

        self._claim_proposal(task_id)
        review = self.approvals.create_review(
            task_id,
            employee_id,
            rationale,
            parent_review_id=parent_review_id,
            session_id=session_id,
            tool_use_id=tool_use_id,
        )
        if review.get("slack_channel_id") and review.get("slack_message_ts"):
            return review
        return self._deliver(review, durable=True)

    def ask(self, prompt: str, **_: Any) -> dict[str, Any]:
        """Strands HITL callback: send buttons, wait once, then return the persisted decision."""

        proposal = parse_tool_prompt(prompt)
        self._claim_proposal(proposal["task_id"])
        with self._lock:
            parent_review_id = self._parent_by_task.pop(proposal["task_id"], None)
        review = self.approvals.create_review(
            proposal["task_id"],
            proposal["employee_id"],
            proposal["rationale"],
            parent_review_id=parent_review_id,
        )
        pending = _PendingDecision(
            review_id=review["review_id"],
            task_id=review["task_id"],
            employee_id=review["proposed_employee_id"],
        )
        with self._lock:
            self._pending[review["review_id"]] = pending
        try:
            self._deliver(review, durable=False)
            decided = pending.event.wait(self.timeout_seconds)
        finally:
            with self._lock:
                self._pending.pop(review["review_id"], None)

        if not decided:
            expired = self.approvals.expire(review["review_id"], "Slack approval timed out")
            response = {
                "decision": "reject",
                "feedback": "Slack approval timed out",
                "replan_requested": False,
                "review_id": review["review_id"],
                "review": expired,
            }
        else:
            response = pending.response or {
                "decision": "reject",
                "feedback": "Slack approval returned no decision",
                "replan_requested": False,
                "review_id": review["review_id"],
            }
        with self._lock:
            self._last_decision = response
            if response["decision"] == "approve":
                self._approved_by_proposal[(pending.task_id, pending.employee_id)] = review[
                    "review_id"
                ]
        return response

    def _deliver(self, review: dict[str, Any], *, durable: bool) -> dict[str, Any]:
        try:
            channel = self.app.client.conversations_open(users=self.approver_user_id)["channel"][
                "id"
            ]
            suffix = " The saved run will resume after this decision." if durable else ""
            message = self.app.client.chat_postMessage(
                channel=channel,
                text=(
                    f"Approve assigning {_mrkdwn(review['task_id'], limit=200)} to "
                    f"{_mrkdwn(review['employee_name'], limit=200)}?{suffix}"
                ),
                blocks=self.review_blocks(review),
            )
            return self.approvals.attach_slack_receipt(
                review["review_id"], channel_id=channel, message_ts=message["ts"]
            )
        except Exception:
            self.approvals.expire(review["review_id"], "Slack delivery failed")
            raise

    def mark_execution(self, review_id: str, result: dict[str, Any]) -> None:
        review = self.approvals.get_review(review_id)
        if result["status"] in {"executed", "already_executed"}:
            text = (
                f"Approved and assigned {_mrkdwn(review['task_id'], limit=200)} to "
                f"{_mrkdwn(review['employee_name'], limit=200)}."
            )
        else:
            text = f"Approved, but the assignment was blocked: {result['status']}."
        self._replace_message(review, text)

    def _handle_approve(self, ack: Any, body: dict[str, Any], client: Any) -> None:
        ack()
        review_id = body["actions"][0]["value"]
        result = self.approvals.decide(
            review_id,
            reviewer_user_id=body["user"]["id"],
            expected_reviewer_user_id=self.approver_user_id,
            decision="approve",
        )
        if result["status"] == "denied":
            client.chat_postMessage(
                channel=body["channel"]["id"], text="This review is not assigned to you."
            )
            return
        if result["status"] != "approved":
            return
        self._resolve(
            review_id,
            {
                "decision": "approve",
                "feedback": "",
                "replan_requested": False,
                "review_id": review_id,
                "review": result,
            },
        )
        self._replace_message(result, "Approved. Revalidating before execution…")

    def _handle_reject(self, ack: Any, body: dict[str, Any], client: Any) -> None:
        ack()
        if body["user"]["id"] != self.approver_user_id:
            client.chat_postMessage(
                channel=body["channel"]["id"], text="This review is not assigned to you."
            )
            return
        review_id = body["actions"][0]["value"]
        client.views_open(trigger_id=body["trigger_id"], view=self.rejection_modal(review_id))

    def _handle_reject_submission(self, ack: Any, body: dict[str, Any], client: Any) -> None:
        ack()
        review_id = body["view"]["private_metadata"]
        values = body["view"]["state"]["values"]
        feedback = str(values["feedback_block"]["feedback"].get("value") or "").strip()
        selected = values["next_action_block"]["next_action"].get("selected_option") or {}
        result = self.approvals.decide(
            review_id,
            reviewer_user_id=body["user"]["id"],
            expected_reviewer_user_id=self.approver_user_id,
            decision="reject",
            feedback=feedback,
            replan_requested=selected.get("value") == "replan",
        )
        if result["status"] == "denied":
            return
        if result["status"] != "rejected":
            return
        response = {
            "decision": "reject",
            "feedback": feedback,
            "replan_requested": result["replan_allowed"],
            "review_id": review_id,
            "review": result,
        }
        self._resolve(review_id, response)
        suffix = (
            "The agent may propose one alternative."
            if result["replan_allowed"]
            else "The task remains unassigned."
        )
        self._replace_message(result, f"Rejected. {suffix}")

    def _resolve(self, review_id: str, response: dict[str, Any]) -> None:
        with self._lock:
            pending = self._pending.get(review_id)
            if pending is None or pending.event.is_set():
                return
            pending.response = response
            pending.event.set()

    @classmethod
    def review_blocks(cls, review: dict[str, Any]) -> list[dict[str, Any]]:
        task_id = _mrkdwn(review["task_id"], limit=1800)
        employee_name = _mrkdwn(review["employee_name"], limit=1800)
        rationale = _mrkdwn(review["rationale"])
        return [
            {"type": "header", "text": {"type": "plain_text", "text": "Task allocation review"}},
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Task*\n{task_id}"},
                    {
                        "type": "mrkdwn",
                        "text": f"*Recommended employee*\n{employee_name}",
                    },
                ],
            },
            {"type": "section", "text": {"type": "mrkdwn", "text": f"*Rationale*\n{rationale}"}},
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Approve"},
                        "style": "primary",
                        "action_id": cls.APPROVE_ACTION,
                        "value": review["review_id"],
                    },
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Reject"},
                        "style": "danger",
                        "action_id": cls.REJECT_ACTION,
                        "value": review["review_id"],
                    },
                ],
            },
        ]

    @classmethod
    def rejection_modal(cls, review_id: str) -> dict[str, Any]:
        return {
            "type": "modal",
            "callback_id": cls.REJECT_MODAL,
            "private_metadata": review_id,
            "title": {"type": "plain_text", "text": "Reject allocation"},
            "submit": {"type": "plain_text", "text": "Submit"},
            "close": {"type": "plain_text", "text": "Cancel"},
            "blocks": [
                {
                    "type": "input",
                    "block_id": "feedback_block",
                    "label": {"type": "plain_text", "text": "Why are you rejecting it?"},
                    "element": {
                        "type": "plain_text_input",
                        "action_id": "feedback",
                        "multiline": True,
                    },
                },
                {
                    "type": "input",
                    "block_id": "next_action_block",
                    "label": {"type": "plain_text", "text": "What should happen next?"},
                    "element": {
                        "type": "radio_buttons",
                        "action_id": "next_action",
                        "initial_option": {
                            "text": {"type": "plain_text", "text": "Try another employee"},
                            "value": "replan",
                        },
                        "options": [
                            {
                                "text": {"type": "plain_text", "text": "Try another employee"},
                                "value": "replan",
                            },
                            {
                                "text": {"type": "plain_text", "text": "Close without assignment"},
                                "value": "close",
                            },
                        ],
                    },
                },
            ],
        }

    def _replace_message(self, review: dict[str, Any], text: str) -> None:
        channel_id = review.get("slack_channel_id")
        message_ts = review.get("slack_message_ts")
        if not channel_id or not message_ts:
            return
        self.app.client.chat_update(
            channel=channel_id,
            ts=message_ts,
            text=text,
            blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": text}}],
        )
