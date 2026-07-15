from __future__ import annotations

import os
import threading
from unittest.mock import Mock, patch

from strands_workforce.approvals import ApprovalStore
from strands_workforce.slack import (
    SlackApprovalBridge,
    _build_static_token_app,
    decision_approves,
    parse_tool_prompt,
)


def _add_review_task(store):
    store.add_task(
        task_id="TASK-SLACK",
        title="Review SQL controls",
        description="Review SQL controls before release.",
        priority="high",
        due_in_days=7,
        estimated_hours=8,
        requirements=[("SQL", 3, 1.0)],
    )


def _bridge_without_bolt(approvals: ApprovalStore) -> SlackApprovalBridge:
    bridge = SlackApprovalBridge.__new__(SlackApprovalBridge)
    bridge.approvals = approvals
    bridge.approver_user_id = "U-APPROVER"
    bridge.app = Mock()
    bridge._pending = {}
    bridge._lock = threading.Lock()
    bridge._approved_by_proposal = {}
    bridge._parent_by_task = {}
    bridge._active_task_id = None
    bridge._proposal_used = False
    bridge._last_decision = None
    return bridge


def test_static_token_app_cannot_be_hijacked_by_ambient_bolt_oauth_environment():
    fake_app = Mock()

    def construct_app(*, token: str):
        assert token == "test-slack-bot-token"
        assert "SLACK_CLIENT_ID" not in os.environ
        assert "SLACK_CLIENT_SECRET" not in os.environ
        return fake_app

    with patch.dict(
        os.environ,
        {"SLACK_CLIENT_ID": "client-id", "SLACK_CLIENT_SECRET": "client-secret"},
        clear=False,
    ):
        with patch("strands_workforce.slack.App", side_effect=construct_app):
            result = _build_static_token_app("test-slack-bot-token")

        assert os.environ["SLACK_CLIENT_ID"] == "client-id"
        assert os.environ["SLACK_CLIENT_SECRET"] == "client-secret"
    assert result is fake_app


def test_tool_prompt_and_decision_require_explicit_structured_values():
    proposal = parse_tool_prompt(
        'Tool "assign_task" requires human approval. Input: '
        '{"task_id":"TASK-SLACK","employee_id":"E-101","rationale":"Best eligible fit"}'
    )

    assert proposal == {
        "task_id": "TASK-SLACK",
        "employee_id": "E-101",
        "rationale": "Best eligible fit",
    }
    assert decision_approves({"decision": "approve", "review_id": "review-1"}) is True
    assert decision_approves({"decision": "approve"}) is False
    assert decision_approves({"decision": "approved", "review_id": "review-1"}) is False
    assert decision_approves("approve") is False


def test_slack_surface_is_buttons_plus_required_feedback_modal_only():
    review = {
        "review_id": "review-1",
        "task_id": "TASK-SLACK",
        "employee_name": "Rohan Mehta",
        "rationale": "Best eligible fit",
    }
    blocks = SlackApprovalBridge.review_blocks(review)
    actions = blocks[-1]["elements"]
    modal = SlackApprovalBridge.rejection_modal("review-1")

    assert [(item["text"]["text"], item["value"]) for item in actions] == [
        ("Approve", "review-1"),
        ("Reject", "review-1"),
    ]
    assert modal["private_metadata"] == "review-1"
    assert modal["blocks"][0]["type"] == "input"
    assert modal["blocks"][0].get("optional", False) is False
    assert not hasattr(SlackApprovalBridge, "_poll_text_decision")


def test_slack_blocks_escape_model_supplied_markup():
    blocks = SlackApprovalBridge.review_blocks(
        {
            "review_id": "review-1",
            "task_id": "TASK-1 <@U-OTHER>",
            "employee_name": "Rohan & team",
            "rationale": "Notify <!channel> and open <https://attacker.example|this link>",
        }
    )

    rendered = str(blocks)
    assert "<@U-OTHER>" not in rendered
    assert "<!channel>" not in rendered
    assert "<https://attacker.example" not in rendered
    assert "&lt;@U-OTHER&gt;" in rendered


def test_unauthorized_button_click_cannot_change_the_authoritative_review(allocation_store):
    _add_review_task(allocation_store)
    approvals = ApprovalStore(allocation_store)
    review = approvals.create_review("TASK-SLACK", "E-101", "Best eligible fit")
    bridge = _bridge_without_bolt(approvals)
    ack = Mock()
    client = Mock()

    bridge._handle_approve(
        ack,
        {
            "actions": [{"value": review["review_id"]}],
            "user": {"id": "U-OTHER"},
            "channel": {"id": "D-CHANNEL"},
        },
        client,
    )

    ack.assert_called_once_with()
    assert approvals.get_review(review["review_id"])["status"] == "pending"
    client.chat_postMessage.assert_called_once()


def test_reject_modal_persists_feedback_and_one_replan_choice(allocation_store):
    _add_review_task(allocation_store)
    approvals = ApprovalStore(allocation_store)
    review = approvals.create_review("TASK-SLACK", "E-101", "Best eligible fit")
    bridge = _bridge_without_bolt(approvals)
    ack = Mock()
    client = Mock()

    bridge._handle_reject_submission(
        ack,
        {
            "view": {
                "private_metadata": review["review_id"],
                "state": {
                    "values": {
                        "feedback_block": {"feedback": {"value": "Use lower workload."}},
                        "next_action_block": {
                            "next_action": {"selected_option": {"value": "replan"}}
                        },
                    }
                },
            },
            "user": {"id": "U-APPROVER"},
        },
        client,
    )

    persisted = approvals.get_review(review["review_id"])
    assert persisted["status"] == "rejected"
    assert persisted["feedback"] == "Use lower workload."
    assert persisted["replan_allowed"] is True


def test_durable_delivery_delegates_persistence_to_approval_store(allocation_store):
    _add_review_task(allocation_store)
    approvals = ApprovalStore(allocation_store)
    bridge = _bridge_without_bolt(approvals)
    bridge.app.client.conversations_open.return_value = {"channel": {"id": "D-CHANNEL"}}
    bridge.app.client.chat_postMessage.return_value = {"ts": "171234.567"}
    bridge.begin_run("TASK-SLACK")

    review = bridge.request_review(
        "TASK-SLACK",
        "E-101",
        "Best eligible fit",
        session_id="session-1",
        tool_use_id="tool-use-1",
    )

    assert review["status"] == "pending"
    assert review["slack_channel_id"] == "D-CHANNEL"
    assert review["slack_message_ts"] == "171234.567"
    assert approvals.find_for_session("session-1")["review_id"] == review["review_id"]
