"""Turns a run into the review page (Markdown and HTML) and a CSV file."""
import csv
import html
import io
import re

SAFE = "Drafts for a person to review. Nothing has been sent, and this program cannot send."
BEFORE = [
    "Read each quote on its page.",
    "Check the email rules that apply to you. For example, US commercial email needs a postal address.",
    "Add anyone you contact, or who says no, to do_not_contact.txt.",
]
STATUSES = ["fit", "unclear", "not a fit", "disqualified", "could not check", "failed", "skipped"]


def esc_md(text):
    """Escape text for Markdown on one line."""
    return re.sub(r"([\\`*_\[\]<>|#])", r"\\\1", " ".join(str(text).split()))


def csv_cell(value):
    """Make a cell safe to open in a spreadsheet."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _cost(run):
    return "%s$%.2f" % ("at most " if run.get("unknown_cost") else "", run["cost_usd"])


def _questions(offer):
    return offer["criteria"] + offer["disqualifiers"]


def _answer_line(q, a):
    if a["answer"] in ("yes", "no"):
        return ['%s: %s. Quote: "%s" ' % (q["question"], a["answer"], a["quote"]), ("page " + a["page"], a["url"])]
    return ["%s: unknown%s" % (q["question"], " (" + a["reason"] + ")" if a["reason"] else "")]


def _doc(run, offer):
    """A simple list of parts that both the Markdown and the HTML writer turn into text."""
    counts = ", ".join("%s %d" % (s, run["counts"][s]) for s in STATUSES if run["counts"].get(s))
    shown = [c for c in run["companies"] if c["status"] != "skipped"]
    doc = [("h1", offer["title"]), ("p", [SAFE]),
           ("p", ["Date %s. Model %s. Companies: %s. Cost %s. Time %d seconds." % (
               run["started"][:10], run["model"], counts or "none", _cost(run), run["seconds"])]),
           ("h2", "Ranking"),
           ("table", ["Rank", "Company", "Score", "Possible score", "Status"],
            [[c["rank"] or "-", c["name"], c["score"] if c["score"] is not None else "-",
              c["max_score"] if c["max_score"] is not None else "-", c["status"]] for c in shown])]
    for c in shown:
        doc.append(("h2", c["name"]))
        doc.append(("p", ["Status: %s. %s" % (c["status"], c["reason"] or "")]
                    + (["Pages read on %s." % c["fetched"]] if c.get("fetched") else [])))
        doc.append(("list", [_answer_line(q, c["answers"][q["id"]]) for q in _questions(offer)
                             if q["id"] in c["answers"]]))
        if c["notes"]:
            doc += [("h3", "Notes"), ("list", [[n] for n in c["notes"]])]
        if c["draft"]:
            doc.append(("h3", "Draft"))
            if c["draft"]["body"]:
                doc += [("p", ["Subject: " + c["draft"]["subject"]]), ("body", c["draft"]["body"])]
            else:
                doc.append(("p", [c["draft"]["note"]]))
    skipped = [c for c in run["companies"] if c["status"] == "skipped"]
    doc += [("h2", "Skipped companies"),
            ("list", [["%s (%s): %s" % (c["name"], c["website"], c["reason"])] for c in skipped] or [["None"]]),
            ("h2", "Before you send"), ("list", [[b] for b in BEFORE])]
    return doc


def _link(url):
    return url.startswith("https://") and " " not in url


def to_markdown(run, offer):
    """The review page as Markdown."""
    def seg(s):
        if isinstance(s, tuple):
            label, url = s
            if _link(url):
                return "[%s](%s)" % (esc_md(label), url.replace("(", "%28").replace(")", "%29"))
            return esc_md(label)
        return esc_md(s)
    out = []
    for part in _doc(run, offer):
        kind = part[0]
        if kind in ("h1", "h2", "h3"):
            out.append("#" * int(kind[1]) + " " + esc_md(part[1]))
        elif kind == "p":
            out.append(" ".join(seg(s) for s in part[1]))
        elif kind == "list":
            out.append("\n".join("- " + " ".join(seg(s) for s in item) for item in part[1]))
        elif kind == "body":
            out.append("\n".join("> " + esc_md(line) if line.strip() else ">" for line in part[1].splitlines()))
        else:
            rows = [part[1]] + [[esc_md(x) for x in r] for r in part[2]]
            lines = ["| " + " | ".join(r) + " |" for r in rows]
            out.append("\n".join([lines[0], "|" + " --- |" * len(part[1])] + lines[1:]))
    return "\n\n".join(out) + "\n"


def to_html(run, offer):
    """The review page as one self-contained HTML file with no script."""
    e = lambda t: html.escape(str(t), quote=True)

    def seg(s):
        if isinstance(s, tuple) and _link(s[1]):
            return '<a href="%s" rel="noopener noreferrer">%s</a>' % (e(s[1]), e(s[0]))
        return e(s[0] if isinstance(s, tuple) else s)
    out = []
    for part in _doc(run, offer):
        kind = part[0]
        if kind in ("h1", "h2", "h3"):
            out.append("<%s>%s</%s>" % (kind, e(part[1]), kind))
        elif kind == "p":
            out.append("<p>%s</p>" % " ".join(seg(s) for s in part[1]))
        elif kind == "list":
            out.append("<ul>%s</ul>" % "".join("<li>%s</li>" % " ".join(seg(s) for s in i) for i in part[1]))
        elif kind == "body":
            out.append("<blockquote>%s</blockquote>" % "<br>".join(e(x) for x in part[1].splitlines()))
        else:
            head = "".join("<th>%s</th>" % e(h) for h in part[1])
            rows = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % e(x) for x in r) for r in part[2])
            out.append("<table><tr>%s</tr>%s</table>" % (head, rows))
    style = ("body{font-family:sans-serif;max-width:50em;margin:2em auto;padding:0 1em;line-height:1.5}"
             "table{border-collapse:collapse}td,th{border:1px solid #999;padding:.3em .6em}"
             "blockquote{border-left:4px solid #999;margin-left:0;padding-left:1em}")
    return ('<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>%s</title>'
            "<style>%s</style></head><body>\n%s\n</body></html>\n" % (e(offer["title"]), style, "\n".join(out)))


def to_csv(run, offer):
    """One row per company: rank, status, score, one column per question, and the draft."""
    ids = [q["id"] for q in _questions(offer)]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["rank", "company", "website", "status", "score", "possible_score"] + ids
               + ["subject", "draft", "note"])
    for c in run["companies"]:
        d = c["draft"] or {}
        cells = [c["rank"], c["name"], c["website"], c["status"], c["score"], c["max_score"]]
        cells += [c["answers"].get(i, {}).get("answer", "") for i in ids]
        cells += [d.get("subject"), d.get("body"), d.get("note")]
        w.writerow([csv_cell(x) for x in cells])
    return buf.getvalue()
