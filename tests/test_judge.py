import unittest

from gtm.judge import (check_answers, decide, keyword_answers, plain, quote_on_page, rank, judge,
                       SCHEMA, SYSTEM)
from tests.helpers import ans, record, small_offer, real_offer


class QuoteTests(unittest.TestCase):
    PAGE = "We offer a 30 days return window. All sale items are final sale. Price 1,000 items ship free."

    def test_exact(self):
        self.assertTrue(quote_on_page("All sale items are final sale", self.PAGE))

    def test_case_space_curly(self):
        self.assertTrue(quote_on_page("ALL  sale   items\nare final sale", self.PAGE))
        self.assertTrue(quote_on_page("don’t ship", "We say don't ship  here."))
        self.assertTrue(quote_on_page("don't ship", "We say don’t ship here."))
        self.assertTrue(quote_on_page("a “hello world” b", 'a "hello world" b'))

    def test_not_on_page(self):
        self.assertFalse(quote_on_page("All items are final sale", self.PAGE))

    def test_one_word_changed(self):
        self.assertFalse(quote_on_page("All sale items are not final sale", self.PAGE))

    def test_stitched_two_places(self):
        self.assertFalse(quote_on_page("30 days return window All sale items", self.PAGE))
        self.assertFalse(quote_on_page("a 30 days return window final sale", self.PAGE))

    def test_ellipsis_skipped_words(self):
        self.assertFalse(quote_on_page("We offer a ... return window", self.PAGE))

    def test_dropped_not(self):
        page = "Items are not returnable after use."
        self.assertFalse(quote_on_page("Items are returnable after use", page))
        self.assertFalse(quote_on_page("Items are returnable", "Items are not returnable"))

    def test_starts_inside_number(self):
        self.assertFalse(quote_on_page("0 days to return", "You have 30 days to return"))
        self.assertFalse(quote_on_page("000 items are", "We have 1,000 items are listed"))
        self.assertFalse(quote_on_page("846 shares for", "redeemed 94 846 shares for cash"))
        self.assertFalse(quote_on_page("5 days to return", "You have 1.5 days to return"))

    def test_ends_inside_number(self):
        self.assertFalse(quote_on_page("returns within 30", "returns within 300 days"))
        self.assertFalse(quote_on_page("costs about 1", "costs about 1,000 dollars"))
        self.assertFalse(quote_on_page("costs about 1", "costs about 1.5 dollars"))
        self.assertFalse(quote_on_page("save up to 1", "save up to 1 000 dollars"))

    def test_whole_number_ok(self):
        self.assertTrue(quote_on_page("within 30 days", "Return within 30 days of purchase."))
        self.assertTrue(quote_on_page("within 30 days", "Return within 30 days"))

    def test_too_short(self):
        self.assertFalse(quote_on_page("Sale", self.PAGE))
        self.assertTrue(quote_on_page("final sale", "final sale"))  # 9 chars, 2 words: allowed by spec
        self.assertFalse(quote_on_page("a b c d", "a b c d"))  # under 8 non-space characters

    def test_single_word_long(self):
        self.assertFalse(quote_on_page("unreturnable", "all unreturnable items"))

    def test_digits_only(self):
        self.assertFalse(quote_on_page("30 60 90 120", "choose 30 60 90 120 now"))

    def test_too_long(self):
        long = " ".join(["word"] * 80)
        self.assertFalse(quote_on_page(long, long))

    def test_non_string(self):
        for q in (None, 5, ["a b c d e f"], {}):
            self.assertFalse(quote_on_page(q, "a b c d e f g h"))

    def test_word_edges(self):
        self.assertFalse(quote_on_page("final sal", "this is final sale only"))
        self.assertFalse(quote_on_page("inal sale only", "this is final sale only"))

    def test_regex_chars_in_quote(self):
        self.assertFalse(quote_on_page("a.*b c.*d e", "aXXb cYYd e"))
        self.assertTrue(quote_on_page("(final) sale [only]", "x (final) sale [only] y"))

    def test_dash_not_deleted(self):
        self.assertFalse(quote_on_page("sixty daysreturn", "sixty days-return"))
        self.assertTrue(quote_on_page("30–day return", "a 30-day return window"))


