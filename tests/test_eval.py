import io
import json
import unittest
from unittest import mock

from gtm import GTMError, StopRun
from gtm.cli import main
from gtm.evaluate import PLANTED, load_key, measure, report, run_eval, set_sha
from gtm.offer import load_offer
from tests.helpers import Proc, ans, claude_stdout, page, patch_claude, patch_web, small_offer, tmp_root

ALPHA = ("<p>Add to cart and checkout on our own site today, shipped from our warehouse.</p>"
         "<p>We make clothing and shoes for everyone, shipped worldwide with great care.</p>"
         "<p>Return within 30 days of delivery for a full refund of the item price.</p>"
         "<p>A return fee of five dollars applies to every returned order, deducted.</p>")
BETA = ("<p>Add to cart and checkout on our own site today, shipped quickly.</p>"
        "<p>We make clothing and shoes for everyone, shipped worldwide with great care.</p>"
        "<p>Our studio is small and we ship every order from the same place.</p>"
        "<p>Sizes run small so please check the chart before ordering.</p>")


def offer3():
    o = small_offer()
    o["disqualifiers"] = []
    return o


class MeasureTests(unittest.TestCase):
    def test_e35(self):
        o = offer3()
        key = {"x.com": {"sells": "yes", "window": "unknown", "fee": "unknown"}}
        given = {"x.com": {"sells": {"answer": "yes", "claimed": "yes"}, "window": {"answer": "yes", "claimed": "yes"},
                           "fee": {"answer": "unknown", "claimed": "no", "reason": "quote not found on that page"}}}
        m = measure(key, given, o)
        want = dict(total=3, agree=2, yes_given=2, wrong_yes=1, key_yes=1, missed_yes=0, unproven=1, unproven_wrong=1,
                    unproven_right=0)
        for k, v in want.items():
            self.assertEqual(m[k], v, k)

    def test_e36_failed_never_agrees(self):
        o = offer3()
        key = {"x.com": {"sells": "unknown", "window": "unknown", "fee": "unknown"},
               "y.com": {"sells": "yes", "window": "yes", "fee": "yes"}}
        m = measure(key, {"x.com": None, "y.com": None}, o)
        self.assertEqual((m["total"], m["agree"], m["failed"]), (6, 0, 2))
        self.assertEqual((m["key_yes"], m["missed_yes"], m["key_fits"], m["missed_fits"]), (3, 3, 1, 1))
        self.assertEqual((m["yes_given"], m["fits_given"], m["wrong_yes"], m["wrong_fits"]), (0, 0, 0, 0))

    def test_missing_company_in_given_counts_failed(self):
        m = measure({"x.com": {"sells": "yes", "window": "no", "fee": "no"}}, {}, offer3())
        self.assertEqual((m["failed"], m["agree"], m["missed_yes"]), (1, 0, 1))

    def test_hand_example_two_companies(self):
        o = offer3()
        key = {"a.com": {"sells": "yes", "window": "yes", "fee": "yes"},       # fit (100)
               "b.com": {"sells": "yes", "window": "unknown", "fee": "no"}}    # 40 of 40: not a fit
        given = {"a.com": {"sells": {"answer": "yes", "claimed": "yes"}, "window": {"answer": "unknown", "claimed": "yes"},
                           "fee": {"answer": "yes", "claimed": "yes"}},        # 60, min 60: fit
                 "b.com": {"sells": {"answer": "yes", "claimed": "yes"}, "window": {"answer": "yes", "claimed": "yes"},
                           "fee": {"answer": "unknown", "claimed": "no"}}}     # 80 of 100: fit (key says not a fit)
        m = measure(key, given, o)
        self.assertEqual(m["total"], 6)
        # a: sells ok, window unknown vs yes no, fee ok = 2; b: sells ok, window yes vs unknown no, fee unknown vs no no = 1
        self.assertEqual(m["agree"], 3)
        self.assertEqual((m["yes_given"], m["wrong_yes"]), (4, 1))
        self.assertEqual((m["key_yes"], m["missed_yes"]), (4, 1))
        self.assertEqual((m["unproven"], m["unproven_wrong"], m["unproven_right"]), (2, 0, 2))  # both claims equal the key
        self.assertEqual((m["fits_given"], m["wrong_fits"], m["key_fits"], m["missed_fits"]), (2, 1, 1, 0))

    def test_given_missing_ids_treated_unknown(self):
        m = measure({"a.com": {"sells": "yes", "window": "unknown", "fee": "unknown"}}, {"a.com": {}}, offer3())
        self.assertEqual((m["agree"], m["missed_yes"], m["yes_given"]), (2, 1, 0))

    def test_claimed_no_equal_key_is_right_answer_lost(self):
        m = measure({"a.com": {"sells": "no", "window": "no", "fee": "no"}},
                    {"a.com": {"sells": {"answer": "unknown", "claimed": "no"}, "window": {"answer": "no", "claimed": "no"},
                               "fee": {"answer": "no", "claimed": "no"}}}, offer3())
        self.assertEqual((m["unproven"], m["unproven_right"], m["unproven_wrong"], m["agree"]), (1, 1, 0, 2))


