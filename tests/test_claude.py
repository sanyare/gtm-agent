import json
import subprocess
import unittest
from unittest import mock

from gtm import GTMError, StopRun
from gtm.claude import Budget, ask
from tests.helpers import Proc, claude_stdout, patch_claude

SCHEMA = {"type": "object"}


class AskTests(unittest.TestCase):
    def call(self, out, **kw):
        fake = patch_claude(self, lambda p, a: out)
        return fake, ask("PROMPT", "SYS", SCHEMA, kw.pop("model", "claude-haiku-5-5"), 0.5, **kw)

    def test_args_tools_off_schema_cap_model_stdin(self):
        fake, r = self.call({"x": 1}, model="claude-haiku-5-5")
        args = fake.args[0]
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertNotIn("--allowedTools", args)
        self.assertEqual(args[args.index("--model") + 1], "claude-haiku-5-5")
        self.assertEqual(json.loads(args[args.index("--json-schema") + 1]), SCHEMA)
        self.assertEqual(args[args.index("--max-budget-usd") + 1], "0.5")
        self.assertEqual(args[args.index("--system-prompt") + 1], "SYS")
        self.assertEqual(fake.prompts[0], "PROMPT")
        self.assertNotIn("PROMPT", args)
        self.assertNotIn("WebSearch", " ".join(args))
        self.assertEqual(r["data"], {"x": 1})
        self.assertEqual(r["cost_usd"], 0.1)

    def test_timeout_passed_and_cwd_temp(self):
        seen = {}

        def run(args, input=None, **kw):
            seen.update(kw)
            return Proc(claude_stdout({"x": 1}))
        with mock.patch("gtm.claude.subprocess.run", run), mock.patch("gtm.claude._find", lambda: "c"):
            ask("p", "s", SCHEMA, "m", 0.5, timeout=77)
        self.assertEqual(seen["timeout"], 77)
        self.assertIn("tmp", seen["cwd"].lower().replace("var", "tmp"))

    def test_timeout(self):
        def run(*a, **k):
            raise subprocess.TimeoutExpired("c", 5)
        with mock.patch("gtm.claude.subprocess.run", run), mock.patch("gtm.claude._find", lambda: "c"):
            with self.assertRaises(GTMError) as cm:
                ask("p", "s", SCHEMA, "m", 0.5, timeout=5)
        self.assertIn("longer than 5 seconds", str(cm.exception))
        self.assertIsNone(cm.exception.cost)
        self.assertNotIsInstance(cm.exception, StopRun)

    def test_not_installed(self):
        with mock.patch("gtm.claude.shutil.which", lambda x: None), mock.patch("gtm.claude.os.path.exists", lambda p: False):
            with self.assertRaises(StopRun):
                ask("p", "s", SCHEMA, "m", 0.5)

    def test_not_signed_in(self):
        for out in (claude_stdout(None, is_error=True, result="Not logged in - Please run /login"),
                    claude_stdout(None, api_error="no_credential", is_error=True)):
            patch_claude(self, lambda p, a, out=out: Proc(out, 1))
            with self.assertRaises(StopRun) as cm:
                ask("p", "s", SCHEMA, "m", 0.5)
            self.assertIn("/login", str(cm.exception))

    def test_budget_exceeded_cost_kept(self):
        patch_claude(self, lambda p, a: Proc(claude_stdout(None, subtype="error_max_budget_usd", is_error=True, total_cost_usd=0.4), 1))
        with self.assertRaises(GTMError) as cm:
            ask("p", "s", SCHEMA, "m", 0.5)
        self.assertEqual(cm.exception.cost, 0.4)

    def test_refusal_message(self):
        patch_claude(self, lambda p, a: Proc(claude_stdout(None, stop_reason="refusal", total_cost_usd=0.02)))
        with self.assertRaises(GTMError) as cm:
            ask("p", "s", SCHEMA, "m", 0.5)
        self.assertIn("this request", str(cm.exception))
        self.assertEqual(cm.exception.cost, 0.02)

    def test_garbage_and_shapes(self):
        for out in ("not json", "[]", "", claude_stdout("a string"), claude_stdout(None, result="no json here"),
                    claude_stdout(None, is_error=True, result="x"), claude_stdout({"a": 1}, subtype="error_during_execution")):
            patch_claude(self, lambda p, a, out=out: Proc(out, 0))
            with self.assertRaises(GTMError):
                ask("p", "s", SCHEMA, "m", 0.5)

    def test_cost_nonnumber_is_none(self):
        for c in ("0.5", True, None):
            patch_claude(self, lambda p, a, c=c: Proc(claude_stdout({"a": 1}, total_cost_usd=c)))
            self.assertIsNone(ask("p", "s", SCHEMA, "m", 0.5)["cost_usd"])

    def test_json_in_result_text(self):
        patch_claude(self, lambda p, a: Proc(claude_stdout(None, result='{"a": 2}')))
        self.assertEqual(ask("p", "s", SCHEMA, "m", 0.5)["data"], {"a": 2})

    def test_nonzero_return_code(self):
        patch_claude(self, lambda p, a: Proc(claude_stdout({"a": 1}), 2))
        with self.assertRaises(GTMError):
            ask("p", "s", SCHEMA, "m", 0.5)


