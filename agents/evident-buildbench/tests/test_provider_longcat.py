import json
import pathlib
import tempfile
import unittest
from decimal import Decimal
from unittest.mock import patch

from src.budget import BudgetExceeded, Ledger
from src.provider import Provider, provider_from_environment


ENDPOINT = "https://api.longcat.chat/openai/v1/responses"


def completed(usage=None):
    result = {
        "status": "completed",
        "output": [{
            "type": "function_call",
            "call_id": "call-1",
            "name": "finish",
            "arguments": '{"summary":"ok"}',
        }],
    }
    if usage is not None:
        result["usage"] = usage
    return result


class Response:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.value).encode("utf-8")


class LongCatProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)

    def test_environment_selects_longcat_responses_without_fallback(self):
        env = {
            "EVIDENT_PROVIDER": "longcat",
            "LONGCAT_API_KEY": "test-key",
            "LONGCAT_MODEL": "LongCat-2.0",
            "LONGCAT_RESPONSES_URL": ENDPOINT,
            "LONGCAT_INPUT_CNY_PER_M": "2",
            "LONGCAT_CACHED_INPUT_CNY_PER_M": "0.04",
            "LONGCAT_OUTPUT_CNY_PER_M": "8",
        }
        p = provider_from_environment(Ledger(self.root / "ledger.json", 30), self.root / "trace", env)
        self.assertEqual(p.endpoint, ENDPOINT)
        self.assertEqual(p.model, "LongCat-2.0")
        self.assertEqual(p.input_cny_per_m, Decimal("2"))
        self.assertEqual(p.cached_input_cny_per_m, Decimal("0.04"))
        self.assertEqual(p.output_cny_per_m, Decimal("8"))
        with self.assertRaisesRegex(ValueError, "credential_unavailable"):
            provider_from_environment(Ledger(self.root / "ledger2.json", 30), self.root / "trace2", {
                **env, "LONGCAT_API_KEY": "", "DEEPSEEK_API_KEY": "must-not-fallback"
            })

    def test_real_http_uses_responses_endpoint_and_longcat_model(self):
        ledger = Ledger(self.root / "ledger.json", 30)
        provider = Provider(
            "test-key", ledger, self.root / "trace", endpoint=ENDPOINT,
            model="LongCat-2.0", input_cny_per_m=2,
            cached_input_cny_per_m="0.04", output_cny_per_m=8,
        )
        seen = {}

        def urlopen(request, timeout):
            seen["url"] = request.full_url
            seen["authorization"] = request.get_header("Authorization")
            seen["timeout"] = timeout
            seen["body"] = json.loads(request.data)
            return Response(completed({"input_tokens": 20, "output_tokens": 10}))

        with patch("urllib.request.urlopen", side_effect=urlopen):
            provider.request(
                [{"role": "user", "content": "synthetic smoke"}],
                [{"type": "function", "name": "finish", "parameters": {"type": "object"}}],
                "interface-smoke", force="finish",
            )
        self.assertEqual(seen["url"], ENDPOINT)
        self.assertEqual(seen["authorization"], "Bearer test-key")
        self.assertEqual(seen["body"]["model"], "LongCat-2.0")
        self.assertEqual(seen["body"]["input"][0]["content"], "synthetic smoke")
        self.assertEqual(seen["body"]["tool_choice"], {"type": "function", "name": "finish"})
        self.assertEqual(ledger.summary()["reserved_cny"], 0)

    def test_reservation_is_committed_before_http_and_usage_settles_at_longcat_rates(self):
        ledger = Ledger(self.root / "ledger.json", 30)
        observed = {}

        def transport(raw):
            observed["raw_length"] = len(raw)
            observed["during_http"] = ledger.summary()
            return completed({
                "input_tokens": 100,
                "input_tokens_details": {"cached_tokens": 40},
                "output_tokens": 20,
            })

        provider = Provider(
            "test-key", ledger, self.root / "trace", transport=transport, retries=0,
            endpoint=ENDPOINT, model="LongCat-2.0", input_cny_per_m=2,
            cached_input_cny_per_m="0.04", output_cny_per_m=8,
        )
        provider.request([{"role": "user", "content": "x"}], [], "pilot")
        expected_reservation = ((observed["raw_length"] + 8192) * 2 + 16000 * 8) / 1_000_000
        self.assertGreater(observed["during_http"]["reserved_cny"], 0)
        self.assertAlmostEqual(observed["during_http"]["reserved_cny"], expected_reservation)
        self.assertAlmostEqual(ledger.summary()["spent_cny"], 0.0002816)
        self.assertEqual(ledger.summary()["reserved_cny"], 0)

    def test_insufficient_budget_stops_before_any_http_request(self):
        ledger = Ledger(self.root / "ledger.json", 30)
        ledger.settle(ledger.reserve("29.9", "earlier"), "29.9", {})
        sent = []
        provider = Provider(
            "test-key", ledger, self.root / "trace", transport=lambda raw: sent.append(raw),
            retries=0, endpoint=ENDPOINT, model="LongCat-2.0",
        )
        with self.assertRaises(BudgetExceeded):
            provider.request([{"role": "user", "content": "x"}], [], "pilot")
        self.assertEqual(sent, [])
        self.assertEqual(ledger.summary()["http_calls"], 1)

    def test_missing_usage_retains_full_reservation(self):
        ledger = Ledger(self.root / "ledger.json", 30)
        provider = Provider(
            "test-key", ledger, self.root / "trace", transport=lambda raw: completed(),
            retries=0, endpoint=ENDPOINT, model="LongCat-2.0",
        )
        provider.request([{"role": "user", "content": "x"}], [], "pilot")
        self.assertGreater(ledger.summary()["reserved_cny"], 0)
        self.assertEqual(ledger.summary()["spent_cny"], 0)


if __name__ == "__main__":
    unittest.main()
