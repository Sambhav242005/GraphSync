"""Exercise the SDK over an in-memory HTTP transport."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from importlib.metadata import PackageNotFoundError
from io import StringIO
import json
import os
from unittest import TestCase, skipIf
from unittest.mock import patch

from app.contracts.ports import ModelLimits
from app.integrations.__main__ import main
from app.integrations.gemini import GeminiAdapter, probe_gemini

try:
    from google import genai
    import httpx2
except ImportError:
    genai = None

MODEL = "gemini-test"
KEY = "fake-sdk-test-key"
CONFIG = {"GEMINI_API_KEY": KEY, "GRAPHSYNC_GEMINI_MODEL": MODEL}


class GeminiHealthTests(TestCase):
    @patch("app.integrations.gemini.version", side_effect=PackageNotFoundError)
    def test_missing_sdk_does_not_imply_provider_health(self, _version) -> None:
        self.assertEqual(probe_gemini().state, "unavailable")

    @patch.dict(os.environ, CONFIG, clear=True)
    @patch("app.integrations.gemini.version", return_value="3.6.1")
    @patch("app.integrations.__main__.GeminiAdapter.from_environment")
    @patch("sys.argv", ["integrations"])
    def test_cli_defaults_to_no_provider_calls(self, adapter, _version) -> None:
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(), 0)
        adapter.assert_not_called()
        report = json.loads(output.getvalue())
        self.assertNotIn("gemini_smoke", report)
        self.assertEqual(report["dependencies"][-1]["state"], "configured")
        self.assertNotIn(KEY, output.getvalue())

    @patch.dict(os.environ, {}, clear=True)
    @patch("app.integrations.gemini.version", return_value="3.6.1")
    @patch("sys.argv", ["integrations", "--live"])
    def test_live_cli_requires_configuration(self, _version) -> None:
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(), 1)
        self.assertEqual(json.loads(output.getvalue())["gemini_smoke"],
                         {"state": "unavailable", "requests_used": 0})


def adapter(*, max_requests: int = 2) -> GeminiAdapter:
    return GeminiAdapter(api_key=KEY, model=MODEL,
                         limits=ModelLimits(max_input_bytes=20, max_output_tokens=32, max_requests=max_requests))


@skipIf(genai is None, "Run with the optional Gemini SDK installed.")
class GeminiSdkTests(TestCase):
    def patch_transport(self, handler):
        """Replace the HTTP transport while keeping the real SDK behavior."""
        real_client = genai.Client
        transport = httpx2.MockTransport(handler)

        def make_client(**kwargs):
            options = kwargs["http_options"]
            options.httpx_client = httpx2.Client(transport=transport, **options.client_args)
            self.addCleanup(options.httpx_client.close)
            return real_client(**kwargs)

        self.enterContext(patch.object(genai, "Client", side_effect=make_client))

    @patch.dict(os.environ, CONFIG, clear=True)
    @patch("sys.argv", ["integrations", "--live"])
    def test_opted_in_smoke_uses_one_fixed_prompt(self) -> None:
        requests = []

        def handle(request):
            requests.append(request)
            return httpx2.Response(200, json={
                "candidates": [{"content": {"role": "model", "parts": [{"text": "ready"}]},
                                "finishReason": "STOP"}],
            })

        self.patch_transport(handle)
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(), 0)
        self.assertEqual(len(requests), 1)
        body = json.loads(requests[0].content)
        self.assertEqual(body["contents"][0]["parts"], [{"text": "Reply with the single word ready."}])
        self.assertEqual(body["generationConfig"]["maxOutputTokens"], 128)
        result = json.loads(output.getvalue())["gemini_smoke"]
        self.assertEqual(result["requests_used"], 1)
        self.assertEqual(result["usage"]["count_source"], "unknown")
        self.assertEqual(result["state"], "completed")
        self.assertNotIn(KEY, output.getvalue())

    def test_request_limits_and_usage_use_provider_fields(self) -> None:
        requests = []

        def handle(request):
            requests.append(request)
            return httpx2.Response(200, json={
                "candidates": [{"content": {"role": "model", "parts": [{"text": "ready"}]},
                                "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 2,
                                  "cachedContentTokenCount": 0, "thoughtsTokenCount": 3, "totalTokenCount": 12},
                "modelVersion": "gemini-test-v1",
            })

        self.patch_transport(handle)
        client = adapter(max_requests=1)
        self.assertEqual(client.generate("é" * 11, category="smoke").state, "invalid_input")
        self.assertEqual(client.requests_used, 0)
        result = client.generate("ready?", category="smoke")
        self.assertEqual(client.generate("again?", category="smoke").state, "budget_exhausted")
        self.assertEqual(client.requests_used, 1)
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].url.host, "generativelanguage.googleapis.com")
        self.assertEqual(requests[0].url.path, "/v1/models/gemini-test:generateContent")
        request_json = json.loads(requests[0].content)
        self.assertEqual(request_json["generationConfig"]["maxOutputTokens"], 32)
        self.assertEqual(request_json["generationConfig"]["candidateCount"], 1)
        self.assertNotIn("tools", request_json)
        self.assertEqual(result.state, "completed")
        self.assertEqual(result.text, "ready")
        self.assertEqual(result.usage.count_source, "provider")
        self.assertEqual((result.usage.input_tokens, result.usage.output_tokens, result.usage.cached_input_tokens),
                         (7, 2, 0))
        self.assertEqual((result.thought_tokens, result.total_tokens), (3, 12))
        self.assertEqual(result.model_version, "gemini-test-v1")

    def test_invalid_provider_counts_stay_unknown(self) -> None:
        self.patch_transport(lambda _request: httpx2.Response(200, json={
            "candidates": [{"content": {"role": "model", "parts": [{"text": "ready"}]},
                            "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 1, "cachedContentTokenCount": 3,
                              "candidatesTokenCount": -1, "thoughtsTokenCount": -1, "totalTokenCount": -1},
        }))
        result = adapter().generate("ready?", category="smoke")
        self.assertEqual(result.state, "completed")
        self.assertEqual(result.usage.input_tokens, 1)
        self.assertIsNone(result.usage.output_tokens)
        self.assertIsNone(result.usage.cached_input_tokens)
        self.assertIsNone(result.thought_tokens)
        self.assertIsNone(result.total_tokens)

    def test_quota_failure_consumes_one_attempt_and_closes_the_budget(self) -> None:
        requests = []

        def handle(request):
            requests.append(request)
            return httpx2.Response(429, json={"error": {
                "code": 429, "status": "RESOURCE_EXHAUSTED", "message": "sensitive provider message",
            }})

        self.patch_transport(handle)
        client = adapter()
        result = client.generate("ready?", category="smoke")
        self.assertEqual(result.state, "quota_exhausted")
        self.assertEqual(result.provider_status, 429)
        self.assertEqual(result.usage.count_source, "unknown")
        self.assertIsNone(result.usage.input_tokens)
        self.assertNotIn("sensitive provider message", repr(result))
        self.assertIsNone(client.generate("again?", category="smoke").usage)
        self.assertEqual(client.requests_used, 1)
        self.assertEqual(len(requests), 1)

    def test_continuation_response_and_redirect_send_no_follow_up(self) -> None:
        requests = []

        def handle(request):
            requests.append(request)
            if len(requests) == 1:
                return httpx2.Response(200, json={
                    "candidates": [{"content": {"role": "model", "parts": [{"text": "partial"}]},
                                    "finishReason": "CONTINUATION", "continuationToken": "next"}],
                })
            return httpx2.Response(307, headers={"Location": "https://example.invalid/"})

        self.patch_transport(handle)
        client = adapter()
        truncated = client.generate("ready?", category="smoke")
        self.assertEqual(truncated.state, "incomplete")
        self.assertEqual(truncated.finish_reason, "CONTINUATION")
        self.assertIsNone(truncated.text)
        self.assertEqual(len(requests), 1)
        redirected = client.generate("again?", category="smoke")
        self.assertEqual(redirected.state, "provider_error")
        self.assertEqual(len(requests), 2)

    def test_parallel_callers_share_the_single_request_budget(self) -> None:
        requests = []

        def handle(request):
            requests.append(request)
            return httpx2.Response(500, json={"error": {"code": 500, "status": "INTERNAL"}})

        self.patch_transport(handle)
        client = adapter(max_requests=1)
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(client.generate, "ready?", category="smoke") for _ in range(2)]
        self.assertCountEqual([future.result().state for future in futures], ["provider_error", "budget_exhausted"])
        self.assertEqual(len(requests), 1)
