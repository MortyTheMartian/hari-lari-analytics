"""The text of a report: plain text per block of `outputs.text`, one `.txt` file each.

The builder writes each block with `{{ files_url }}` still in it (the link exists only after the
sink published the files); the deliver step fills it in (`distribution.message`).
"""

from __future__ import annotations

from pathlib import Path


def write_text(path: Path, text: str) -> Path:
    path.write_text(text + "\n")
    return path
