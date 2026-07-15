"""Coalesce token-sized stream chunks after a live notebook execution."""

from __future__ import annotations

import sys
from pathlib import Path

import nbformat


def normalize(path: Path) -> None:
    notebook = nbformat.read(path, as_version=4)
    for cell in notebook.cells:
        if cell.cell_type != "code":
            continue
        outputs = []
        for output in cell.get("outputs", []):
            if (
                output.output_type == "stream"
                and output.get("name") == "stderr"
                and "logfire-plugin" in output.get("text", "")
            ):
                continue
            if (
                output.output_type == "stream"
                and outputs
                and outputs[-1].output_type == "stream"
                and outputs[-1].name == output.name
            ):
                outputs[-1].text += output.text
            else:
                outputs.append(output)
        cell.outputs = outputs
    nbformat.write(notebook, path)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: normalize_notebook_outputs.py NOTEBOOK [NOTEBOOK ...]")
    for argument in sys.argv[1:]:
        normalize(Path(argument))
