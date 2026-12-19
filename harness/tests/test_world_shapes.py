"""Result shapes the real world printed in the Halden run of 16 Dec."""

import unittest

from harness.world.ask import _answer
from harness.world.mcp import WorldToolError, tool_result, unwrap


def _text(value):
    import json

    return {"content": [{"type": "text", "text": json.dumps(value)}], "isError": False}


class EnvelopeTest(unittest.TestCase):
    def test_a_factory_envelope_gives_its_data(self):
        value = tool_result(_text({"ok": True, "data": {"personas": []}, "error": None, "grade": None}))
        self.assertEqual(value, {"personas": []})

    def test_a_failed_envelope_raises_its_code(self):
        with self.assertRaises(WorldToolError) as caught:
            unwrap({"ok": False, "data": None, "error": {"code": "question_cap_reached"}, "grade": None})
        self.assertEqual(caught.exception.code, "question_cap_reached")

    def test_an_error_body_is_a_refusal(self):
        with self.assertRaises(WorldToolError) as caught:
            tool_result(_text({"error": "service_unavailable", "status": 503}))
        self.assertEqual(caught.exception.code, "service_unavailable")

    def test_a_service_reply_passes_through(self):
        self.assertEqual(tool_result(_text({"ok": True, "reply_no": 1})), {"ok": True, "reply_no": 1})


class AnswerTest(unittest.TestCase):
    def test_an_answer_is_read_from_common_keys(self):
        self.assertEqual(_answer({"answer": "Up to $250."}), "Up to $250.")
        self.assertEqual(_answer({"reply": "Thirty days."}), "Thirty days.")
        self.assertEqual(_answer({"message": {"text": "From delivery."}}), "From delivery.")

    def test_an_answer_inside_the_worlds_envelope_is_the_text(self):
        wrapped = {"ok": True, "error": None, "grade": None,
                   "data": {"answer": "R2: $15 per late day.", "persona_id": "otto", "question": "Fees?"}}
        self.assertEqual(_answer(wrapped), "R2: $15 per late day.")

    def test_an_unknown_answer_is_kept_not_lost(self):
        self.assertIn("days", _answer({"turn": {"days": 30}}))



class ReleaseRetryTest(unittest.TestCase):
    def _client(self, failures):
        calls = []

        class Client:
            def call(self, tool, payload, token):
                calls.append(tool)
                if failures:
                    raise failures.pop(0)
                return {"ok": True}

        return Client(), calls

    def test_a_lost_release_call_is_sent_again(self):
        import socket

        from harness.world.mcp import WorldToolError
        from harness.world.release import _send

        client, calls = self._client([socket.timeout("The read operation timed out"),
                                      WorldToolError("unreachable"), WorldToolError("http_503", 503)])
        waited = []
        self.assertEqual(_send(client, "mark_build_complete", {}, sleep=waited.append), {"ok": True})
        self.assertEqual(len(calls), 4)
        self.assertEqual(waited, [5, 10, 20])

    def test_a_refusal_is_not_retried_and_retries_end(self):
        import socket

        from harness.world.mcp import WorldToolError
        from harness.world.release import _send

        client, calls = self._client([WorldToolError("http_400", 400)])
        with self.assertRaises(WorldToolError):
            _send(client, "report_change_live", {}, sleep=lambda _s: None)
        self.assertEqual(len(calls), 1)
        client, calls = self._client([socket.timeout()] * 10)
        with self.assertRaises(OSError):
            _send(client, "report_change_live", {}, waits=(1, 1), sleep=lambda _s: None)
        self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