class BudgetTests(unittest.TestCase):
    def test_accounting(self):
        patch_claude(self, lambda p, a: {"a": 1})
        b = Budget(1.0)
        b.ask("p", "s", SCHEMA, "m")
        b.ask("p", "s", SCHEMA, "m")
        self.assertAlmostEqual(b.spent, 0.2)
        self.assertEqual((b.calls, b.unknown_cost), (2, 0))

    def test_cap_is_min_of_call_and_remaining(self):
        fake = patch_claude(self, lambda p, a: {"a": 1})
        b = Budget(0.6)
        b.spent = 0.3
        b.ask("p", "s", SCHEMA, "m", max_usd=0.5)
        self.assertEqual(fake.args[0][fake.args[0].index("--max-budget-usd") + 1], str(0.6 - 0.3))

    def test_stop_below_two_cents_no_call(self):
        fake = patch_claude(self, lambda p, a: {"a": 1})
        b = Budget(1.0)
        b.spent = 0.985
        with self.assertRaises(StopRun) as cm:
            b.ask("p", "s", SCHEMA, "m")
        self.assertIn("$1.00", str(cm.exception))
        self.assertIn("--max-cost", str(cm.exception))
        self.assertEqual(fake.prompts, [])

    def test_unknown_cost_adds_cap(self):
        patch_claude(self, lambda p, a: Proc(claude_stdout({"a": 1}, total_cost_usd=None)))
        b = Budget(5)
        b.ask("p", "s", SCHEMA, "m", max_usd=0.4)
        self.assertEqual((b.spent, b.unknown_cost, b.calls), (0.4, 1, 1))

    def test_timeout_counts_cap(self):
        def run(*a, **k):
            raise subprocess.TimeoutExpired("c", 5)
        b = Budget(5)
        with mock.patch("gtm.claude.subprocess.run", run), mock.patch("gtm.claude._find", lambda: "c"):
            with self.assertRaises(GTMError):
                b.ask("p", "s", SCHEMA, "m", max_usd=0.5)
        self.assertEqual((b.spent, b.unknown_cost, b.calls), (0.5, 1, 1))

    def test_failure_with_known_cost(self):
        patch_claude(self, lambda p, a: Proc(claude_stdout(None, subtype="error_max_budget_usd", is_error=True, total_cost_usd=0.3), 1))
        b = Budget(5)
        with self.assertRaises(GTMError):
            b.ask("p", "s", SCHEMA, "m")
        self.assertEqual((b.spent, b.unknown_cost), (0.3, 0))

    def test_not_signed_in_adds_nothing(self):
        patch_claude(self, lambda p, a: Proc(claude_stdout(None, is_error=True, result="Not logged in"), 1))
        b = Budget(5)
        with self.assertRaises(StopRun):
            b.ask("p", "s", SCHEMA, "m")
        self.assertEqual((b.spent, b.calls, b.unknown_cost), (0.0, 0, 0))

    def test_total_never_exceeds_limit_by_more_than_cap(self):
        def respect_cap(p, a):  # a real Claude stops at the cap
            cap = float(a[a.index("--max-budget-usd") + 1])
            return Proc(claude_stdout({"a": 1}, total_cost_usd=min(0.1, cap)))
        patch_claude(self, respect_cap)
        b = Budget(0.35)
        n = 0
        try:
            while True:
                b.ask("p", "s", SCHEMA, "m")
                n += 1
                self.assertLess(n, 10)
        except StopRun:
            pass
        self.assertLessEqual(b.spent, 0.35 + 1e-9)


if __name__ == "__main__":
    unittest.main()
