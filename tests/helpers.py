"""Shared fakes. No network, no real Claude."""
import copy
import json
import shutil
import tempfile
from pathlib import Path
from unittest import mock

import gtm.claude
import gtm.web

PROJECT = Path(__file__).resolve().parent.parent


def tmp_root(testcase, offer=None, companies=None, blocked="# none\n", name="shop"):
    """A temporary project root with a small offer."""
    d = tempfile.mkdtemp()
    testcase.addCleanup(shutil.rmtree, d, True)
    root = Path(d)
    off = root / "offers" / name
    off.mkdir(parents=True)
    (off / "offer.json").write_text(json.dumps(offer or small_offer()), encoding="utf-8")
    rows = companies if companies is not None else [("Alpha", "alpha.com")]
    (off / "companies.csv").write_text("name,website\n" + "".join("%s,%s\n" % r for r in rows), encoding="utf-8")
    if blocked is not None:
        (off / "do_not_contact.txt").write_text(blocked, encoding="utf-8")
    (root / "eval" / name).mkdir(parents=True)
    return root


def small_offer():
    return {
        "title": "Small test offer",
        "fits": "Shops that sell things.",
        "criteria": [
            {"id": "sells", "weight": 40, "required": True, "question": "Can one buy here?", "keywords": ["add to cart"]},
            {"id": "window", "weight": 40, "question": "Return days stated?", "keywords": ["30 days"]},
            {"id": "fee", "weight": 20, "question": "Return fee?", "keywords": ["return fee"]},
        ],
        "disqualifiers": [{"id": "marketplace", "question": "Marketplace?", "keywords": ["marketplace"]}],
        "min_score": 60,
        "page_words": ["return"],
        "pitch": "I check shop pages for AI readers.",
        "ask": "Want a sample?",
        "sender": "Sanya",
        "opt_out": "Reply no thanks to opt out.",
    }


def real_offer():
    return json.loads((PROJECT / "offers" / "ai-shopping-check" / "offer.json").read_text(encoding="utf-8"))


def page(body):
    return "<html><head></head><body>%s</body></html>" % body


FILLER = "".join("<p>We make clothing and shoes for everyone, shipped worldwide with care and quality, batch %d.</p>" % i
                 for i in range(4))


class FakeWeb:
    """Replaces gtm.web._open. routes maps url -> (status, headers, body) or a callable or an Exception."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        r = self.routes.get(url)
        if r is None:
            return 404, {}, b""
        if isinstance(r, Exception):
            raise r
        if callable(r):
            r = r()
        status, headers, body = r
        if isinstance(body, str):
            body = body.encode("utf-8")
        headers = dict({"content-type": "text/html"}, **headers)
        return status, headers, body


def patch_web(testcase, routes):
    fake = FakeWeb(routes)
    for p in (mock.patch("gtm.web._open", fake), mock.patch("gtm.web.time.sleep", lambda s: None),
              mock.patch("gtm.web._last", float("-inf"))):
        p.start()
        testcase.addCleanup(p.stop)
    return fake


def claude_stdout(data, **over):
    d = {"type": "result", "subtype": "success", "is_error": False, "result": "", "structured_output": data,
         "total_cost_usd": 0.1, "stop_reason": "end_turn"}
    d.update(over)
    return json.dumps(d)


class Proc:
    def __init__(self, stdout, returncode=0, stderr=""):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


class FakeClaude:
    """Replaces subprocess.run in gtm.claude. responder(prompt, args) returns a dict (data), a Proc,
    or raises."""

    def __init__(self, responder):
        self.responder = responder
        self.prompts = []
        self.args = []

    def __call__(self, args, input=None, **kw):
        self.prompts.append(input)
        self.args.append(args)
        out = self.responder(input, args)
        if isinstance(out, Proc):
            return out
        return Proc(claude_stdout(out))


def patch_claude(testcase, responder):
    fake = FakeClaude(responder)
    for p in (mock.patch("gtm.claude.subprocess.run", fake), mock.patch("gtm.claude._find", lambda: "/fake/claude")):
        p.start()
        testcase.addCleanup(p.stop)
    return fake


def ans(i, answer="unknown", quote="", page=""):
    return {"id": i, "answer": answer, "quote": quote, "page": page}


def record(texts, name="Alpha"):
    return {"name": name, "website": "https://alpha.com/", "domain": "alpha.com", "fetched": "x", "error": None,
            "notes": [], "pages": [{"id": "p%d" % (i + 1), "url": "https://alpha.com/%d" % i, "text": t,
                                    "shortened": False, "removed": 0} for i, t in enumerate(texts)]}
