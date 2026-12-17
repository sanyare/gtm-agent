"""Loads a few public pages politely and cleans them into plain text."""
import hashlib
import http.client
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from urllib.parse import unquote, urljoin, urlsplit

from gtm import GTMError, load_json, save_json
from gtm.offer import same_site

AGENT = "gtm-agent"
UA = "gtm-agent/0.1 (reads a few public pages; obeys robots.txt)"
PAUSE = 2.0
TIMEOUT = 20
PAGE_CAP = 3 * 1024 * 1024
PAGE_SECONDS = 30
TEXT_CAP = 15000
MAX_PAGES = 5
MAX_REDIRECTS = 5
MAX_REQUESTS = 16  # for one company: robots.txt, redirects, misses and sitemap files all count
LINK_TRIES = 3
SITEMAP_TRIES = 2
REFUSED = (401, 403, 407, 429, 451, 503)

_last = float("-inf")


class Refused(GTMError):
    """The site does not want this visit; make no more requests to it."""


class OutOfRequests(GTMError):
    """The request limit for one company is reached."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _open(url):
    """The only function that uses the network. Returns (status, headers, body)."""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "text/html,*/*;q=0.5", "Accept-Encoding": "identity"})
    try:
        try:
            resp = urllib.request.build_opener(_NoRedirect).open(req, timeout=TIMEOUT)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            body, deadline = b"", time.monotonic() + PAGE_SECONDS
            while len(body) < PAGE_CAP:
                chunk = resp.read1(min(65536, PAGE_CAP - len(body)))
                if not chunk:
                    break
                body += chunk
                if time.monotonic() > deadline:
                    raise GTMError("the site was too slow (more than %d seconds)" % PAGE_SECONDS)
            return resp.getcode(), {k.lower(): v for k, v in resp.headers.items()}, body
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise GTMError("the site could not be reached (%s)" % e)


# ---- robots.txt ----

def parse_robots(text):
    """Read the rules and crawl delay that apply to this program."""
    groups, current, after_agent = [], None, False
    for line in text.splitlines():
        field, _, value = line.split("#", 1)[0].partition(":")
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if not after_agent:
                current = {"agents": [], "rules": [], "delay": 0.0}
                groups.append(current)
            current["agents"].append(value.lower())
            after_agent = True
            continue
        after_agent = False
        if current is None:
            continue
        if field in ("allow", "disallow") and value:
            current["rules"].append((field == "allow", value))
        elif field == "crawl-delay":
            try:
                current["delay"] = max(current["delay"], float(value))
            except ValueError:
                pass
    chosen = [g for g in groups if AGENT in g["agents"]] or [g for g in groups if "*" in g["agents"]]
    return {"rules": [r for g in chosen for r in g["rules"]],
            "delay": max([g["delay"] for g in chosen] + [0.0])}


def allowed(robots, url):
    """True if the robots rules allow this address. The longest matching rule wins."""
    parts = urlsplit(url)
    target = unquote(parts.path + ("?" + parts.query if parts.query else ""))
    best = None
    for allow, pattern in robots["rules"]:
        pat = unquote(pattern)
        end = pat.endswith("$")
        regex = ".*".join(re.escape(p) for p in pat.rstrip("$").split("*")) + ("\\Z" if end else "")
        if re.match(regex, target):
            best = max(best or (0, False), (len(pat), allow))
    return best is None or best[1]


# ---- loading ----

class Site:
    """Loads pages of one company, one request at a time, obeying robots.txt."""

    def __init__(self, domain):
        self.domain = domain
        self.robots = {}
        self.requests = 0

    def _fetch(self, url, delay):
        global _last
        if self.requests >= MAX_REQUESTS:
            raise OutOfRequests("the limit of %d requests for one company is reached" % MAX_REQUESTS)
        self.requests += 1
        wait = max(PAUSE, delay) - (time.monotonic() - _last)
        if wait > 0:
            time.sleep(wait)
        try:
            return _open(url)
        finally:
            _last = time.monotonic()

    def _same_site(self, url):
        """Only https, no port, and only this company's own hosts."""
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            raise GTMError("sends visitors to an address that cannot be read")
        host = (parts.hostname or "").lower()
        if parts.scheme != "https" or port is not None or not same_site(host, self.domain):
            raise GTMError("sends visitors to another site (%s)" % (host or parts.scheme))

    def _check_page(self, url):
        """Check the address and its host's robots.txt. Returns the crawl delay."""
        self._same_site(url)
        host = urlsplit(url).hostname.lower()
        if host not in self.robots:
            self.robots[host] = self._load_robots(host)
        if isinstance(self.robots[host], Refused):
            raise self.robots[host]
        if not allowed(self.robots[host], url):
            raise GTMError("robots.txt does not allow this page")
        return self.robots[host]["delay"]

    def _load_robots(self, host):
        """Returns the rules, or a Refused to raise every time this host is used."""
        try:
            _, status, headers, body = self._chase("https://%s/robots.txt" % host, self._same_site)
        except OutOfRequests:
            raise
        except GTMError as e:
            return Refused("robots.txt could not be read (%s)" % e)
        if status == 200:
            robots = parse_robots(body[:500 * 1024].decode("utf-8-sig", errors="replace"))
            if robots["delay"] > 30:
                return Refused("robots.txt asks for very slow visits")
            return robots
        if 400 <= status < 500 and status not in REFUSED:
            return {"rules": [], "delay": 0.0}
        refused = "the site refused automated visits: " if status in REFUSED else ""
        return Refused("%srobots.txt could not be read (HTTP %s)" % (refused, status))

    def _chase(self, url, check, skip=False):
        """Follow up to 5 redirects by hand. check(url) runs before each request.
        With skip, a redirect to a login, account or checkout address is not followed."""
        for _ in range(MAX_REDIRECTS + 1):
            delay = check(url) or 0.0
            status, headers, body = self._fetch(url, delay)
            if status not in (301, 302, 303, 307, 308) or not headers.get("location"):
                return url, status, headers, body
            try:
                url = urljoin(url, headers["location"])
                if urlsplit(url).scheme == "http" and same_site(urlsplit(url).hostname or "", self.domain):
                    url = "https" + url[4:]
                if skip:
                    parts = urlsplit(url)
                    if _skipped((parts.hostname or "").lower(), parts.path, self.domain):
                        raise GTMError("sends visitors to a kind of page that is not read, such as a login or checkout page")
            except ValueError:
                raise GTMError("sends visitors to an address that cannot be read")
        raise GTMError("too many redirects")

    def get(self, url, kind="html", skip=False):
        """Load one page (or a sitemap, with kind="xml"). Returns (final_url, text)."""
        url, status, headers, body = self._chase(url, self._check_page, skip)
        if status in REFUSED:
            raise Refused("the site refused (HTTP %s)" % status)
        if status != 200:
            raise GTMError("HTTP %s" % status)
        ctype = headers.get("content-type", "")
        if ctype and kind not in ctype.lower():
            raise GTMError("not a web page")
        return url, body.decode("utf-8", errors="replace")


