from __future__ import annotations

import os
from datetime import date

import pytest

os.environ.setdefault("PYDANTIC_DISABLE_PLUGINS", "1")

from strands_workforce.allocation import AllocationStore  # noqa: E402


@pytest.fixture
def allocation_store(tmp_path):
    store = AllocationStore(tmp_path / "allocation.db", as_of=date(2026, 7, 15))
    store.reset_demo()
    return store
