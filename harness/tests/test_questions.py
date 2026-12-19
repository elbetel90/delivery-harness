import logging
import os
import tempfile
import unittest

from harness.migrate import apply, connect
from harness.questions import count, list_questions, record


class QuestionLogTest(unittest.TestCase):
    def test_three_questions_stay_in_order_and_count_three(self):
        connection, path = self._database()
        try:
            record("order-1", "rosa", "What is success?", "Most tickets close alone.", connection, "2026-01-01T00:00:01Z")
            record("order-2", "sam", "Which systems?", "Help desk and payments.", connection, "2026-01-01T00:00:02Z")
            record("order-1", "ivy", "How should a reply sound?", "Plain and short.", connection, "2026-01-01T00:00:03Z")
            record("order-1", "tomas", "Where does a refund go?", "The original payment.", connection, "2026-01-01T00:00:04Z")
            listed = list_questions("order-1", connection)
            self.assertEqual(count("order-1", connection), 3)
            self.assertEqual(len(listed), 3)
            self.assertEqual(
                [item["question"] for item in listed],
                [
                    "What is success?",
                    "How should a reply sound?",
                    "Where does a refund go?",
                ],
            )
            self.assertEqual([item["sequence"] for item in listed], [1, 2, 3])
            self.assertEqual([item["persona_id"] for item in listed], ["rosa", "ivy", "tomas"])
            self.assertEqual(
                [item["asked_at"] for item in listed],
                ["2026-01-01T00:00:01Z", "2026-01-01T00:00:03Z", "2026-01-01T00:00:04Z"],
            )
            for item in listed:
                self.assertEqual(item["order_id"], "order-1")
            self.assertEqual(count("order-2", connection), 1)
        finally:
            connection.close()
            os.unlink(path)

    def test_question_text_is_not_logged_with_a_factory_token(self):
        connection, path = self._database()
        connection.execute(
            "INSERT INTO runs (run_id, factory_token) VALUES ('run-1', 'factory-token-value')"
        )
        messages = []
        handler = logging.Handler()
        handler.emit = lambda entry: messages.append(entry.getMessage())
        logger = logging.getLogger("harness")
        logger.addHandler(handler)
        try:
            record(
                "order-1",
                "rosa",
                "What is success?",
                "factory-token-value must stay in the answer store",
                connection,
            )
        finally:
            logger.removeHandler(handler)
            connection.close()
            os.unlink(path)
        logged = "\n".join(messages)
        self.assertNotIn("factory-token-value", logged)
        self.assertNotIn("What is success?", logged)

    def _database(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        path = handle.name
        handle.close()
        connection = connect(path)
        apply(connection)
        return connection, path


if __name__ == "__main__":
    unittest.main()