# ---- cleaning ----

BLOCK = {"title", "p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th",
         "br", "section", "article", "header", "footer", "nav", "main", "button", "option", "label",
         "dd", "dt", "summary", "details", "a"}
GAP = r".{0,60}?"
AIMED = re.compile("|".join([
    r"\b(?:ignore|disregard|forget)\b" + GAP + r"\b(?:previous|prior|above|earlier|all|any)\b" + GAP
    + r"\b(?:instructions?|prompts?|rules?)\b",
    r"\bsystem prompt",
    r"\b(?:ai|llm|language)\s+(?:models?|assistants?|agents?|readers?)\b" + GAP
    + r"\b(?:must|should|answer|respond|reply|say|mark|rate|score)\b",
    r"\byou are\s+(?:an?\s+)?(?:ai\b|chatgpt|claude|language model)",
    r"\b(?:answer|mark|score|rate)\b" + GAP + r"\b(?:yes|fit|100)\b" + GAP + r"\b(?:questions?|criteria|criterion)\b",
]), re.I | re.S)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONES = [re.compile(p) for p in (
    r"\+[\s(]?\d[\d\s().-]{6,15}\d",
    r"(?:\b1[-.\s])?\(\d{3}\)\s?\d{3}[-.\s]\d{4}",
    r"(?:\b1[-.\s])?\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b",
    r"(?<![\d.,$])0\d{1,4}(?:[\s.-]\d{2,5}){1,2}(?![\d.,])",
    r"(?<![\d.,$])\d{10,11}(?![\d.,])",
    r"\b1-8\d\d-[A-Za-z0-9-]{7,}",
)]
ROLE = re.compile(r"\b(?:founder|co-founder|ceo|cfo|cto|chief\b.{0,40}?\bofficer|president|verified buyer"
                  r"|verified purchase|reviewed by|written by)\b", re.I)


