"""The only place that starts Claude (through the Claude Code program)."""
import json
import os
import shutil
import subprocess
import tempfile
import time

from gtm import GTMError, StopRun


def _find():
    found = shutil.which("claude")
    if found:
        return found
    fallback = os.path.expanduser("~/.local/bin/claude")
    if os.path.exists(fallback):
        return fallback
    raise StopRun("Claude Code is not installed.")


def ask(prompt, system, schema, model, max_usd, timeout=300):
    """One Claude call. Returns {"data", "cost_usd", "seconds", "model"}."""
    exe = _find()
    args = [exe, "-p", "--output-format", "json", "--json-schema", json.dumps(schema),
            "--tools", "", "--no-session-persistence", "--strict-mcp-config",
            "--setting-sources", "", "--system-prompt", system, "--model", model,
            "--max-budget-usd", str(max_usd)]
    start = time.monotonic()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(args, input=prompt, capture_output=True, text=True,
                                  encoding="utf-8", timeout=timeout, cwd=tmp)
    except subprocess.TimeoutExpired:
        raise GTMError("Claude took longer than %s seconds and was stopped." % timeout, cost=None)
    except OSError as e:
        raise StopRun("Claude Code could not be started: %s" % e)
    seconds = round(time.monotonic() - start, 1)
    out = proc.stdout or ""
    try:
        reply = json.loads(out)
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        raise GTMError("Claude Code gave no readable reply: "
                       + ((proc.stderr or "").strip() or out.strip())[:300], cost=None)
    cost = reply.get("total_cost_usd")
    cost = cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None
    result = reply.get("result")
    result_text = result if isinstance(result, str) else ""
    subtype = str(reply.get("subtype") or "")
    if reply.get("api_error") == "no_credential" or "not logged in" in result_text.lower():
        raise StopRun('Claude Code is not signed in. Open Terminal, run "claude", type /login, '
                      "then run this command again from Terminal.")
    if subtype == "error_max_budget_usd":
        raise GTMError("Stopped at the cost limit of $%s for one call. Spent $%s."
                       % (max_usd, "%.2f" % cost if cost is not None else "unknown"), cost=cost)
    if reply.get("stop_reason") == "refusal":
        raise GTMError("Claude declined this request.", cost=cost)
    if reply.get("is_error") or subtype.startswith("error") or proc.returncode != 0:
        raise GTMError(("Claude call failed: " + (result_text or subtype or "unknown error"))[:300], cost=cost)
    data = reply.get("structured_output")
    if not isinstance(data, dict):
        try:
            data = json.loads(result_text)
        except ValueError:
            data = None
    if not isinstance(data, dict):
        raise GTMError("Claude's reply was not in the expected format.", cost=cost)
    return {"data": data, "cost_usd": cost, "seconds": seconds, "model": model}


class Budget:
    """Keeps the total cost, time and number of Claude calls for one command."""

    def __init__(self, limit):
        self.limit = limit
        self.spent = 0.0
        self.calls = 0
        self.seconds = 0.0
        self.unknown_cost = 0

    def ask(self, prompt, system, schema, model, max_usd=0.50):
        """Call Claude within what is left of the total limit."""
        cap = min(max_usd, self.limit - self.spent)
        if cap < 0.02:
            raise StopRun("Stopped at the total cost limit of $%.2f. Raise it with --max-cost." % self.limit)
        start = time.monotonic()
        try:
            reply = ask(prompt, system, schema, model, cap)
        except StopRun:
            raise
        except GTMError as e:
            self._add(e.cost, cap, time.monotonic() - start)
            raise
        self._add(reply["cost_usd"], cap, reply["seconds"])
        return reply

    def _add(self, cost, cap, seconds):
        if cost is None:
            cost = cap
            self.unknown_cost += 1
        self.spent += cost
        self.calls += 1
        self.seconds += seconds
