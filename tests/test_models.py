from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import ssl
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from educator.models import ModelClient, ModelAPIError, ModelOutputError
from educator.model_settings import normalize_settings


class ModelTransportTests(unittest.TestCase):
    """Local HTTP fixtures exercise the API protocol, not model intelligence."""
    def setUp(self):
        test = self
        self.received = []
        self.status = 200
        self.heartbeat = False
        self.response = {"choices": [{"finish_reason": "stop", "message": {"content": '{"answerable":false,"claims":[],"follow_up":""}'}}], "usage": {"total_tokens": 12}}
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.received.append({"path": self.path, "payload": payload, "authorization": self.headers.get("Authorization")})
                self.send_response(test.status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                if test.heartbeat:
                    try:
                        for _ in range(30):
                            self.wfile.write(b' ')
                            self.wfile.flush()
                            time.sleep(.02)
                    except OSError:
                        pass
                    return
                self.wfile.write(json.dumps(test.response).encode("utf-8"))
            def log_message(self, format, *args):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.environment = patch.dict(os.environ, {
            "EDUCATOR_PROVIDER": "openai-compatible", "EDUCATOR_API_KEY": "local-test-key",
            "EDUCATOR_MODEL": "test-fixture", "EDUCATOR_JSON_MODE": "true",
            "EDUCATOR_BASE_URL": f"http://127.0.0.1:{self.server.server_port}/v1",
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_actual_http_round_trip_preserves_json_and_usage(self):
        reply = ModelClient().complete("Return JSON", {"question": "机会成本"})
        self.assertFalse(reply.data["answerable"])
        self.assertEqual(reply.usage["total_tokens"], 12)
        self.assertEqual(self.received[0]["path"], "/v1/chat/completions")
        self.assertEqual(self.received[0]["payload"]["response_format"], {"type": "json_object"})
        self.assertEqual(json.loads(self.received[0]["payload"]["messages"][1]["content"])["question"], "机会成本")

    def test_custom_local_connection_can_use_no_key_and_omit_json_mode(self):
        settings = normalize_settings({
            "service": "custom", "model": "qwen3:8b",
            "base_url": f"http://127.0.0.1:{self.server.server_port}/v1/chat/completions/",
            "json_mode": False,
        })
        reply = ModelClient(connection=settings).complete("Return JSON", {})
        request = self.received[0]
        self.assertEqual(reply.model, "qwen3:8b")
        self.assertEqual(request["path"], "/v1/chat/completions")
        self.assertIsNone(request["authorization"])
        self.assertNotIn("response_format", request["payload"])
        self.assertNotIn("thinking", request["payload"])

    def test_provider_http_error_does_not_echo_response_body(self):
        self.status, self.response = 401, {"message": "local-test-key"}
        with self.assertRaises(RuntimeError) as caught:
            ModelClient().complete("Return JSON", {})
        self.assertNotIn("local-test-key", str(caught.exception))
        self.assertIn("401", str(caught.exception))

    def test_truncated_response_is_rejected(self):
        self.response["choices"][0]["finish_reason"] = "length"
        with self.assertRaises(ModelOutputError) as caught:
            ModelClient().complete("Return JSON", {})
        self.assertEqual(caught.exception.code, "truncated_response")

    def test_blank_and_invalid_json_have_distinct_safe_errors(self):
        for content, code in [("   ", "empty_response"), ("local-test-key", "invalid_model_json")]:
            with self.subTest(code=code):
                self.response["choices"][0]["message"]["content"] = content
                with self.assertRaises(ModelOutputError) as caught:
                    ModelClient().complete("Return JSON", {})
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("local-test-key", str(caught.exception))

    def test_missing_configuration_does_not_send_request(self):
        with patch.dict(os.environ, {"EDUCATOR_API_KEY": ""}):
            with self.assertRaises(ValueError):
                ModelClient()
        self.assertEqual(self.received, [])

    def test_connection_setup_failure_retries_once_then_uses_real_http(self):
        real_open = urllib.request.OpenerDirector.open
        attempts = []
        def temporary_failure(opener, *args, **kwargs):
            attempts.append(1)
            if len(attempts) == 1:
                raise urllib.error.URLError(ssl.SSLError("fixture handshake failure"))
            return real_open(opener, *args, **kwargs)
        with patch("urllib.request.OpenerDirector.open", temporary_failure), patch("educator.models.time.sleep"):
            reply = ModelClient().complete("Return JSON", {})
        self.assertEqual(reply.transport_attempts, 2)
        self.assertEqual(len(self.received), 1)

    def test_repeated_connection_error_is_bounded_and_has_safe_code(self):
        with patch("urllib.request.OpenerDirector.open", side_effect=urllib.error.URLError(ssl.SSLError("local-test-key"))) as opener, patch("educator.models.time.sleep"):
            with self.assertRaises(ModelAPIError) as caught:
                ModelClient().complete("Return JSON", {})
        self.assertEqual(opener.call_count, 2)
        self.assertEqual(caught.exception.code, "tls_error")
        self.assertNotIn("local-test-key", str(caught.exception))

    def test_certificate_errors_and_timeouts_are_not_retried(self):
        for reason, code in [(ssl.SSLCertVerificationError("fixture"), "certificate_error"), (TimeoutError(), "timeout")]:
            with self.subTest(code=code), patch("urllib.request.OpenerDirector.open", side_effect=urllib.error.URLError(reason)) as opener:
                with self.assertRaises(ModelAPIError) as caught:
                    ModelClient().complete("Return JSON", {})
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(opener.call_count, 1)

    def test_heartbeat_does_not_extend_total_deadline(self):
        self.heartbeat = True
        client = ModelClient()
        # This fixture tests a streaming read deadline. Building Windows' TLS
        # context may itself exceed 120ms under load, before HTTP is sent;
        # prepare the opener first so that cannot become a false read failure.
        opener = urllib.request.build_opener()
        client.timeout = .25
        started = time.perf_counter()
        with patch('educator.models.urllib.request.build_opener', return_value=opener), \
                self.assertRaises(ModelAPIError) as caught:
            client.complete("Return JSON", {})
        self.assertEqual(caught.exception.code, "timeout")
        self.assertLess(time.perf_counter() - started, .8)
        self.assertEqual(len(self.received), 1)

    def test_explicit_thinking_setting_is_sent_and_default_is_omitted(self):
        with patch.dict(os.environ, {"EDUCATOR_THINKING": "disabled"}):
            ModelClient().complete("Return JSON", {})
        self.assertEqual(self.received[-1]["payload"]["thinking"], {"type": "disabled"})
        with patch.dict(os.environ, {"EDUCATOR_THINKING": "auto"}):
            ModelClient().complete("Return JSON", {})
        self.assertNotIn("thinking", self.received[-1]["payload"])


if __name__ == "__main__":
    unittest.main()
