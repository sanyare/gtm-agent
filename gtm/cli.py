"""Command line: run, pages, eval and report."""
import argparse
import sys
import time
from datetime import datetime, timezone

from gtm import ROOT, GTMError, StopRun, evaluate, render, save_json, save_text
from gtm.claude import Budget
from gtm.draft import write_draft
from gtm.judge import decide, judge, rank
from gtm.offer import load_blocked, load_companies, load_offer, screen
from gtm.web import collect

MODEL = "claude-opus-5-5"


def _blank(name, website, status="skipped", reason=""):
    return {"name": name, "website": website, "status": status, "rank": None, "score": None,
            "max_score": None, "reason": reason, "notes": [], "answers": {}, "draft": None,
            "fetched": None}


def _notes(record):
    notes = list(record["notes"])
    for p in record["pages"]:
        if p["removed"]:
            notes.append("Text aimed at AI tools was removed from this page: " + p["url"])
        if p.get("hidden"):
            notes.append("%d words hidden on the page were not read: %s" % (p["hidden"], p["url"]))
        if p["shortened"]:
            notes.append("The text of this page was shortened: " + p["url"])
    return notes


def _judge_one(c, r, offer, model, budget, cache, refresh):
    """Collect and judge one company, filling in its result. Returns False if it could not be read."""
    record = collect(c, offer, cache, refresh=refresh)
    if record["error"]:
        r["status"], r["reason"] = "could not check", record["error"]
        return False
    r["notes"], r["fetched"] = _notes(record), record["fetched"][:10]
    found = judge(record, offer, model, budget)
    r["answers"] = found["answers"]
    r.update(decide({i: a["answer"] for i, a in found["answers"].items()}, offer))
    return True


def _judge_all(todo, offer, model, budget, cache, refresh):
    """Judge each company in turn. One company's error never stops the others. Returns the results."""
    results, attempts, stopped = [], 0, None
    for c in todo:
        r = _blank(c["name"], c["website"], "failed")
        results.append(r)
        if stopped:
            r["reason"] = stopped
            continue
        try:
            attempts += _judge_one(c, r, offer, model, budget, cache, refresh)
        except StopRun as e:
            if not attempts:
                raise
            stopped = r["reason"] = str(e)
        except GTMError as e:
            attempts += 1
            r["reason"] = str(e)
        except Exception as e:  # a bug or odd page: this company fails, the run goes on
            r["reason"] = "unexpected error (%s)" % type(e).__name__
    return results


def _add_drafts(ranked, offer, model, budget):
    """Write a draft for each fit company, in rank order."""
    stopped = None
    for r in ranked:
        if r["status"] != "fit":
            continue
        if stopped:
            r["draft"] = {"subject": None, "opening": None, "body": None, "note": stopped}
            continue
        facts = [{"id": c["id"], "question": c["question"], "quote": r["answers"][c["id"]]["quote"],
                  "url": r["answers"][c["id"]]["url"]}
                 for c in offer["criteria"] if r["answers"][c["id"]]["answer"] == "yes"]
        try:
            r["draft"] = write_draft(r["name"], facts, offer, model, budget)
        except GTMError as e:
            r["draft"] = {"subject": None, "opening": None, "body": None, "note": "No draft: %s" % e}
            stopped = r["draft"]["note"] if isinstance(e, StopRun) else None
        except Exception as e:
            r["draft"] = {"subject": None, "opening": None, "body": None,
                          "note": "No draft: unexpected error (%s)" % type(e).__name__}


def _new_folder(parent, started):
    """A folder named by the time that no earlier run is using."""
    stem = started.strftime("%Y-%m-%d-%H%M%S")
    path, n = parent / stem, 1
    while path.exists():
        n += 1
        path = parent / ("%s-%d" % (stem, n))
    return path


def run_offer(name, root, model, max_cost, limit=None, refresh=False):
    """The fixed steps: screen, collect, judge, rank, draft, write the review files."""
    offer = load_offer(name, root)
    base = root / "offers" / name
    todo, skipped = screen(load_companies(base / "companies.csv"), load_blocked(base / "do_not_contact.txt"))
    todo = todo[:limit] if limit else todo
    started, t0, budget = datetime.now(timezone.utc), time.monotonic(), Budget(max_cost)
    results = [_blank(s["name"], s["website"], reason=s["reason"]) for s in skipped]
    results += _judge_all(todo, offer, model, budget, root / "data" / "cache" / name, refresh)
    ranked = rank(results)
    _add_drafts(ranked, offer, model, budget)
    counts = {}
    for r in ranked:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    run = {"offer": name, "model": model, "started": started.isoformat(timespec="seconds"),
           "seconds": round(time.monotonic() - t0, 1), "calls": budget.calls, "cost_usd": round(budget.spent, 4),
           "unknown_cost": budget.unknown_cost, "counts": counts, "companies": ranked}
    out = _new_folder(root / "output" / name, started)
    save_text(out / "review.html", render.to_html(run, offer))
    save_text(out / "review.md", render.to_markdown(run, offer))
    save_text(out / "companies.csv", render.to_csv(run, offer))
    save_json(out / "run.json", run)
    for r in ranked:
        print("%s: %s%s" % (r["name"], r["status"], " (%s of %s)" % (r["score"], r["max_score"]) if r["score"] is not None else ""))
    print("%d Claude calls, cost $%.2f%s, %.0f seconds." % (
        budget.calls, budget.spent, " at most" if budget.unknown_cost else "", run["seconds"]))
    print("Review page: %s" % (out / "review.html"))
    print("Nothing was sent.")
    return run


def _positive(text):
    if not float(text) > 0:
        raise argparse.ArgumentTypeError("must be above 0")
    return float(text)


def _limit(text):
    if int(text) < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return int(text)


def _parser():
    p = argparse.ArgumentParser(prog="python3 -m gtm", description="Rank companies for an offer and write drafts to review. Nothing is sent.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for cmd, text in (("run", "rank companies and write drafts"), ("pages", "save pages and write an empty answer key"),
                      ("eval", "measure against the answer key"), ("report", "build the results table")):
        s = sub.add_parser(cmd, help=text)
        s.add_argument("offer")
        if cmd in ("run", "eval"):
            s.add_argument("--model", default=MODEL)
            s.add_argument("--max-cost", type=_positive, default=5)
        if cmd == "run":
            s.add_argument("--limit", type=_limit)
            s.add_argument("--refresh", action="store_true")
        if cmd == "eval":
            s.add_argument("--planted", action="store_true")
    return p


def main(argv=None, root=ROOT):
    """Run the command line. Returns the exit code."""
    args = _parser().parse_args(argv)
    try:
        if args.cmd == "run":
            run = run_offer(args.offer, root, args.model, args.max_cost, args.limit, args.refresh)
            return 1 if run["counts"].get("failed") else 0
        if args.cmd == "pages":
            evaluate.make_key(load_offer(args.offer, root), root)
        elif args.cmd == "eval":
            evaluate.run_eval(load_offer(args.offer, root), root, args.model, args.max_cost, args.planted)
        else:
            print(evaluate.report(load_offer(args.offer, root), root))
        return 0
    except GTMError as e:
        print(str(e), file=sys.stderr)
        return 1