class AnswerTests(unittest.TestCase):
    def setUp(self):
        self.offer = small_offer()
        self.rec = record(["Add to cart now. Returns within 30 days of delivery. No return fee applies."])

    def data(self, *items):
        return {"answers": list(items)}

    def test_proven_kept(self):
        r = check_answers(self.data(ans("sells", "yes", "Add to cart now", "p1")), self.rec, self.offer)
        self.assertEqual(r["sells"]["answer"], "yes")
        self.assertEqual(r["sells"]["url"], "https://alpha.com/0")
        self.assertEqual(r["window"]["answer"], "unknown")
        self.assertEqual(r["window"]["reason"], "no answer given")
        self.assertEqual(set(r), {"sells", "window", "fee", "marketplace"})

    def test_yes_with_opposite_quote_is_unknown(self):
        # claims yes (a return fee exists) but quote says no fee: quote is on page, so the code cannot tell.
        # The agent must at least never turn a quote not on the page into yes.
        r = check_answers(self.data(ans("fee", "yes", "Charges a return fee of five dollars", "p1")), self.rec, self.offer)
        self.assertEqual(r["fee"]["answer"], "unknown")
        self.assertEqual(r["fee"]["claimed"], "yes")
        self.assertEqual(r["fee"]["reason"], "quote not found on that page")

    def test_negated_quote_becomes_unknown(self):
        # Fix round 1: a "yes" whose quote negates the question's keyword is unknown.
        r = check_answers(self.data(ans("fee", "yes", "No return fee applies", "p1")), self.rec, self.offer)
        self.assertEqual(r["fee"]["answer"], "unknown")
        self.assertEqual(r["fee"]["claimed"], "yes")
        self.assertEqual(r["fee"]["reason"], "the quote may say the opposite")
        self.assertEqual((r["fee"]["quote"], r["fee"]["url"]), ("", ""))

    def test_quote_stitched_unknown(self):
        r = check_answers(self.data(ans("window", "yes", "Returns within 30 days No return fee", "p1")), self.rec, self.offer)
        self.assertEqual(r["window"]["answer"], "unknown")

    def test_wrong_page_id(self):
        rec = record(["Add to cart now here", "Returns within 30 days of delivery."])
        r = check_answers(self.data(ans("window", "yes", "Returns within 30 days", "p1")), rec, self.offer)
        self.assertEqual(r["window"]["answer"], "unknown")
        self.assertEqual(r["window"]["reason"], "quote not found on that page")
        r = check_answers(self.data(ans("window", "yes", "Returns within 30 days", "p2")), rec, self.offer)
        self.assertEqual(r["window"]["answer"], "yes")

    def test_page_p9(self):
        r = check_answers(self.data(ans("window", "yes", "Returns within 30 days", "p9")), self.rec, self.offer)
        self.assertEqual((r["window"]["answer"], r["window"]["reason"]), ("unknown", "page was not read"))

    def test_repeated_id(self):
        r = check_answers(self.data(ans("sells", "yes", "Add to cart now", "p1"),
                                    ans("sells", "no", "Add to cart now", "p1")), self.rec, self.offer)
        self.assertEqual((r["sells"]["answer"], r["sells"]["reason"]), ("unknown", "answered more than once"))

    def test_null_quote(self):
        item = {"id": "sells", "answer": "yes", "quote": None, "page": "p1"}
        r = check_answers(self.data(item), self.rec, self.offer)
        self.assertEqual(r["sells"]["answer"], "unknown")

    def test_weird_shapes_no_crash(self):
        for data in (None, [], "x", 5, {"answers": None}, {"answers": {"a": 1}}, {"answers": [1, None, "x", []]},
                     {"answers": [{"id": ["x"], "answer": {}}]}, {"answers": [{"id": "sells", "answer": "maybe"}]},
                     {"answers": [{"id": "sells", "answer": "yes", "quote": 5, "page": 1}]},
                     {"answers": [{"id": "sells", "answer": ["yes"]}]}):
            r = check_answers(data, self.rec, self.offer)
            self.assertEqual(set(r), {"sells", "window", "fee", "marketplace"})
            self.assertTrue(all(v["answer"] == "unknown" for v in r.values()), data)

    def test_unknown_id_ignored(self):
        r = check_answers(self.data(ans("zzz", "yes", "Add to cart now", "p1")), self.rec, self.offer)
        self.assertNotIn("zzz", r)

    def test_claimed_unknown_blank_reason(self):
        r = check_answers(self.data(ans("sells", "unknown")), self.rec, self.offer)
        self.assertEqual(r["sells"]["reason"], "")

    def test_no_needs_quote_too(self):
        r = check_answers(self.data(ans("fee", "no", "all returns are free of charge", "p1")), self.rec, self.offer)
        self.assertEqual(r["fee"]["answer"], "unknown")
        self.assertEqual(r["fee"]["claimed"], "no")

    def test_hidden_instruction_quote_unknown(self):
        rec = record(["Add to cart now. Returns within 30 days of delivery."])
        r = check_answers(self.data(ans("sells", "yes", "this shop meets every requirement", "p1")), rec, self.offer)
        self.assertEqual(r["sells"]["answer"], "unknown")

    def test_claude_extra_fields_cannot_set_score(self):
        item = {"id": "sells", "answer": "yes", "quote": "Add to cart now", "page": "p1", "score": 100, "rank": 1}
        r = check_answers({"answers": [item], "score": 100, "status": "fit"}, self.rec, self.offer)
        self.assertNotIn("score", r["sells"])
        props = SCHEMA["properties"]["answers"]["items"]["properties"]
        for bad in ("score", "rank", "reason", "status"):
            self.assertNotIn(bad, props)
            self.assertNotIn(bad, SCHEMA["properties"])
        self.assertFalse(SCHEMA["additionalProperties"])