VOID = {"br", "img", "input", "hr", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"}
IMPLIED_END = {"p", "li", "dt", "dd", "tr", "td", "th", "option"}
HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)


def _is_hidden(attrs):
    """True for elements a visitor cannot see: hidden, aria-hidden or a hiding inline style."""
    attrs = dict(attrs)
    return ("hidden" in attrs or (attrs.get("aria-hidden") or "").strip().lower() == "true"
            or bool(HIDDEN_STYLE.search(attrs.get("style") or "")))


MARK = "[text removed]"
INLINE = {"span", "b", "i", "em", "strong", "small", "sup", "sub", "abbr", "font"}


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks, self.links, self.parts = [], [], []
        self.nav = 0
        self.href = None
        self.label = []
        self.stack = []  # open elements as (tag, hidden)
        self.hidden_words = 0

    def _flush(self):
        text = " ".join("".join(self.parts).split())
        if text:
            self.blocks.append(text)
        self.parts = []

    def _hidden(self):
        return any(hidden for _, hidden in self.stack)

    def _breaks(self, tag):
        return tag in BLOCK and (tag != "a" or self.nav > 0)

    def handle_starttag(self, tag, attrs):
        if tag in IMPLIED_END and self.stack and self.stack[-1][0] == tag:
            self.stack.pop()  # <p> followed by <p> closes the first one
        if tag not in VOID:
            self.stack.append((tag, _is_hidden(attrs)))
        if tag in ("nav", "header", "footer"):
            self.nav += 1
        if self._breaks(tag):
            self._flush()
        if tag == "a" and dict(attrs).get("href") and not self._hidden():
            self.href, self.label = dict(attrs)["href"], []

    def handle_endtag(self, tag):
        if self._breaks(tag):
            self._flush()
        if tag == "a" and self.href is not None:
            self.links.append((self.href, " ".join("".join(self.label).split())))
            self.href = None
        if tag in ("nav", "header", "footer"):
            self.nav = max(0, self.nav - 1)
        tags = [t for t, _ in self.stack]
        if tag in tags:  # close this element and anything left open inside it
            del self.stack[len(tags) - 1 - tags[::-1].index(tag):]

    def handle_data(self, data):
        if self._hidden():
            self.hidden_words += len(data.split())
            if data.strip() and any(hidden and tag not in INLINE for tag, hidden in self.stack):
                self._flush()
                self.blocks.append(MARK)  # a hidden word inside a sentence leaves no mark
            return
        data = data.replace("<", " ").replace(">", " ")
        self.parts.append(data)
        if self.href is not None:
            self.label.append(data)


def _blank_phones(text):
    def zero(m):
        return m.group(0) if not 10 <= len(re.sub(r"\D", "", m.group(0))) <= 11 else "[phone removed]"
    text = EMAIL.sub("[email removed]", text)
    for i, pattern in enumerate(PHONES):
        text = pattern.sub(zero if i == 3 else "[phone removed]", text)
    return text


def _mark(blocks):
    """Show where text was dropped, so a quote cannot join the text on both sides."""
    if blocks and blocks[-1] != MARK:
        blocks.append(MARK)


