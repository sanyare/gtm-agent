"""Reads and checks the input files: the offer, the company list and the do-not-contact list."""
import csv
import re
from urllib.parse import urlsplit

from gtm import GTMError, load_json

HOST = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$")
ID = re.compile(r"^[a-z0-9_]+$")
TEXT_FIELDS = ("title", "fits", "pitch", "ask", "sender", "opt_out")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _check_items(offer, field, lo, hi, seen):
    """Check the criteria or the disqualifiers: count, ids, questions, keywords and weights."""
    items = offer.get(field)
    if not isinstance(items, list) or not lo <= len(items) <= hi:
        raise GTMError("offer.json: %s must be a list of %d to %d items" % (field, lo, hi))
    for i, item in enumerate(items):
        where = "%s[%d]" % (field, i)
        item = item if isinstance(item, dict) else {}
        kw = item.get("keywords")
        problems = [
            (isinstance(item.get("id"), str) and ID.match(item["id"]) and item["id"] not in seen,
             "id must be unique and use a-z, 0-9 and _"),
            (_text(item.get("question")), "question is missing"),
            (isinstance(kw, list) and kw and all(_text(k) for k in kw), "keywords must be a non-empty list of text"),
            (field != "criteria" or (_whole(item.get("weight")) and item["weight"] > 0),
             "weight must be a whole number above 0"),
            (isinstance(item.get("required", False), bool), "required must be true or false")]
        for ok, message in problems:
            if not ok:
                raise GTMError("offer.json: %s.%s" % (where, message))
        seen.add(item["id"])


def _load_policy(path):
    """Read the optional policy_page.json, which says how to find one policy page. None if there is no file."""
    if not path.exists():
        return None
    policy = load_json(path)
    policy = policy if isinstance(policy, dict) else {}
    if not _text(policy.get("name")):
        raise GTMError("policy_page.json: name is missing or empty")
    for field in ("words", "hubs", "paths", "signs"):
        items = policy.get(field)
        if not isinstance(items, list) or not items or not all(_text(i) and re.search(r"[^\W_]", i) for i in items):
            raise GTMError("policy_page.json: %s must be a non-empty list of text" % field)
    if len(policy["paths"]) > 3 or not all(re.fullmatch(r"/[a-z0-9][a-z0-9/_-]*", p) for p in policy["paths"]):
        raise GTMError("policy_page.json: paths must be at most 3 addresses such as /pages/returns")
    if len({s.lower() for s in policy["signs"]}) < 2:
        raise GTMError("policy_page.json: signs needs at least 2 different entries")
    return policy


def load_offer(name, root):
    """Read offers/<name>/offer.json, check it and add the slug."""
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]+", name):
        raise GTMError("The offer name may only use a-z, 0-9 and hyphens.")
    offer = load_json(root / "offers" / name / "offer.json")
    if not isinstance(offer, dict):
        raise GTMError("offer.json: must be an object")
    for field in TEXT_FIELDS:
        if not _text(offer.get(field)):
            raise GTMError("offer.json: %s is missing or empty" % field)
    seen = set()
    _check_items(offer, "criteria", 3, 8, seen)
    _check_items(offer, "disqualifiers", 0, 4, seen)
    total = sum(c["weight"] for c in offer["criteria"])
    words = offer.get("page_words")
    checks = [
        (total == 100, "the weights add up to %d, not 100" % total),
        (_whole(offer.get("min_score")) and 1 <= offer["min_score"] <= 100, "min_score must be a whole number from 1 to 100"),
        (isinstance(words, list) and words and all(_text(w) for w in words), "page_words must be a non-empty list of text"),
        (re.search(r"reply|unsubscribe|opt out", offer["opt_out"], re.I), 'opt_out must say "reply", "unsubscribe" or "opt out"'),
        (len(" ".join(offer[f] for f in ("pitch", "ask", "sender", "opt_out")).split()) <= 70,
         "pitch, ask, sender and opt_out are more than 70 words together")]
    for ok, message in checks:
        if not ok:
            raise GTMError("offer.json: " + message)
    offer["policy_page"] = _load_policy(root / "offers" / name / "policy_page.json")
    offer["slug"] = name
    return offer


def parse_site(text):
    """Return (url, domain) for a valid public website, or None."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or "@" in parts.netloc or port is not None:
        return None
    if not host.isascii() or not HOST.match(host):
        return None
    domain = host[4:] if host.startswith("www.") else host
    return "https://" + host + (parts.path or "/"), domain


def same_site(a, b):
    """True if the two hosts are equal or one is a subdomain of the other."""
    a = a[4:] if a.startswith("www.") else a
    b = b[4:] if b.startswith("www.") else b
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def load_companies(path):
    """Read name and website from a CSV file. Other columns are ignored."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
    except OSError as e:
        raise GTMError("could not read %s: %s" % (path.name, e))
    header = [h.strip().lower() for h in rows[0]] if rows else []
    if "name" not in header or "website" not in header:
        raise GTMError("%s needs the columns name and website" % path.name)
    ni, wi = header.index("name"), header.index("website")
    out = []
    for row in rows[1:]:
        name = " ".join(row[ni].split())[:80] if ni < len(row) else ""
        site = row[wi].strip() if wi < len(row) else ""
        if name or site:
            out.append({"name": name, "website": site})
    if not out:
        raise GTMError("%s has no companies" % path.name)
    return out


def _fold(text):
    return " ".join(text.split()).casefold()


def load_blocked(path):
    """Read the do-not-contact list: one name or website per line."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        raise GTMError("%s is missing. Create it; an empty file is fine." % path.name)
    blocked = {"domains": set(), "names": set()}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        blocked["names"].add(_fold(line))  # a line like "J.Crew" is both a name and a domain
        site = parse_site(line)
        if site:
            blocked["domains"].add(site[1])
    return blocked


def screen(companies, blocked):
    """Split companies into (todo, skipped): bad, blocked and duplicate ones are skipped."""
    todo, skipped, seen = [], [], {}
    for c in companies:
        name, website = c["name"], c["website"]
        site = parse_site(website)
        reason = None
        if not name:
            reason = "no company name"
        elif not site:
            reason = "website is not valid"
        elif _fold(name) in blocked["names"] or any(same_site(site[1], d) for d in blocked["domains"]):
            reason = "on the do-not-contact list"
        elif site[1] in seen:
            reason = "duplicate of " + seen[site[1]]
        if reason:
            skipped.append({"name": name, "website": website, "reason": reason})
        else:
            seen[site[1]] = name
            todo.append({"name": name, "website": site[0], "domain": site[1]})
    return todo, skipped
