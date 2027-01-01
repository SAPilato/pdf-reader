"""Small saved files, in the .pdf-reader folder on this computer."""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

# Checks and tests use another folder, so your own files stay as they are
FOLDER = Path(os.environ.get("PDF_READER_FOLDER") or Path.home() / ".pdf-reader")


def write(path: Path, data: dict, compact: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write next to it first, so a crash cannot leave half a file
    draft = path.with_suffix(".tmp")
    text = json.dumps(data, indent=None if compact else 2, ensure_ascii=False)
    draft.write_text(text, encoding="utf-8")
    os.replace(draft, path)


def read(path: Path, use: Callable[[dict], None]) -> str | None:
    """Give the saved data to `use`. If it is broken, keep the file aside and
    return its new name."""
    if not path.exists():
        return None
    try:
        use(json.loads(path.read_text(encoding="utf-8")))
        return None
    except Exception:
        log.exception("could not read %s", path)
        aside = path.with_name(f"{path.stem}.broken-{int(time.time())}.json")
        path.replace(aside)
        return aside.name