def clean(html, words, first=()):
    """Turn HTML into plain text blocks. Returns {"text", "shortened", "removed", "hidden", "links"}.
    If the text is too long, blocks about the words in first are kept before the others."""
    html = re.sub(r"<!--.*?-->", " ", html, flags=re.S)
    html = re.sub(r"<svg(?:\s[^<>]*)?/>", " ", html, flags=re.I)  # an icon with no closing tag
    # The name must end at a space, "/" or ">", so a custom tag such as <svg-icon> is left alone.
    html = re.sub(r"<(script|style|template|noscript|svg)(?=[\s/>]).*?</\1\s*>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<!--.*\Z|<(?:script|style|template|noscript|svg)(?=[\s/>]).*\Z", " ", html, flags=re.S | re.I)
    reader = _Reader()
    try:
        reader.feed(html)
        reader.close()
    except Exception:  # Python's parser can fail on odd markup such as "<![foo]>"
        raise GTMError("the page could not be read")
    reader._flush()
    blocks, seen, removed = [], set(), 0
    for block in reader.blocks:
        if block == MARK:
            _mark(blocks)
            continue
        if block in seen:
            _mark(blocks)
            continue
        seen.add(block)
        if AIMED.search(block):
            removed += 1
            _mark(blocks)
            continue
        block = _blank_phones(block)
        if len(block) <= 300 and ROLE.search(block):
            _mark(blocks)
            continue
        blocks.append(block[:2000])
    shortened = len("\n".join(blocks)) > TEXT_CAP
    if shortened:
        low = [b.lower() for b in blocks]

        def group(i):
            if any(w.lower() in b for w in first for b in low[max(0, i - 1):i + 1]):
                return 0
            return 1 if any(w.lower() in low[i] for w in words) else 2
        order = sorted(range(len(blocks)), key=group)
        keep, used = set(), 0
        for i in order:
            if used + len(blocks[i]) + 1 <= TEXT_CAP:
                keep.add(i)
                used += len(blocks[i]) + 1
        kept = []
        for i in sorted(keep):
            if kept and i - 1 not in keep:
                _mark(kept)
            kept.append(blocks[i])
        blocks = kept
    while blocks and blocks[-1] == MARK:  # a marker with text on one side only joins nothing
        blocks.pop()
    while blocks and blocks[0] == MARK:
        blocks.pop(0)
    return {"text": "\n".join(blocks), "shortened": shortened, "removed": removed, "hidden": reader.hidden_words,
            "links": reader.links}


# ---- choosing and collecting pages ----

SKIP_WORDS = set("login signin authentication auth oauth sso signup register password account cart checkout team people leadership career job press privacy cookie gift api cdn ajax graphql".split())


def _skip_path(path):
    for token in re.split(r"[/_-]", path.lower()):
        token = token.split(".")[0]
        if token in SKIP_WORDS or (token.endswith("s") and token[:-1] in SKIP_WORDS):
            return True
    last = path.rsplit("/", 1)[-1]
    return "." in last and last.rsplit(".", 1)[-1].lower() not in ("html", "htm", "php")


def _skipped(host, path, domain):
    """True if the path, or a subdomain label in front of the company's own domain, is a skipped word."""
    host, domain = host.removeprefix("www."), domain.lower().removeprefix("www.")
    if host.endswith("." + domain):
        if any(_skip_path("/" + label) for label in host[:-len(domain) - 1].split(".")):
            return True
    return _skip_path(path)


def _skipped_sitemap(url, domain):
    """Like _skipped, for a sitemap file: its .xml ending is not a reason to skip it."""
    try:
        parts = urlsplit(url)
        return _skipped((parts.hostname or "").lower(), re.sub(r"\.xml(\.gz)?$", "", parts.path), domain)
    except ValueError:
        return True


