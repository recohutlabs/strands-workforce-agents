"""Fail CI when a public notebook is stale, private, malformed, or structurally incomplete."""

from __future__ import annotations

import json
import re
from pathlib import Path

import nbformat


ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK_DIR = ROOT / "notebooks"
EXPECTED = {
    "01-task-allocation.ipynb",
    "02-slack-hitl.ipynb",
    "03-durable-approval.ipynb",
    "04-skill-development-loop.ipynb",
}
FORBIDDEN = re.compile(
    r"/Users/|/opt/|/private/|/var/folders/|xox[baprs]-|RECOX_|GLM_|"
    r"notebook[ -]?5|agent_platform|utils\.memory|sqlite:",
    re.IGNORECASE,
)
PRIVATE_ID = re.compile(r"\b[UD][A-Z0-9]{8,}\b")


def check_notebook(path: Path) -> list[str]:
    errors: list[str] = []
    notebook = nbformat.read(path, as_version=4)
    nbformat.validate(notebook)
    if FORBIDDEN.search(json.dumps(notebook, ensure_ascii=False)):
        errors.append("contains private or out-of-scope content")
    if PRIVATE_ID.search(json.dumps(notebook, ensure_ascii=False)):
        errors.append("contains a private Slack identifier")
    if notebook.metadata.kernelspec.name != "python3":
        errors.append("does not use the generic python3 kernel")
    code_cells = [cell for cell in notebook.cells if cell.cell_type == "code"]
    for index, cell in enumerate(code_cells):
        try:
            compile(cell.source, f"{path.name}:code-cell-{index}", "exec")
        except SyntaxError as error:
            errors.append(f"code cell {index} has invalid Python: {error.msg}")
        if any(output.output_type == "error" for output in cell.get("outputs", [])):
            errors.append(f"code cell {index} contains an error output")
    counts = [cell.execution_count for cell in code_cells if cell.execution_count is not None]
    if counts != sorted(counts) or len(counts) != len(set(counts)):
        errors.append("execution counts are not strictly monotonic")
    return errors


def main() -> int:
    actual = {path.name for path in NOTEBOOK_DIR.glob("*.ipynb")}
    problems: list[str] = []
    if actual != EXPECTED:
        problems.append(f"manifest mismatch: expected {sorted(EXPECTED)}, got {sorted(actual)}")
    for name in sorted(actual & EXPECTED):
        problems.extend(f"{name}: {error}" for error in check_notebook(NOTEBOOK_DIR / name))
    if problems:
        print("Notebook checks failed:")
        for problem in problems:
            print(f"- {problem}")
        return 1
    print(f"Notebook checks passed: {len(EXPECTED)} notebooks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
