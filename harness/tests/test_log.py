import json
import logging
import unittest

import io

from harness.log import configure_logging, emit, latency_ms, redact


class LogShapeTest(unittest.TestCase):
    def test_request_id_is_a_top_level_field(self):
        with self.assertLogs("harness.event", level=logging.INFO) as captured:
            line = emit(
                "info",
                event="deliver",
                request_id="req-1",
                run_id="run-1",
                order_id="order-1",
                product_id="product-1",
                version="v1",
            )
        parsed = json.loads(line)
        self.assertEqual(parsed["request_id"], "req-1")
        self.assertEqual(parsed["run_id"], "run-1")
        self.assertEqual(parsed["order_id"], "order-1")
        self.assertEqual(parsed["product_id"], "product-1")
        self.assertEqual(parsed["version"], "v1")
        self.assertEqual(parsed["event"], "deliver")
        self.assertEqual(json.loads(captured.output[0].split(":", 2)[-1].strip())["request_id"], "req-1")

    def test_customer_message_is_replaced_with_a_length(self):
        message = "refund 400 now"
        line = emit("info", event="deliver", request_id="req-1", message=message)
        parsed = json.loads(line)
        self.assertEqual(parsed["message"], redact(message))
        self.assertEqual(parsed["message"]["length"], len(message))
        self.assertNotIn(message, line)
        self.assertEqual(parsed["request_id"], "req-1")

    def test_token_value_is_replaced_with_a_length(self):
        token = "factory-token-value"
        line = emit("info", event="startup", factory_token=token)
        parsed = json.loads(line)
        self.assertEqual(parsed["factory_token"], {"length": len(token)})
        self.assertNotIn(token, line)

    def test_latency_is_milliseconds(self):
        self.assertEqual(latency_ms(1.0, 1.25), 250)

    def test_configured_logging_writes_info_lines_without_tokens(self):
        root = logging.getLogger()
        saved_handlers, saved_level = root.handlers[:], root.level
        root.handlers = []
        stream = io.StringIO()
        try:
            configure_logging(stream)
            emit("info", event="job", order_id="o-1", factory_token="secret-token-value")
        finally:
            root.handlers, root.level = saved_handlers, saved_level
        written = stream.getvalue()
        self.assertIn('"order_id":"o-1"', written)
        self.assertNotIn("secret-token-value", written)


if __name__ == "__main__":
    unittest.main()
