"""Whether the tests ran in a conversation, and how that ended. Only what is certain: a command whose end says
nothing about the tests (`pytest | tail`) is "unclear", and its output is shown instead."""
from __future__ import annotations

import json
import re
from pathlib import Path

SHELLS = ("Bash", "PowerShell")
EDITS = ("Edit", "MultiEdit", "Write", "NotebookEdit")
TAIL = 1500                                            # characters of the output that are kept
_BEFORE = (r"(?:[A-Za-z_]\w*=\S*\s+|(?:sudo|time|env|npx|bunx|xvfb-run|uv run|poetry run|pipenv run|hatch run|bundle exec|dbus-run-session)\s+(?:-{1,2}\S+\s+)*"
           r"|timeout\s+(?:-\S+\s+)*\S+\s+)*")
_TOOL = (r"(?:\S*/)?(?:pytest|py\.test|tox|nox|jest|vitest|rspec|phpunit|ctest)(?![\w.-])"
         r"|\S*python[\w.]*(?:\.exe)?\s+(?:-\w\s+)*(?:-m\s+(?:pytest|unittest|tox|nox)\b|(?:\S*/)?(?:tests?/\S+|test_\w+|\w+_test|manage)\.?\S*(?:\.py|\s+test)\b)"
         r"|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test\b|(?:npx\s+)?playwright\s+test\b|(?:\S*/)?(?:flutter|dart|deno|go|swift|dotnet|mix|rake|cargo)\s+(?:nextest\s+run|test)\b"
         r"|(?:\S*/)?gradlew?(?:\.bat)?\b[^\n]*\b\w*(?:[tT]est|check)\w*|(?:\S*/)?mvnw?\b[^\n]*\b(?:test|verify)\b|make\s+(?:-\S+\s+)*(?:test|check)\b")
_RUN = re.compile(rf"\s*\(*\s*{_BEFORE}(?:{_TOOL})")
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")


def _parts(command: str) -> list[str]:
    """The single commands of a line; what stands in quotes or in a here-document is no command."""
    command = re.split(r"<<-?\s*['\"]?\w", command)[0]
    return re.split(r"&&|\|\||[;|&\n]", _QUOTED.sub("''", command.replace("\\\n", " ")))


def is_test(command: str) -> bool:
    return any(_RUN.match(p) for p in _parts(command))


def _sure(command: str) -> bool:
    """The command ends well only when the tests did."""
    bare = _QUOTED.sub("''", command.replace("\\\n", " ").strip())
    bare = re.sub(r"\d?>&\d|&>", ">", bare)            # not the & of the background
    return not re.search(r"\|\||[;|\n]|(?<!&)&(?!&)|<<", bare)


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(str(x.get("text", "")) for x in content if isinstance(x, dict)) if isinstance(content, list) else ""


def last(path: Path | None) -> dict | None:
    """{"state": ok|failed|unclear|running, "command", "output", "stale"} of the last run; stale: files were edited
    after it. None: no run is known."""
    if not path:
        return None
    found, use = None, ""
    try:
        with path.open("rb") as f:
            for ln in f:
                if b'"tool_use"' not in ln and b'"tool_result"' not in ln:
                    continue
                try:
                    d = json.loads(ln)
                    content = d["message"]["content"]
                except (ValueError, KeyError, TypeError):
                    continue
                for x in content if isinstance(content, list) else ():
                    if not isinstance(x, dict):
                        continue
                    asked = x.get("input") if isinstance(x.get("input"), dict) else {}
                    if x.get("type") == "tool_use" and x.get("name") in EDITS and found:
                        found["stale"] = True
                    elif x.get("type") == "tool_use" and x.get("name") in SHELLS and is_test(str(asked.get("command", ""))):
                        command = str(asked["command"]).strip()
                        use = x.get("id", "")
                        found = {"state": "running", "command": command[:400], "output": "", "stale": False,
                                 "sure": _sure(command) and not asked.get("run_in_background")}
                    elif x.get("type") == "tool_result" and found and use and x.get("tool_use_id") == use:
                        found["output"] = _text(x.get("content")).strip()[-TAIL:]
                        found["state"] = ("unclear" if not found["sure"] else "failed" if x.get("is_error") else "ok")
    except OSError:
        return None
    if found:
        found.pop("sure")
    return found