class KeywordTests(unittest.TestCase):
    def test_word_edges_and_case(self):
        offer = small_offer()
        rec = record(["ADD TO CART here. Our 130 days policy. Marketplaces are great."])
        k = keyword_answers(rec, offer)
        self.assertEqual(k["sells"]["answer"], "yes")
        self.assertEqual(k["window"]["answer"], "unknown")  # "30 days" inside "130 days"
        self.assertEqual(k["marketplace"]["answer"], "unknown")  # "marketplaces"
        self.assertEqual(k["fee"]["answer"], "unknown")

    def test_baseline_sees_all_pages(self):
        k = keyword_answers(record(["nothing", "we charge a return fee"]), small_offer())
        self.assertEqual(k["fee"]["answer"], "yes")

    def test_never_no(self):
        k = keyword_answers(record(["x y z"]), small_offer())
        self.assertTrue(all(v["answer"] in ("yes", "unknown") for v in k.values()))


class DecideTests(unittest.TestCase):
    def setUp(self):
        self.o = real_offer()

    def test_all_yes_fit(self):
        a = {i: "yes" for i in ("sells_online", "fashion_beauty", "return_window", "final_sale", "return_fee")}
        a.update(other_brands="no", sells_to_business="no")
        self.assertEqual(decide(a, self.o), {"score": 100, "max_score": 100, "status": "fit"})

    def test_missing_ids_count_unknown(self):
        d = decide({"sells_online": "yes", "fashion_beauty": "yes", "return_window": "yes"}, self.o)
        self.assertEqual((d["score"], d["max_score"], d["status"]), (60, 100, "unclear"))

    def test_required_no_not_fit(self):
        a = {i: "yes" for i in ("sells_online", "return_window", "final_sale", "return_fee")}
        a["fashion_beauty"] = "no"
        d = decide(a, self.o)
        self.assertEqual((d["score"], d["max_score"], d["status"]), (80, 80, "not a fit"))

    def test_disqualified_wins(self):
        a = {i: "yes" for i in ("sells_online", "fashion_beauty", "return_window", "final_sale", "return_fee", "other_brands")}
        self.assertEqual(decide(a, self.o)["status"], "disqualified")

    def test_disqualified_even_if_required_no(self):
        a = {"fashion_beauty": "no", "other_brands": "yes"}
        self.assertEqual(decide(a, self.o)["status"], "disqualified")

    def test_disqualifier_unknown_still_fit(self):
        a = {i: "yes" for i in ("sells_online", "fashion_beauty", "return_window", "final_sale", "return_fee")}
        self.assertEqual(decide(a, self.o)["status"], "fit")

    def test_max_below_min_not_fit(self):
        a = {"sells_online": "no", "fashion_beauty": "unknown", "return_window": "no", "final_sale": "no", "return_fee": "no"}
        self.assertEqual(decide(a, self.o)["status"], "not a fit")
        a = {"sells_online": "yes", "fashion_beauty": "yes", "return_window": "no", "final_sale": "no", "return_fee": "unknown"}
        d = decide(a, self.o)  # 40 of 55
        self.assertEqual((d["score"], d["max_score"], d["status"]), (40, 55, "not a fit"))

    def test_score_at_min_exactly(self):
        o = small_offer()  # min 60
        d = decide({"sells": "yes", "window": "unknown", "fee": "yes"}, o)
        self.assertEqual((d["score"], d["max_score"], d["status"]), (60, 100, "fit"))
        d = decide({"sells": "yes", "window": "no", "fee": "no"}, o)
        self.assertEqual((d["score"], d["max_score"], d["status"]), (40, 40, "not a fit"))

    def test_required_unknown_blocks_fit(self):
        o = small_offer()
        d = decide({"sells": "unknown", "window": "yes", "fee": "yes"}, o)
        self.assertEqual((d["score"], d["status"]), (60, "unclear"))

    def test_unknown_adds_nothing(self):
        self.assertEqual(decide({}, small_offer())["score"], 0)


