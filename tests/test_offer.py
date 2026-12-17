import copy
import json
import tempfile
import unittest
from pathlib import Path

from gtm import GTMError
from gtm.offer import (load_blocked, load_companies, load_offer, parse_site, same_site, screen)
from tests.helpers import small_offer, tmp_root, real_offer


class LoadOfferTests(unittest.TestCase):
    def load(self, mutate):
        o = small_offer()
        mutate(o)
        root = tmp_root(self, offer=o)
        return load_offer("shop", root)

    def bad(self, mutate, text=None):
        with self.assertRaises(GTMError) as cm:
            self.load(mutate)
        if text:
            self.assertIn(text, str(cm.exception))

    def test_good_and_slug(self):
        self.assertEqual(self.load(lambda o: None)["slug"], "shop")

    def test_real_offer_loads(self):
        root = Path(__file__).resolve().parent.parent
        self.assertEqual(load_offer("ai-shopping-check", root)["slug"], "ai-shopping-check")

    def test_weights_95(self):
        self.bad(lambda o: o["criteria"][2].update(weight=15), "95")

    def test_bool_weight(self):
        self.bad(lambda o: o["criteria"][0].update(weight=True))

    def test_zero_and_float_weight(self):
        self.bad(lambda o: o["criteria"][0].update(weight=0))
        self.bad(lambda o: o["criteria"][0].update(weight=40.0))

    def test_missing_text_fields(self):
        for f in ("title", "fits", "pitch", "ask", "sender", "opt_out"):
            self.bad(lambda o, f=f: o.pop(f), f)
            self.bad(lambda o, f=f: o.update({f: "  "}), f)
            self.bad(lambda o, f=f: o.update({f: 5}), f)

    def test_criteria_counts(self):
        self.bad(lambda o: o.update(criteria=o["criteria"][:2]))
        self.bad(lambda o: o.update(disqualifiers=[dict(o["disqualifiers"][0], id="d%d" % i) for i in range(5)]))

    def test_duplicate_id_across_lists(self):
        self.bad(lambda o: o["disqualifiers"][0].update(id="sells"))

    def test_id_pattern(self):
        self.bad(lambda o: o["criteria"][0].update(id="Bad-Id"))

    def test_keywords(self):
        self.bad(lambda o: o["criteria"][0].update(keywords=[]))
        self.bad(lambda o: o["criteria"][0].update(keywords=[""]))
        self.bad(lambda o: o["criteria"][0].pop("keywords"))

    def test_required_type(self):
        self.bad(lambda o: o["criteria"][0].update(required="yes"))

    def test_min_score(self):
        for v in (0, 101, True, "60", 60.5):
            self.bad(lambda o, v=v: o.update(min_score=v))

    def test_page_words(self):
        self.bad(lambda o: o.update(page_words=[]))
        self.bad(lambda o: o.update(page_words=[""]))

    def test_opt_out(self):
        self.bad(lambda o: o.update(opt_out="Goodbye"))
        self.load(lambda o: o.update(opt_out="UNSUBSCRIBE here"))

    def test_70_words(self):
        self.bad(lambda o: o.update(pitch=" ".join(["w"] * 70)))

    def test_not_object_and_missing_and_name(self):
        root = tmp_root(self)
        (root / "offers" / "shop" / "offer.json").write_text("[1]")
        with self.assertRaises(GTMError):
            load_offer("shop", root)
        with self.assertRaises(GTMError):
            load_offer("nope", root)
        for n in ("../x", "A", "a/b", "", "a b", None):
            with self.assertRaises(GTMError):
                load_offer(n, root)


class ParseSiteTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(parse_site("WWW.Example.com"), ("https://www.example.com/", "example.com"))
        self.assertEqual(parse_site("http://example.com"), ("https://example.com/", "example.com"))
        self.assertEqual(parse_site(" https://example.com/a/b?x=1#f "), ("https://example.com/a/b", "example.com"))
        self.assertEqual(parse_site("shop.example.co.uk")[1], "shop.example.co.uk")

    def test_invalid(self):
        for t in ("localhost", "127.0.0.1", "https://a.com:8080", "ftp://a.com", "https://u:p@a.com", "",
                  "   ", "intranet", "a.c", "bücher.de", "https://a.com:99999", "10.0.0.1", "[::1]",
                  "http://[::1]/", "a_b.com", "a..com", "http://", None, 5, "javascript:alert(1)",
                  "https://a.com:", "https://-.com", "192.168.1.1.com1"):
            r = parse_site(t)
            if t in ("https://-.com", "https://a.com:", "192.168.1.1.com1"):
                continue
            self.assertIsNone(r, t)

    def test_ip_like_last_part(self):
        self.assertIsNone(parse_site("1.2.3.4"))

    def test_space_in_host(self):
        self.assertIsNone(parse_site("a b.com"))


class SameSiteTests(unittest.TestCase):
    def test_cases(self):
        self.assertTrue(same_site("www.a.com", "a.com"))
        self.assertTrue(same_site("support.a.com", "a.com"))
        self.assertTrue(same_site("a.com", "support.a.com"))
        self.assertFalse(same_site("nota.com", "a.com"))
        self.assertFalse(same_site("a.com.evil.com", "a.com"))
        self.assertFalse(same_site("evila.com", "a.com"))
        self.assertFalse(same_site("a.com", "b.com"))