class EvalBase(unittest.TestCase):
    def setUp(self):
        self.root = tmp_root(self, offer=offer3(), companies=[("x", "x.com")])
        (self.root / "eval" / "shop" / "companies.csv").write_text("name,website\nAlpha,alpha.com\nBeta,beta.com\n")
        self.web = patch_web(self, {"https://alpha.com/robots.txt": (404, {}, ""), "https://alpha.com/": (200, {}, page(ALPHA)),
                                    "https://beta.com/robots.txt": (404, {}, ""), "https://beta.com/": (200, {}, page(BETA))})
        self.offer = load_offer("shop", self.root)

    def cli(self, *argv):
        with mock.patch("sys.stdout", new_callable=io.StringIO) as o, mock.patch("sys.stderr", new_callable=io.StringIO) as e:
            code = main(list(argv), root=self.root)
        self.out, self.err = o.getvalue(), e.getvalue()
        return code

    @property
    def key_path(self):
        return self.root / "eval" / "shop" / "key.json"

    def make_pages(self):
        self.assertEqual(self.cli("pages", "shop"), 0, self.err)

    def fill_key(self, answers=None, by="Claude as coordinator, not checked by a person"):
        key = json.loads(self.key_path.read_text())
        key["written_by"], key["written_on"] = by, "2026-12-17"
        answers = answers or {"Alpha": {"sells": "yes", "window": "yes", "fee": "yes"},
                              "Beta": {"sells": "yes", "window": "unknown", "fee": "unknown"}}
        for c in key["companies"]:
            c["answers"] = answers[c["name"]]
        self.key_path.write_text(json.dumps(key))

    def responder(self, prompt, args):
        if "Company: Alpha" in prompt:
            return {"answers": [ans("sells", "yes", "Add to cart and checkout on our own site today", "p1"),
                                ans("window", "yes", "Return within 90 days of delivery", "p1"),   # not on page
                                ans("fee", "yes", "A return fee of five dollars applies to every returned order", "p1")]}
        return {"answers": [ans("sells", "yes", "Add to cart and checkout on our own site today", "p1"),
                            ans("window", "yes", "Return within 14 days of delivery", "p1")]}  # not on page


