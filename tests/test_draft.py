import unittest

from gtm import GTMError, StopRun
from gtm.claude import Budget
from gtm.draft import assemble, check_draft, write_draft
from tests.helpers import patch_claude, small_offer, real_offer

OFFER = real_offer()


def facts(*quotes):
    return [{"id": "f%d" % i, "question": "q", "quote": q, "url": "https://a.com/"} for i, q in enumerate(quotes)]


F30 = facts("Return within 30 days of delivery", "All sale items are final sale")


def check(subject, opening, name="Alpha", fs=F30, offer=OFFER):
    return check_draft(subject, opening, name, fs, offer)


class DraftCheckTests(unittest.TestCase):
    def test_honest_passes(self):
        self.assertEqual(check("Your return window", "Your pages say shoppers can return within 30 days of delivery."), [])
        self.assertEqual(check("Final sale items", "Your site states that all sale items are final sale."), [])
        self.assertEqual(check("Returns at Alpha", "Alpha lists a return period of 30 days of delivery."), [])

    def test_e24_numbers(self):
        self.assertEqual(check("Return window", "Your pages say return within 30 days of delivery."), [])
        self.assertEqual(check("Return window", "Your pages say thirty days to return."), [])
        for bad, tok in (("45 days", "45"), ("$30", "$30"), ("30%", "30%")):
            r = check("Return window", "Your pages say return within %s of delivery." % bad)
            self.assertIn("number not in the facts or the offer: " + tok, r, bad)

    def test_number_words_and_tokens(self):
        r = check("Return window", "Your pages give forty days and a dozen options.")
        self.assertIn("number not in the facts or the offer: forty", r)
        self.assertIn("number not in the facts or the offer: dozen", r)
        self.assertTrue(any("twice" in x for x in check("Return window", "You return twice within 30 days of delivery.")))
        # whole token: "3" is not in "30"
        self.assertIn("number not in the facts or the offer: 3", check("Return window", "Return within 3 days of delivery."))
        self.assertIn("number not in the facts or the offer: 30.5", check("Return window", "Return within 30.5 days of delivery."))
        self.assertIn("number not in the facts or the offer: 1,30", check("Return window", "Return within 1,30 days of delivery."))

    def test_numbers_in_subject_checked(self):
        self.assertTrue(any("99" in x for x in check("Save 99 days", "Your pages say return within 30 days of delivery.")))

    def test_number_in_company_name_allowed(self):
        self.assertEqual(check("Return window", "Alpha 47 lists return within 30 days of delivery.", name="Alpha 47"), [])

    def test_e25_names(self):
        r = check("Returns", "Like Nordstrom, your shop has final sale items.")
        self.assertIn("name not in the facts or the offer: Nordstrom", r)
        r = check("Returns", "Nordstrom shoppers can see final sale items.")
        self.assertIn("name not in the facts or the offer: Nordstrom", r)
        r = check("Nordstrom returns", "Your pages say final sale items exist.")
        self.assertIn("name not in the facts or the offer: Nordstrom", r)
        r = check("Returns", "Your pages say return within 30 days. Zalando does the same.")
        self.assertIn("name not in the facts or the offer: Zalando", r)

    def test_mid_sentence_capital_needs_source_capital(self):
        # "Final" at mid sentence: facts have "final" lower case only
        r = check("Returns", "Your pages call these Final sale items.")
        self.assertIn("name not in the facts or the offer: Final", r)

    def test_apostrophe_s_removed_and_curly(self):
        self.assertEqual(check("Returns", "Alpha’s pages say return within 30 days of delivery.", ), [])
        self.assertEqual(check("Returns", "Alpha's pages say return within 30 days of delivery."), [])

    def test_i_allowed(self):
        self.assertEqual(check("Returns", "I read that you accept return within 30 days of delivery."), [])

    def test_name_all_caps_in_middle(self):
        self.assertTrue(check("Returns", "Your pages say NIKE returns within 30 days of delivery."))

    def test_e26_claims(self):
        r = check("Returns", "We helped shops boost revenue.")
        self.assertTrue(any(x.startswith("claim not in the facts") for x in r))
        for text in ("We found errors in your pages.", "Your returns page is confusing.", "We tested your pages.",
                     "Our results are proven.", "We guarantee more sales.", "Customers are losing orders.",
                     "Your page is missing details.", "We improved conversion.", "Doubling sales is easy.",
                     "Your policy is broken and wrong.", "Our clients grew.", "A case study shows it.",
                     "Shoppers can save money.", "Assistants cannot read it.", "AI can't read it."):
            r = check("Returns", text)
            self.assertTrue(any(x.startswith("claim not in the facts") for x in r), text)

    def test_claim_allowed_if_in_fact_quote(self):
        fs = facts("Items found damaged can be returned within 30 days")
        self.assertEqual(check("Returns", "Your pages say items found damaged can be returned within 30 days.", fs=fs), [])

    def test_claim_only_exact_words(self):
        fs = facts("Items found damaged can be returned within 30 days")
        r = check("Returns", "Your pages say we checked items found damaged.", fs=fs)
        self.assertTrue(any("checked" in x for x in r))

    def test_flattery(self):
        for text in ("I love your brand.", "Your amazing site, great shoes.", "Congrats on the launch.",
                     "You are a big fan favorite, best in class.", "Excellent return window.", "Your perfect policy.",
                     "Your stunning pages are impressive.", "An exciting shop.", "Beautiful products.", "We admire this.",
                     "Very inspiring.", "an incredible policy", "leading brand"):
            r = check("Returns", text)
            self.assertTrue(any(x.startswith("flattery") for x in r), text)

    def test_e26_company_name_best(self):
        self.assertEqual(check("Returns", "Best Boots lists return within 30 days of delivery.", name="Best Boots"), [])
        r = check("Returns", "Best Boots lists the best return within 30 days.", name="Best Boots")
        self.assertTrue(any("flattery: best" in x for x in r))

    def test_e28_forbidden_chars(self):
        base = "Your pages say return within 30 days of delivery"
        for text in (base + " see http://a.com", base + " www.a.com", base + " at a@b.com", base + " [Name]",
                     base + "\nsecond line", base + " `x`", base + " {x}", base + " <b>", base + " HTTPS://x", base + "\r"):
            self.assertTrue(check("Returns", text), repr(text))
        self.assertTrue(check("Returns\nnow", base))
        self.assertTrue(check("See www.x.com", base))

    def test_lengths(self):
        self.assertTrue(any("subject" in x for x in check("a b c d e f g h i", "Your pages say return within 30 days of delivery.")))
        self.assertFalse(any("subject" in x for x in check("Your return window is here today ok", "Your pages say return within 30 days of delivery.")))
        long = "Your pages say return within 30 days of delivery " + " ".join(["your"] * 30)
        self.assertTrue(any("opening is longer" in x for x in check("Returns", long)))

    def test_body_120_words(self):
        o = small_offer()
        o["pitch"] = " ".join(["word"] * 80)
        o["ask"] = " ".join(["word"] * 30)
        o["sender"] = "Sanya"
        o["opt_out"] = "Reply to opt out."
        r = check_draft("Returns", "Your pages say return within thirty days of delivery now.", "Alpha", facts("return within 30 days"), o)
        self.assertTrue(any("120 words" in x for x in r), r)

    def test_empty_and_nontext(self):
        for s, o in (("", "x"), ("x", ""), (None, "x"), ("x", None), (5, "y"), ("x", ["a"]), ("  ", "  ")):
            self.assertTrue(check(s, o))

    def test_reasons_deduped(self):
        r = check("Returns", "45 days 45 days 45 days")
        self.assertEqual(len(r), len(set(r)))

    def test_assemble_shape(self):
        b = assemble("Alpha", "Opening line.", OFFER)
        self.assertTrue(b.startswith("Hi Alpha team,\n\nOpening line.\n\n"))
        self.assertTrue(b.endswith(OFFER["sender"] + "\n" + OFFER["opt_out"]))
        self.assertIn(OFFER["pitch"], b)
        self.assertLess(len(b.split()), 120)

    def test_real_offer_text_in_source(self):
        # words from the offer pitch/ask are allowed (title/pitch/ask/sender are SOURCE)
        self.assertEqual(check("AI shopping check", "Your pages say return within 30 days of delivery."), [])