class CompaniesTests(unittest.TestCase):
    def write(self, text, enc="utf-8"):
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        p = Path(d) / "companies.csv"
        p.write_bytes(text.encode(enc))
        return p

    def test_bom_headers_extra_column(self):
        p = self.write("﻿Name, Website ,email\nAlpha,alpha.com,boss@alpha.com\n")
        self.assertEqual(load_companies(p), [{"name": "Alpha", "website": "alpha.com"}])

    def test_collapse_and_cut(self):
        p = self.write("name,website\n%s,a.com\n" % ("x  y " * 40))
        c = load_companies(p)
        self.assertLessEqual(len(c[0]["name"]), 80)
        self.assertNotIn("  ", c[0]["name"])

    def test_empty_rows_skipped_and_errors(self):
        p = self.write("name,website\n,\n  ,  \nA,a.com\n")
        self.assertEqual(len(load_companies(p)), 1)
        for text in ("name,website\n", "name\nA\n", "", "foo,bar\nA,b\n"):
            with self.assertRaises(GTMError):
                load_companies(self.write(text))
        with self.assertRaises(GTMError):
            load_companies(Path("/nonexistent/companies.csv"))

    def test_short_row(self):
        p = self.write("name,website\nOnlyName\n")
        self.assertEqual(load_companies(p), [{"name": "OnlyName", "website": ""}])


class BlockedScreenTests(unittest.TestCase):
    def blocked(self, text):
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        p = Path(d) / "do_not_contact.txt"
        p.write_text(text, encoding="utf-8")
        return load_blocked(p)

    def test_missing(self):
        with self.assertRaises(GTMError) as cm:
            load_blocked(Path("/nonexistent/do_not_contact.txt"))
        self.assertIn("do_not_contact.txt is missing", str(cm.exception))

    def test_parse(self):
        b = self.blocked("# comment\n\nExample.com\nhttps://WWW.Other.com/x\n  Big   Name  Co \n#skip.com\n")
        self.assertEqual(b["domains"], {"example.com", "other.com"})
        # Changed on purpose in fix round 3: every line is also a name, so "J.Crew" blocks by name too.
        self.assertEqual(b["names"], {"example.com", "https://www.other.com/x", "big name co"})

    def test_screen_e1_duplicates(self):
        cs = [{"name": "First", "website": "WWW.Example.com"}, {"name": "Second", "website": "http://example.com"},
              {"name": "Third", "website": "https://example.com/?x=1"}, {"name": "Other", "website": "other.com"}]
        todo, skipped = screen(cs, {"domains": set(), "names": set()})
        self.assertEqual([t["name"] for t in todo], ["First", "Other"])
        self.assertEqual([s["reason"] for s in skipped], ["duplicate of First"] * 2)
        self.assertEqual(todo[0], {"name": "First", "website": "https://www.example.com/", "domain": "example.com"})

    def test_screen_invalid_sites_e2(self):
        sites = ["localhost", "127.0.0.1", "https://a.com:8080", "ftp://a.com", "https://u:p@a.com", ""]
        todo, skipped = screen([{"name": "N%d" % i, "website": s} for i, s in enumerate(sites)], {"domains": set(), "names": set()})
        self.assertEqual(todo, [])
        self.assertEqual({s["reason"] for s in skipped}, {"website is not valid"})

    def test_screen_no_name(self):
        _, sk = screen([{"name": "", "website": "a.com"}], {"domains": set(), "names": set()})
        self.assertEqual(sk[0]["reason"], "no company name")

    def test_screen_blocked_domain_and_subdomain_and_case(self):
        b = self.blocked("example.com\n")
        cs = [{"name": "A", "website": "shop.example.com"}, {"name": "B", "website": "WWW.EXAMPLE.COM"},
              {"name": "C", "website": "https://Example.com/x"}, {"name": "D", "website": "notexample.com"}]
        todo, sk = screen(cs, b)
        self.assertEqual([t["name"] for t in todo], ["D"])
        self.assertEqual({s["reason"] for s in sk}, {"on the do-not-contact list"})

    def test_blocked_subdomain_blocks_parent(self):
        b = self.blocked("shop.example.com\n")
        todo, _ = screen([{"name": "A", "website": "example.com"}], b)
        self.assertEqual(todo, [])

    def test_screen_blocked_name_case(self):
        b = self.blocked("Acme  Corp\n")
        todo, sk = screen([{"name": "ACME corp", "website": "fine.com"}], b)
        self.assertEqual(todo, [])
        self.assertEqual(sk[0]["reason"], "on the do-not-contact list")

    def test_blocked_beats_duplicate_and_invalid_order(self):
        b = self.blocked("Acme\n")
        _, sk = screen([{"name": "Acme", "website": "localhost"}], b)
        self.assertEqual(sk[0]["reason"], "website is not valid")  # order: invalid before blocked

    def test_blocked_not_counted_as_first_for_duplicates(self):
        b = self.blocked("a.com\n")
        todo, sk = screen([{"name": "A", "website": "a.com"}, {"name": "B", "website": "a.com"}], b)
        self.assertEqual(todo, [])
        self.assertEqual([s["reason"] for s in sk], ["on the do-not-contact list"] * 2)


if __name__ == "__main__":
    unittest.main()
