"""Small host-runtime helpers shared by the executable notebooks."""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv


_SESSION_PREFIX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def load_environment(
    *,
    required: Sequence[str] = (),
    env_path: str | Path | None = None,
    override: bool = True,
) -> dict[str, str]:
    """Load an optional dotenv file and return only named, required values.

    Credentials remain host-side. Error messages name missing variables but never
    include their values.
    """

    os.environ.setdefault("PYDANTIC_DISABLE_PLUGINS", "1")
    os.environ.setdefault("STRANDS_ENABLE_THINKING", "0")
    if env_path is None:
        env_path = Path.cwd() / ".env"
    load_dotenv(Path(env_path).expanduser(), override=override)
    logging.getLogger("strands.models.openai").setLevel(logging.ERROR)

    missing = [name for name in required if not os.getenv(name)]
    if missing:
        raise RuntimeError("Set these required environment variables: " + ", ".join(missing))
    return {name: os.environ[name] for name in required}


def new_session_id(prefix: str) -> str:
    """Create a collision-resistant identifier with a bounded readable prefix."""

    if not _SESSION_PREFIX.fullmatch(prefix):
        raise ValueError("session prefix must contain only letters, numbers, '_' or '-'")
    return f"{prefix}-{uuid4().hex}"


class ToolTrace:
    """Collect each declared tool name once from Strands callback events."""

    def __init__(self, allowed_tool_names: Collection[str]) -> None:
        self.allowed_tool_names = frozenset(allowed_tool_names)
        self.names: list[str] = []

    def __call__(self, **event: Any) -> None:
        current_tool = event.get("current_tool_use")
        name = current_tool.get("name") if isinstance(current_tool, dict) else None
        if name in self.allowed_tool_names and name not in self.names:
            self.names.append(name)
