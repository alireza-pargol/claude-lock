"""The help behind every "?": one file (help.json) for the desktop apps, the terminal UI and the phone."""
from __future__ import annotations

import json
from pathlib import Path

from . import files

HELP = json.loads(files.read_text(Path(__file__).with_name("help.json")))
TOPICS: dict[str, dict] = HELP["topics"]
LINKS: dict[str, str] = HELP["links"]
QUICK_START = HELP["docs"] + "start/quick-start.md"
GET_THRONE = "Get Throne"          # what the big button says while Throne is not there


def doc_url(key: str) -> str:
    """The page of the guide that says more."""
    return HELP["docs"] + TOPICS[key]["doc"]
