"""Writes every step of a run to a file, so you can see what the agent did and why."""
import json
from datetime import datetime
from pathlib import Path

# Traces contain resume text, so this folder is listed in .gitignore.
RUNS_FOLDER = Path(__file__).resolve().parent.parent / "agent_runs"


class Trace:
    def __init__(self, folder=RUNS_FOLDER):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / f"{datetime.now():%Y%m%d-%H%M%S-%f}.jsonl"

    def log(self, event, **details):
        entry = {"time": datetime.now().isoformat(timespec="seconds"), "event": event, **details}
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")


class MemoryTrace:
    """Same as Trace but keeps the steps in a list. Used by the web server, which
    should not write resume text to disk."""

    def __init__(self):
        self.events = []

    def log(self, event, **details):
        self.events.append({"event": event, **details})