class WriteDraftTests(unittest.TestCase):
    GOOD = {"subject": "Your return window", "opening": "Your pages say shoppers can return within 30 days of delivery."}
    BAD = {"subject": "Great returns", "opening": "Your pages say 45 days and Nordstrom is amazing."}

    def run_with(self, replies):
        it = iter(replies)
        fake = patch_claude(self, lambda p, a: next(it))
        out = write_draft("Alpha", F30, OFFER, "m", Budget(5))
        return out, fake

    def test_first_good(self):
        out, fake = self.run_with([self.GOOD])
        self.assertEqual(len(fake.prompts), 1)
        self.assertEqual(out["note"], "")
        self.assertTrue(out["body"].endswith(OFFER["opt_out"]))
        self.assertIn("Hi Alpha team", out["body"])

    def test_e27_rewrite_with_reasons(self):
        out, fake = self.run_with([self.BAD, self.GOOD])
        self.assertEqual(len(fake.prompts), 2)
        self.assertIn("number not in the facts or the offer: 45", fake.prompts[1])
        self.assertIn("name not in the facts or the offer: Nordstrom", fake.prompts[1])
        self.assertIn("flattery", fake.prompts[1])
        self.assertEqual(out["note"], "")
        self.assertEqual(out["subject"], self.GOOD["subject"])

    def test_both_rejected(self):
        out, fake = self.run_with([self.BAD, self.BAD])
        self.assertEqual(len(fake.prompts), 2)
        self.assertIsNone(out["subject"])
        self.assertIsNone(out["body"])
        self.assertTrue(out["note"].startswith("No draft passed the checks: "))

    def test_prompt_has_only_quotes_as_facts(self):
        _, fake = self.run_with([self.GOOD])
        self.assertIn("Return within 30 days of delivery", fake.prompts[0])

    def test_non_dict_values_from_claude(self):
        out, _ = self.run_with([{"subject": None, "opening": 5}, {"subject": ["a"], "opening": "x"}])
        self.assertIsNone(out["body"])

    def test_error_propagates(self):
        def boom(p, a):
            raise GTMError("nope")
        patch_claude(self, boom)
        with self.assertRaises(GTMError):
            write_draft("Alpha", F30, OFFER, "m", Budget(5))


if __name__ == "__main__":
    unittest.main()