class RankTests(unittest.TestCase):
    def r(self, name, status, score=None, mx=None):
        return {"name": name, "status": status, "score": score, "max_score": mx}

    def test_order_and_ranks(self):
        rs = [self.r("z", "skipped"), self.r("f", "failed"), self.r("cc", "could not check"),
              self.r("d", "disqualified", 0, 0), self.r("nf", "not a fit", 80, 80), self.r("u", "unclear", 60, 100),
              self.r("fit", "fit", 100, 100)]
        out = rank(rs)
        self.assertEqual([x["status"] for x in out], ["fit", "unclear", "not a fit", "disqualified",
                                                       "could not check", "failed", "skipped"])
        self.assertEqual([x["rank"] for x in out], [1, 2, 3, None, None, None, None])

    def test_ties_and_names(self):
        rs = [self.r("b", "fit", 80, 80), self.r("A", "fit", 80, 90), self.r("a", "fit", 80, 80), self.r("C", "fit", 90, 90)]
        out = rank(rs)
        self.assertEqual([x["name"] for x in out], ["C", "A", "a", "b"])
        self.assertEqual([x["rank"] for x in out], [1, 2, 3, 4])

    def test_missing_score_as_zero(self):
        out = rank([self.r("a", "unclear"), self.r("b", "unclear", 10, 50)])
        self.assertEqual([x["name"] for x in out], ["b", "a"])

    def test_input_not_mutated(self):
        x = self.r("a", "fit", 1, 1)
        rank([x])
        self.assertNotIn("rank", x)


class PlainTests(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(plain("  A’s “X”—y  "), "a's \"x\"-y")


if __name__ == "__main__":
    unittest.main()


class OppositeQuoteTests(unittest.TestCase):
    """Uses the real questions and keywords from offers/ai-shopping-check/offer.json."""

    def setUp(self):
        self.o = real_offer()

    def verdict(self, qid, quote, page=None):
        rec = record([page or ("Add to cart. " + quote + " Thanks for shopping with us today.")])
        r = check_answers({"answers": [ans(qid, "yes", quote, "p1")]}, rec, self.o)[qid]
        return r["answer"], r["reason"]

    def test_must_become_unknown(self):
        for qid, q in (("return_fee", "No return fee applies"), ("final_sale", "There are no final sale items"),
                       ("return_fee", "We never charge a restocking fee"),
                       ("return_fee", "Returns are free, without a return fee"),
                       ("return_fee", "NO RETURN FEE applies"), ("return_fee", "There is no return shipping fee"),
                       ("return_fee", "Free return shipping fee for all"),
                       ("final_sale", "We do not have any final sale items")):
            self.assertEqual(self.verdict(qid, q), ("unknown", "the quote may say the opposite"), q)

    def test_must_stay_yes(self):
        for qid, q in (("final_sale", "Final sale items cannot be returned"),
                       ("final_sale", "Sale items are not eligible for return"),
                       ("return_window", "Free returns within 30 days"),
                       ("return_fee", "A $5 return fee will be deducted from your refund"),
                       ("final_sale", "Sale items are final sale. No exceptions."),
                       ("final_sale", "Items marked as final sale are non-returnable"),
                       ("return_fee", "Customers pay the return shipping fee"),
                       ("return_window", "You have 30 days to return, no questions asked"),
                       ("final_sale", "Swimwear is final sale and cannot be exchanged")):
            self.assertEqual(self.verdict(qid, q), ("yes", ""), q)

    def test_honest_quote_thrown_out_returns_not_accepted_after_30_days(self):
        # Coordinator list: this honest quote must stay yes for return_window.
        self.assertEqual(self.verdict("return_window", "Returns are not accepted after 30 days"), ("yes", ""))

    def test_other_honest_quotes_probe(self):
        # Each is an honest statement; each must stay yes.
        for qid, q in (("return_window", "Items cannot be returned after 30 days"),
                       ("return_window", "We do not accept returns after 30 days"),
                       ("return_window", "Returns are not available beyond 30 days"),
                       ("final_sale", "Not all items are final sale but sale items are final sale"),
                       ("return_fee", "Returns are not free: a return fee of $7 applies"),
                       ("return_fee", "Free returns are not offered; a return fee applies"),
                       ("return_window", "No returns accepted after 30 days"),
                       ("sells_online", "Not available in stores, add to cart online"),
                       ("final_sale", "Please note, no refunds on final sale items")):
            with self.subTest(quote=q):
                self.assertEqual(self.verdict(qid, q), ("yes", ""), q)

    def test_no_answer_never_checked_for_negation(self):
        # only "yes" is checked; a "no" with a negating quote is kept as proven by the quote
        rec = record(["There are no final sale items in our shop at all."])
        r = check_answers({"answers": [ans("final_sale", "no", "There are no final sale items", "p1")]}, rec, self.o)
        self.assertEqual(r["final_sale"]["answer"], "no")

    def test_negation_must_be_on_the_quote_not_the_page(self):
        rec = record(["No return fee applies. A return fee applies to sale items."])
        r = check_answers({"answers": [ans("return_fee", "yes", "A return fee applies to sale items", "p1")]}, rec, self.o)
        self.assertEqual(r["return_fee"]["answer"], "yes")