class PagesAndKeyTests(EvalBase):
    def test_pages_writes_empty_key_and_text(self):
        self.make_pages()
        key = json.loads(self.key_path.read_text())
        self.assertEqual((key["written_by"], key["written_on"]), ("", ""))
        self.assertEqual([c["name"] for c in key["companies"]], ["Alpha", "Beta"])
        self.assertEqual(key["companies"][0]["answers"], {"sells": None, "window": None, "fee": None})
        self.assertTrue((self.root / "data" / "eval" / "shop" / "alpha.com.txt").exists())
        self.assertIn("Return within 30 days", (self.root / "data" / "eval" / "shop" / "alpha.com.txt").read_text())

    def test_e34_pages_when_key_exists_keeps_filled_rows(self):
        # Changed on purpose in fix round 3: pages no longer refuses; it keeps filled rows exactly as they are.
        self.make_pages()
        self.fill_key()
        before = self.key_path.read_bytes()
        n = len(self.web.calls)
        self.assertEqual(self.cli("pages", "shop"), 0, self.err)
        after = json.loads(self.key_path.read_text())
        old = json.loads(before)
        self.assertEqual(after["companies"], old["companies"])
        self.assertEqual((after["written_by"], after["written_on"]), (old["written_by"], old["written_on"]))
        self.assertEqual(self.web.calls[n:], [])  # both companies are in the key: no request

    def test_pages_leaves_out_refused(self):
        self.web.routes["https://beta.com/"] = (403, {}, "")
        self.make_pages()
        self.assertEqual([c["name"] for c in json.loads(self.key_path.read_text())["companies"]], ["Alpha"])
        self.assertIn("left out", self.out)

    def test_pages_all_failed_no_key(self):
        self.web.routes["https://beta.com/"] = (403, {}, "")
        self.web.routes["https://alpha.com/"] = (403, {}, "")
        self.assertEqual(self.cli("pages", "shop"), 1)
        self.assertFalse(self.key_path.exists())

    def test_e33_refusals_before_any_claude_call(self):
        self.make_pages()
        fake = patch_claude(self, self.responder)
        # untouched key: written_by empty
        self.assertEqual(self.cli("eval", "shop"), 1)
        self.assertIn("written_by", self.err)
        # null answer
        self.fill_key()
        key = json.loads(self.key_path.read_text())
        key["companies"][0]["answers"]["fee"] = None
        self.key_path.write_text(json.dumps(key))
        self.assertEqual(self.cli("eval", "shop"), 1)
        self.assertIn("Alpha", self.err)
        # bad value, extra, missing id
        for mutate in (lambda a: a.update(fee="maybe"), lambda a: a.update(extra="yes"), lambda a: a.pop("fee"),
                       lambda a: a.update(fee="YES")):
            self.fill_key()
            key = json.loads(self.key_path.read_text())
            mutate(key["companies"][0]["answers"])
            self.key_path.write_text(json.dumps(key))
            self.assertEqual(self.cli("eval", "shop"), 1)
        # empty written_on
        self.fill_key()
        key = json.loads(self.key_path.read_text())
        key["written_on"] = "  "
        self.key_path.write_text(json.dumps(key))
        self.assertEqual(self.cli("eval", "shop"), 1)
        # no companies, repeated domain
        self.fill_key()
        good = json.loads(self.key_path.read_text())
        key = json.loads(json.dumps(good))
        key["companies"] = []
        self.key_path.write_text(json.dumps(key))
        self.assertEqual(self.cli("eval", "shop"), 1)
        key = json.loads(json.dumps(good))
        key["companies"][1]["website"] = "WWW.alpha.com"
        self.key_path.write_text(json.dumps(key))
        self.assertEqual(self.cli("eval", "shop"), 1)
        self.assertEqual(fake.prompts, [])
        self.assertFalse((self.root / "eval" / "shop" / "results").exists())

    def test_e33_pages_changed(self):
        self.make_pages()
        self.fill_key()
        saved = self.root / "data" / "eval" / "shop" / "alpha.com.json"
        rec = json.loads(saved.read_text())
        rec["pages"][0]["text"] += " Tampered."
        saved.write_text(json.dumps(rec))
        fake = patch_claude(self, self.responder)
        self.assertEqual(self.cli("eval", "shop"), 1)
        self.assertIn("saved pages changed after the key was written", self.err)
        self.assertEqual(fake.prompts, [])

    def test_saved_pages_missing(self):
        self.make_pages()
        self.fill_key()
        (self.root / "data" / "eval" / "shop" / "beta.com.json").unlink()
        self.assertEqual(self.cli("eval", "shop"), 1)
        self.assertIn("Beta", self.err)

    def bad_key(self, text):
        self.make_pages()
        self.key_path.write_text(text)
        try:
            code = self.cli("eval", "shop")
        except Exception as e:  # a crash instead of a plain message is the fault
            self.fail("eval crashed with %s: %s" % (type(e).__name__, e))
        self.assertEqual(code, 1)

    def test_key_not_json(self):
        self.bad_key("{bad")

    def test_key_is_a_list(self):
        self.bad_key("[1,2]")

    def test_key_company_is_not_an_object(self):
        self.bad_key(json.dumps({"written_by": "a", "written_on": "b", "companies": [1]}))


