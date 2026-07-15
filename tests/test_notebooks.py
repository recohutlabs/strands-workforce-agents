from __future__ import annotations

import json
import re
from pathlib import Path

import nbformat


ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK_DIR = ROOT / "notebooks"
EXPECTED = [
    "01-task-allocation.ipynb",
    "02-slack-hitl.ipynb",
    "03-durable-approval.ipynb",
    "04-skill-development-loop.ipynb",
]


def _read(name: str):
    return nbformat.read(NOTEBOOK_DIR / name, as_version=4)


def test_public_manifest_is_exactly_the_validated_one_to_four_series():
    assert sorted(path.name for path in NOTEBOOK_DIR.glob("*.ipynb")) == EXPECTED
    campaign_root = ROOT.parent.resolve()
    assert ROOT.resolve().is_relative_to(campaign_root)


def test_notebooks_are_public_safe_and_reproducible():
    forbidden = re.compile(
        r"/Users/|/opt/|/private/|/var/folders/|xox[baprs]-|RECOX_|GLM_|"
        r"notebook[ -]?5|agent_platform|utils\.memory|sqlite:",
        re.IGNORECASE,
    )
    private_id = re.compile(r"\b[UD][A-Z0-9]{8,}\b")
    for name in EXPECTED:
        notebook = _read(name)
        payload = json.dumps(notebook, ensure_ascii=False)
        assert not forbidden.search(payload), f"private or out-of-scope content in {name}"
        assert not private_id.search(payload), f"private Slack identifier in {name}"
        assert notebook.metadata.kernelspec.name == "python3"
        assert notebook.metadata.kernelspec.display_name == "Python 3"
        assert all(
            output.output_type != "error"
            for cell in notebook.cells
            if cell.cell_type == "code"
            for output in cell.get("outputs", [])
        )
        counts = [
            cell.execution_count
            for cell in notebook.cells
            if cell.cell_type == "code" and cell.execution_count is not None
        ]
        assert counts == sorted(counts)
        assert len(counts) == len(set(counts))


def test_notebook_four_has_visible_run_then_observe_pairs_and_final_bts():
    notebook = _read("04-skill-development-loop.ipynb")
    tags = [tag for cell in notebook.cells for tag in cell.metadata.get("tags", [])]
    phases = [
        "task-skill",
        "allocation-1",
        "upskilling",
        "assessment-create",
        "assessment-evaluate",
        "employee-skill",
        "allocation-2",
    ]
    for phase in phases:
        run_index = tags.index(f"run-{phase}")
        observe_index = tags.index(f"observe-{phase}")
        assert observe_index == run_index + 1
    assert "employee-course-completion" in tags
    assert "employee-assessment-submission" in tags
    assert tags[-1] == "bts"


def test_notebook_four_uses_fresh_allocator_for_the_second_decision():
    notebook = _read("04-skill-development-loop.ipynb")
    source = "\n".join(cell.source for cell in notebook.cells)
    assert "build_allocation_agent" in source
    assert "allocation_agent_1 = build_allocation_agent" in source
    assert "allocation_agent_2 = build_allocation_agent" in source
    assert ".messages.clear()" not in source


def test_notebook_four_discovers_grading_work_from_persisted_state():
    notebook = _read("04-skill-development-loop.ipynb")
    source = "\n".join(cell.source for cell in notebook.cells)
    assert "list_submissions_ready_for_grading" in source
    assert "fresh_store = SkillDevelopmentStore(store.db_path)" in source
    assert "submission_ids_by_assessment" not in source


def test_notebook_two_uses_buttons_and_modal_without_text_polling():
    notebook = _read("02-slack-hitl.ipynb")
    source = "\n".join(cell.source for cell in notebook.cells)
    assert "SlackApprovalBridge" in source
    assert "workforce_review_approve" in source
    assert "workforce_review_reject" in source
    assert "im:history" not in source
    assert "parse_text_decision" not in source


def test_agent_specific_teaching_code_stays_in_notebooks():
    for name in EXPECTED:
        source = "\n".join(cell.source for cell in _read(name).cells)
        assert "Agent(" in source
        assert "@tool" in source
        assert "system_prompt" in source
    assert "BaseModel" in "\n".join(cell.source for cell in _read(EXPECTED[0]).cells)