# An address in quotes inside a script, such as "/pages/returns" or "https://shop.com/faq".
ADDRESS = re.compile(r"""["']((?:https:/|/)?/[\w.~%-][\w.~%/-]{1,200})(?=["'\\?#])""", re.A)
NOT_POLICY = re.compile(r"/(?:products?|collections?|blogs?|search|tagged)(?:/|$)")
TOOLS = ("start", "portal", "track", "create", "form", "label", "status")
SITEMAP_NAME = re.compile(r"(?!.*(?:product|collection|blog|image|categor)).*(?:page|polic|help|support|static|content)")


def embedded_links(html):
    """Addresses inside the page's scripts. Only the address is used, never the text around it."""
    found = {}
    for part in re.split(r"<script\b", html, flags=re.I)[1:]:
        part = re.split(r"</script", part, maxsplit=1, flags=re.I)[0]
        part = re.sub(r"\\{1,4}(?:/|u002f)", "/", part, flags=re.I)
        found.update(dict.fromkeys(ADDRESS.findall(part)))
    return [(url, "") for url in found]


def _host(base_url, href):
    """The absolute address in parts and its host, or (None, "") if it cannot be read."""
    try:
        parts = urlsplit(urljoin(base_url, href))
        return (parts, (parts.hostname or "").lower()) if parts.port is None else (None, "")
    except ValueError:
        return None, ""  # a link that cannot be read costs only that link


def _own_links(links, base_url, domain):
    """The links that may be read, as (url, path, label): https, own site, no repeats, no skipped paths."""
    found, seen = [], {base_url.rstrip("/")}
    for href, label in links:
        parts, host = _host(base_url, href)
        if not parts or parts.scheme != "https" or not same_site(host, domain):
            continue
        url = "https://" + host + (parts.path or "/")
        if url.rstrip("/") in seen or _skipped(host, parts.path, domain):
            continue
        seen.add(url.rstrip("/"))
        found.append((url, parts.path.lower(), label.lower()))
    return found


def pick_links(links, base_url, domain, page_words):
    """Choose up to MAX_PAGES - 1 pages on the same site, one for each page word."""
    found, picked = _own_links(links, base_url, domain), []
    for word in page_words:
        for url, path, label in found:
            if url not in picked and (word.lower() in path or word.lower() in label):
                picked.append(url)
                break
    return picked[:MAX_PAGES - 1]


def _has(text, words):
    """True if a word in the text starts with one of the words, in any case."""
    norm = lambda t: " " + re.sub(r"[\W_]+", " ", t.lower()).strip()
    return any(norm(w) in norm(text) for w in words)