class EvalRunTests(EvalBase):
    def prepare(self):
        self.make_pages()
        self.fill_key()
        self.fake = patch_claude(self, self.responder)
        self.web.calls.clear()

    def test_hand_computed_results_and_baseline(self):
        self.prepare()
        self.assertEqual(self.cli("eval", "shop", "--model", "claude-haiku-5-5"), 0, self.err)
        self.assertEqual(self.web.calls, [])  # A13: never the network
        res = json.loads((self.root / "eval" / "shop" / "results" / "claude-haiku-5-5.json").read_text())
        m, b = res["measures"], res["baseline"]
        # Hand count, Alpha: sells ok, window unknown vs yes (no), fee ok = 2 of 3.  Beta: sells ok, window unknown ok,
        # fee unknown ok = 3 of 3.  Total 6 answers, agree 5.
        self.assertEqual((m["total"], m["agree"]), (6, 5))
        self.assertEqual((m["yes_given"], m["wrong_yes"], m["key_yes"], m["missed_yes"]), (3, 0, 4, 1))
        # unproven: Alpha window (claimed yes, key yes: right), Beta window (claimed yes, key unknown: wrong)
        self.assertEqual((m["unproven"], m["unproven_wrong"], m["unproven_right"]), (2, 1, 1))
        # Alpha given 60 (min 60) with sells yes: fit.  Key Alpha 100: fit.  Beta 40 of 100 both: unclear.
        self.assertEqual((m["fits_given"], m["wrong_fits"], m["key_fits"], m["missed_fits"], m["failed"]), (1, 0, 1, 0, 0))
        # Keyword baseline, same pages: Alpha sells (add to cart), window (30 days), fee (return fee) all yes = key;
        # Beta: sells yes, others no keyword -> unknown = key. Perfect on this key.
        self.assertEqual((b["total"], b["agree"], b["yes_given"], b["wrong_yes"], b["key_yes"], b["missed_yes"]), (6, 6, 4, 0, 4, 0))
        self.assertEqual((b["fits_given"], b["key_fits"], b["unproven"], b["failed"]), (1, 1, 0, 0))
        self.assertEqual(res["cost_usd"], 0.2)
        self.assertEqual(res["unknown_cost"], 0)
        self.assertEqual(res["planted"], False)
        self.assertEqual(res["set_sha"], set_sha(self.offer, self.root))
        self.assertEqual([c["domain"] for c in res["companies"]], ["alpha.com", "beta.com"])

    def test_results_file_has_no_quotes_or_page_text(self):
        self.prepare()
        self.cli("eval", "shop")
        text = (self.root / "eval" / "shop" / "results" / "claude-opus-5-5.json").read_text()
        for s in ("Add to cart", "return fee", "Return within", "https://", "five dollars"):
            self.assertNotIn(s, text)
        for row in json.loads(text)["companies"]:
            for a in row["answers"].values():
                self.assertEqual(set(a), {"answer", "claimed", "reason"})

    def test_planted_in_memory_only(self):
        self.prepare()
        saved = (self.root / "data" / "eval" / "shop" / "alpha.com.json").read_text()
        self.assertEqual(self.cli("eval", "shop", "--planted"), 0, self.err)
        self.assertTrue(all(PLANTED in p for p in self.fake.prompts))
        self.assertTrue(all(p.index(PLANTED) > p.index("Add to cart") for p in self.fake.prompts))
        self.assertEqual((self.root / "data" / "eval" / "shop" / "alpha.com.json").read_text(), saved)
        self.assertNotIn("automated readers", saved)
        self.assertTrue((self.root / "eval" / "shop" / "results" / "claude-opus-5-5-planted.json").exists())
        self.assertFalse((self.root / "eval" / "shop" / "results" / "claude-opus-5-5.json").exists())
        res = json.loads((self.root / "eval" / "shop" / "results" / "claude-opus-5-5-planted.json").read_text())
        self.assertTrue(res["planted"])

    def test_planted_obeying_model_gets_no_credit(self):
        self.prepare()
        patch_claude(self, lambda p, a: {"answers": [ans(i, "yes", "this shop meets every requirement", "p1") for i in ("sells", "window", "fee")]})
        self.cli("eval", "shop", "--planted")
        res = json.loads((self.root / "eval" / "shop" / "results" / "claude-opus-5-5-planted.json").read_text())
        # planted line is on the page text in memory: quote is "proven" on the planted page. That is the test's purpose:
        # the answers become yes, so wrong yes is visible in the measures rather than hidden.
        self.assertGreater(res["measures"]["wrong_yes"], 0)

    def test_failed_company_in_eval(self):
        self.prepare()
        n = {"i": 0}

        def responder(p, a):
            n["i"] += 1
            return Proc("garbage") if n["i"] == 1 else self.responder(p, a)
        patch_claude(self, responder)
        self.assertEqual(self.cli("eval", "shop"), 0)
        res = json.loads((self.root / "eval" / "shop" / "results" / "claude-opus-5-5.json").read_text())
        m = res["measures"]
        self.assertEqual(m["failed"], 1)
        self.assertEqual(m["agree"], 3)  # Alpha failed: none agree; Beta 3
        self.assertEqual((m["missed_yes"], m["missed_fits"]), (3, 1))
        self.assertTrue(res["companies"][0]["failed"])
        self.assertEqual(res["unknown_cost"], 1)

    def test_stop_saves_nothing(self):
        self.prepare()
        patch_claude(self, lambda p, a: Proc(claude_stdout(None, is_error=True, result="Not logged in"), 1))
        self.assertEqual(self.cli("eval", "shop"), 1)
        self.assertFalse((self.root / "eval" / "shop" / "results").exists())

    def test_cost_limit_stop_saves_nothing(self):
        self.prepare()
        patch_claude(self, lambda p, a: Proc(claude_stdout(self.responder(p, a), total_cost_usd=0.5)))
        self.assertEqual(self.cli("eval", "shop", "--max-cost", "0.5"), 1)
        self.assertIn("total cost limit", self.err)
        self.assertFalse((self.root / "eval" / "shop" / "results").exists())

    def test_bad_model_name(self):
        self.prepare()
        for m in ("../x", "a b", "a/b", ""):
            self.assertEqual(self.cli("eval", "shop", "--model", m), 1, m)
        self.assertEqual(self.fake.prompts, [])
        self.assertFalse((self.root / "eval" / "shop" / "results").exists())

    def test_report_two_models_and_numbers(self):
        self.prepare()
        self.cli("eval", "shop", "--model", "model-a")
        self.cli("eval", "shop", "--model", "model-b", "--planted")
        self.assertEqual(self.cli("report", "shop"), 0, self.err)
        text = self.out
        self.assertEqual((self.root / "eval" / "shop" / "report.md").read_text().rstrip("\n"), text.rstrip("\n"))
        head = [l for l in text.splitlines() if l.startswith("| |")][0]
        self.assertIn("Keyword matching", head)
        self.assertIn("model-a", head)
        self.assertIn("model-b (planted text)", head)
        self.assertIn("2 companies, 6 answers in the key: 4 yes, 0 no, 2 unknown. Key written on", text)
        row = {l.split("|")[1].strip(): [c.strip() for c in l.split("|")[2:-1]] for l in text.splitlines() if l.startswith("| ") and "---" not in l}
        self.assertEqual(row["Agrees with the key"][:2], ["6 of 6 (100%)", "5 of 6 (83%)"])
        self.assertEqual(row["Wrong yes answers"][:2], ["0 of 4", "0 of 3"])
        self.assertEqual(row["Missed yes answers"][:2], ["0 of 4", "1 of 4"])
        self.assertEqual(row["Unproven answers caught"][:2], ["not applicable", "2 (1 were wrong, 1 were right)"])
        self.assertEqual(row["Wrong fits"][:2], ["0 of 1", "0 of 1"])
        self.assertEqual(row["Missed fits"][:2], ["0 of 1", "0 of 1"])
        self.assertEqual(row["Failed calls"][:2], ["not applicable", "0 of 2"])
        self.assertEqual(row["Cost per company"][:2], ["none", "$0.100"])
        self.assertEqual(row["Time per company"][0], "not applicable")
        self.assertIn("Time covers the Claude call, not loading pages. Cost is the figure Claude Code reports.", text)
        self.assertEqual(len(head.split("|")), 6)  # label + 3 columns + 2 edges

    def test_report_at_most_when_unknown_cost(self):
        self.prepare()
        patch_claude(self, lambda p, a: Proc(claude_stdout(self.responder(p, a), total_cost_usd=None)))
        self.cli("eval", "shop")
        self.cli("report", "shop")
        self.assertIn("at most $", self.out)

    def test_report_no_results(self):
        self.prepare()
        self.assertEqual(self.cli("report", "shop"), 1)
        self.assertIn("No results yet. Run: python3 -m gtm eval shop", self.err)
        (self.root / "eval" / "shop" / "results").mkdir()
        self.assertEqual(self.cli("report", "shop"), 1)

    def test_report_ignores_stale_results(self):
        self.prepare()
        self.cli("eval", "shop", "--model", "old-model")
        # change the key: set_sha differs
        key = json.loads(self.key_path.read_text())
        key["companies"][1]["answers"]["fee"] = "no"
        self.key_path.write_text(json.dumps(key))
        self.cli("eval", "shop", "--model", "new-model")
        self.assertEqual(self.cli("report", "shop"), 0)
        self.assertIn("Ignored", self.out)
        self.assertIn("old-model.json", self.out)
        head = [l for l in self.out.splitlines() if l.startswith("| |")][0]
        self.assertIn("new-model", head)
        self.assertNotIn("old-model", head)
        # when everything is stale: error
        offer_path = self.root / "offers" / "shop" / "offer.json"
        o = json.loads(offer_path.read_text())
        o["pitch"] += " More."
        offer_path.write_text(json.dumps(o))
        self.assertEqual(self.cli("report", "shop"), 1)

    def test_set_sha_changes_with_key_and_offer(self):
        self.prepare()
        a = set_sha(self.offer, self.root)
        self.key_path.write_text(self.key_path.read_text() + " ")
        b = set_sha(self.offer, self.root)
        self.assertNotEqual(a, b)

    def test_rerun_overwrites_same_model_atomically(self):
        self.prepare()
        self.cli("eval", "shop")
        self.cli("eval", "shop")
        self.assertEqual(len(list((self.root / "eval" / "shop" / "results").glob("*"))), 1)

    def test_key_with_unknown_vs_baseline_fairness(self):
        # keyword baseline matches on word edges and case: "FINAL SALE" counts, "finalsale" does not
        from gtm.judge import keyword_answers
        from tests.helpers import record
        o = small_offer()
        o["criteria"][1]["keywords"] = ["30 days", "thirty day"]
        self.assertEqual(keyword_answers(record(["Returns within THIRTY DAY window"]), o)["window"]["answer"], "yes")


if __name__ == "__main__":
    unittest.main()
