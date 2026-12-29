"""Offline provider contract tests. No key or actual network request."""
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import claude_api as ca


def fake_doc(results=None):
    result = ca.expected() if results is None else results
    cases = [dict(id=case, **fields) for case, fields in result.items()]
    return {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps({"cases": cases})}]}


class ClaudeTests(unittest.TestCase):
    @patch("claude_api.urlopen")
    def test_calls_only_synthetic_data(self, urlopen):
        urlopen.return_value = io.BytesIO(json.dumps(fake_doc()).encode())
        result = ca.run_audit("test-key", ca.MODEL)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.anthropic.com/v1/messages")
        body = json.loads(request.data)
        samples = json.loads(body["messages"][0]["content"])
        self.assertEqual(samples, [{"id": n, "example": t} for n,t,*_ in ca.CASES])
        self.assertNotIn("test-key", json.dumps(body))
        self.assertEqual(result["claude_missed"], [])
        self.assertEqual(result["local_missed"], [])

    @patch("claude_api.urlopen")
    def test_key_rejected_is_sanitized(self, urlopen):
        urlopen.side_effect = HTTPError("https://example.invalid/secret", 401, "secret", {}, io.BytesIO(b"secret"))
        with self.assertRaisesRegex(ca.ClaudeError, r"^HTTP 401 · Key rejected$"):
            ca.run_audit("test-key")

    @patch("claude_api.urlopen")
    def test_network_failure_sanitized(self, urlopen):
        urlopen.side_effect = URLError("secret")
        with self.assertRaisesRegex(ca.ClaudeError, "connection failed"):
            ca.run_audit("test-key")

    @patch("claude_api.urlopen")
    def test_key_missing_no_request(self, urlopen):
        with self.assertRaisesRegex(ca.ClaudeError, "not set"):
            ca.run_audit("")
        urlopen.assert_not_called()

    def test_rejects_missing_duplicate_and_wrong_type(self):
        expected = [dict(id=n, **f) for n, f in ca.expected().items()]
        for bad in [expected[:-1], expected+[expected[0]], [dict(expected[0], rooms=True), *expected[1:]]]:
            with self.assertRaises(ca.ClaudeError):
                ca.validate({"cases": bad})

    @patch("claude_api.urlopen")
    def test_truncated_response_safe_error(self, urlopen):
        urlopen.return_value = io.BytesIO(json.dumps({"stop_reason": "max_tokens", "content": []}).encode())
        with self.assertRaisesRegex(ca.ClaudeError, "did not complete"):
            ca.run_audit("test-key")

    @patch("claude_api.threading.Thread")
    def test_audit_single_background_job(self, thread):
        a = ca.ClaudeAudit(runner=lambda: {"state": "complete"})
        self.assertTrue(a.start())
        self.assertFalse(a.start())
        self.assertEqual(a.snapshot()["state"], "running")
        thread.return_value.start.assert_called_once()
        a._work()
        self.assertEqual(a.snapshot()["state"], "complete")
        self.assertFalse(a.start())


if __name__ == "__main__":
    unittest.main()
