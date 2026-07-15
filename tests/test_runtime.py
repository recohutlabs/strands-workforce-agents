from __future__ import annotations

import os

import pytest

from strands_workforce.runtime import ToolTrace, load_environment, new_session_id


def test_load_environment_reports_missing_names_without_values(monkeypatch, tmp_path):
    monkeypatch.delenv("PUBLIC_DEMO_TOKEN", raising=False)

    with pytest.raises(RuntimeError, match="PUBLIC_DEMO_TOKEN") as error:
        load_environment(required=("PUBLIC_DEMO_TOKEN",), env_path=tmp_path / "missing.env")

    assert "super-secret" not in str(error.value)


def test_load_environment_uses_generic_model_and_slack_names(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "OPENAI_API_KEY=test-key\n"
        "SLACK_BOT_TOKEN=test-slack-bot-token\n"
        "SLACK_APP_TOKEN=xapp-test\n"
        "SLACK_APPROVER_USER_ID=U-APPROVER\n",
        encoding="utf-8",
    )
    for name in (
        "OPENAI_API_KEY",
        "SLACK_BOT_TOKEN",
        "SLACK_APP_TOKEN",
        "SLACK_APPROVER_USER_ID",
    ):
        monkeypatch.delenv(name, raising=False)

    loaded = load_environment(
        required=(
            "OPENAI_API_KEY",
            "SLACK_BOT_TOKEN",
            "SLACK_APP_TOKEN",
            "SLACK_APPROVER_USER_ID",
        ),
        env_path=env_file,
    )

    assert loaded == {
        "OPENAI_API_KEY": "test-key",
        "SLACK_BOT_TOKEN": "test-slack-bot-token",
        "SLACK_APP_TOKEN": "xapp-test",
        "SLACK_APPROVER_USER_ID": "U-APPROVER",
    }
    assert os.environ["STRANDS_ENABLE_THINKING"] == "0"


def test_session_ids_and_tool_trace_are_bounded_to_declared_tools():
    session_id = new_session_id("review")
    trace = ToolTrace(("read_record", "publish_record"))

    trace(current_tool_use={"name": "read_record"})
    trace(current_tool_use={"name": "read_record"})
    trace(current_tool_use={"name": "undeclared"})

    assert session_id.startswith("review-")
    assert trace.names == ["read_record"]