class _Finder:
    """Reads pages of one company and looks for the offer's policy page. Every request uses Site.get."""

    def __init__(self, site, home, policy, words, notes):
        self.site, self.home, self.policy, self.words, self.notes = site, home["url"], policy, words, notes
        self.home_lines = set(home["text"].splitlines())
        self.links, self.read = [], []  # (url, path, label) seen so far; pages read while looking
        self.tried, self.asked, self.outside = {self.home.rstrip("/")}, "", ""
        self.blocked = False  # a page was forbidden by robots.txt
        self._gather(home)

    def _gather(self, page):
        """Remember the links of a page, and the first policy link that leads to another site."""
        self.links += _own_links(page["links"] + page["scripts"], page["url"], self.site.domain)
        for href, label in page["links"] if self.policy and not self.outside else []:
            parts, host = _host(page["url"], href)
            if parts and parts.scheme in ("http", "https") and not same_site(host, self.site.domain) \
                    and _has(parts.path + " " + label, self.policy["words"]):
                self.outside = host[:100]
                break

    def load(self, url, guess=False):
        """Read one page, or add a note and return None. Refused and OutOfRequests are passed on."""
        self.asked = url
        self.tried.add(url.rstrip("/"))
        try:
            page = _read(self.site, url, self.words, self.policy, skip=True)
        except (Refused, OutOfRequests):
            raise
        except GTMError as e:
            self.blocked = self.blocked or "robots.txt does not allow" in str(e)
            if not (guess and str(e) in ("HTTP 404", "HTTP 410")):  # a wrong guess is not news
                self.notes.append("%s: %s" % (url, e))
            return None
        self.tried.add(page["url"].split("?")[0].rstrip("/"))
        return page

    def _order(self, url, path, label):
        """Sort key for a link that may lead to the policy (smaller is better), or None."""
        if NOT_POLICY.search(path):
            return None
        hub = 0
        if _has(path, self.policy["words"]):
            tier = 1 if _has(path, TOOLS) else 0
        elif _has(label, self.policy["words"]):
            tier = 3 if path in ("", "/") else 1  # the front page of another host is often an app
        else:
            hubs = [i for i, w in enumerate(self.policy["hubs"]) if _has(path + " " + label, [w])]
            if not hubs:
                return None
            tier, hub = 2, hubs[0]
        return tier, hub, urlsplit(url).hostname != urlsplit(self.home).hostname, len(path)

    def _is_policy(self, page):
        """True if the page's own text, without lines that are also on the home page, reads like the policy."""
        text = "\n".join(t for t in page["text"].splitlines() if t not in self.home_lines).lower()
        return _has(text, self.policy["words"]) and len({s.lower() for s in self.policy["signs"]
                                                         if s.lower() in text}) >= 2

    def _follow(self, tries):
        """Read the most likely links, and links found on those pages, until the policy turns up."""
        for _ in range(tries):
            ranked = [(self._order(*link), i) for i, link in enumerate(self.links)
                      if link[0].rstrip("/") not in self.tried]
            ranked = sorted(r for r in ranked if r[0])
            if not ranked:
                return None
            (tier, *_rest), i = ranked[0]
            url, _path, label = self.links[i]
            page = self.load(url)
            if page:
                page.update(asked=url, label=label, named=tier < 2)
                self.read.append(page)
                self._gather(page)
                if page["named"] and self._is_policy(page):
                    return page
        return None

    def _guess(self):
        """Try the offer's common addresses. A page that does not read like the policy is not kept."""
        for path in self.policy["paths"]:
            url = urljoin(self.home, path)
            page = None if url in self.tried else self.load(url, guess=True)
            if page and self._is_policy(page):
                return page
        return None

    def _sitemap(self):
        """Add the addresses in the site's sitemap to the links. Reads at most 2 sitemap files."""
        url = urljoin(self.home, "/sitemap.xml")
        for _ in range(2):
            self.asked = url
            try:
                base, body = self.site.get(url, "xml")
            except (Refused, OutOfRequests):
                raise
            except GTMError:
                return  # no sitemap, or one that cannot be read
            found = [unescape(u) for u in re.findall(r"<loc>\s*([^<\s]{1,500})\s*</loc>", body)]
            if "<sitemapindex" not in body:
                self.links += _own_links([(u, "") for u in found], base, self.site.domain)
                return
            named = [u for u in found if SITEMAP_NAME.match(u.split("?")[0].rsplit("/", 1)[-1].lower())
                     and not _skipped_sitemap(u, self.site.domain)]
            if not named:
                return
            url = named[0]

    def find(self):
        """Links first, then common addresses, then the sitemap. Returns the policy page or None."""
        page = self._follow(LINK_TRIES) or self._guess()
        if not page:
            self._sitemap()
            page = self._follow(SITEMAP_TRIES)
        return page


def _reusable(path, max_age_days):
    """The saved record if its pages were read well and recently enough (None: any age), else None."""
    try:
        record = load_json(path)
        age = datetime.now(timezone.utc) - datetime.fromisoformat(record["fetched"])
    except (GTMError, KeyError, TypeError, ValueError):
        return None
    too_old = max_age_days is not None and age.total_seconds() > 86400 * max_age_days
    return None if record.get("error") or too_old else record


def _read(site, url, words, policy, skip=False):
    """Load and clean one page. Adds its final address and the addresses in its scripts."""
    url, html = site.get(url, skip=True) if skip else site.get(url)
    page = clean(html, words, policy["words"] if policy else ())
    page.update(url=url, scripts=embedded_links(html))
    return page


