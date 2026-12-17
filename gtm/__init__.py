"""GTM agent: Claude reads company pages, code checks every quote, scores and ranks."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class GTMError(Exception):
    """An error whose message is safe to show. cost=None means the cost is unknown."""

    def __init__(self, message, cost=0.0):
        super().__init__(message)
        self.cost = cost


class StopRun(GTMError):
    """No further Claude calls make sense (not installed, not signed in, cost limit)."""


def save_text(path, text):
    """Write a text file atomically, creating parent folders."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def save_json(path, data):
    """Write JSON atomically."""
    save_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def load_json(path):
    """Read a JSON file, or raise a GTMError that names the file."""
    path = Path(path)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise GTMError("could not read %s: %s" % (path.name, e))