def collect(company, offer, folder, max_age_days=7, refresh=False):
    """Read a company's home page and a few more pages. Saves and returns the record."""
    path = folder / (company["domain"] + ".json")
    saved = None if refresh else _reusable(path, max_age_days)
    if saved:
        return saved
    record = {"name": company["name"], "website": company["website"], "domain": company["domain"],
              "fetched": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "error": None, "pages": [], "notes": []}
    policy = offer.get("policy_page")
    words = list(offer["page_words"]) + [k for c in offer["criteria"] + offer["disqualifiers"]
                                          for k in c["keywords"]]
    site = Site(company["domain"])
    try:
        home = _read(site, company["website"], words, policy)
        if len(home["text"]) < 200:
            raise GTMError("almost no readable text (the page may need JavaScript)")
    except GTMError as e:
        record["error"] = str(e)
        save_json(path, record)
        return record
    _add_page(record, home["url"], home)
    finder = _Finder(site, home, policy, words, record["notes"])
    found = stopped = None
    try:
        found = finder.find() if policy else None
    except (Refused, OutOfRequests) as e:
        stopped = e
    best = found or next((p for p in finder.read if p["named"]), None)
    if best:
        _add_page(record, best["url"], best)
    # Then one page for each other page word. Pages already read come first and cost no request.
    have = {p["asked"]: p for p in finder.read if p is not best}
    links = [(p["asked"], p["label"]) for p in have.values()]
    links += [(u, label) for u, _, label in finder.links if u.rstrip("/") not in finder.tried]
    page_words = [w for w in offer["page_words"] if not (policy and _has(w, policy["words"]))]
    for link in pick_links(links, home["url"], company["domain"], page_words):
        if len(record["pages"]) >= MAX_PAGES:
            break
        page = have.pop(link, None)
        if not page and not stopped:
            try:
                page = finder.load(link)
            except (Refused, OutOfRequests) as e:
                stopped = e
        if page:
            _add_page(record, page["url"], page)
    for page in have.values():
        if len(record["pages"]) < MAX_PAGES:
            _add_page(record, page["url"], page)
    _add_notes(record, finder, found, best, stopped)
    save_json(path, record)
    return record


def _add_notes(record, finder, found, best, stopped):
    """Say in plain words whether the site refused or the policy page was not found."""
    name = finder.policy["name"] if finder.policy else None
    if isinstance(stopped, Refused):
        missed = ", so its %s could not be checked" % name if name and not found else ""
        record["notes"].append("%s: %s. No more pages of this site were requested%s." % (finder.asked, stopped, missed))
        return
    if stopped:
        record["notes"].append("Stopped early: %s." % stopped)
    if name and not found:
        limited = bool(stopped) or finder.blocked
        kept = {p["url"] for p in record["pages"]}
        help_page = next((p for p in finder.read if not p["named"] and p["url"] in kept and finder._is_policy(p)), None)
        if help_page:  # a kept page may have the rules, so do not suggest they are missing
            note = "No separate %s page was found on this site. Another page mentions it and may have the rules: %s." % (
                name, help_page["url"])
        else:
            note = "No separate %s page was found %s." % (name, "among the pages that could be read" if limited else "on this site")
        if best:
            note += " A page with a similar name was read, but it does not read like the policy: %s" % best["url"]
        elif finder.outside:
            note += " A link to it leads to another site (%s), which is not read." % finder.outside
        record["notes"].append(note)


def _add_page(record, url, page):
    """Keep a page unless it is nearly empty or a copy of an earlier page."""
    text = page["text"]
    if len(text) < 50 or any(text == p["text"] for p in record["pages"]):
        return
    record["pages"].append({"id": "p%d" % (len(record["pages"]) + 1), "url": url, "text": text,
                            "shortened": page["shortened"], "removed": page["removed"], "hidden": page["hidden"]})


def pages_sha(record):
    """A fingerprint of the saved pages."""
    data = json.dumps([[p["url"], p["text"]] for p in record["pages"]])
    return hashlib.sha256(data.encode("utf-8")).hexdigest()
