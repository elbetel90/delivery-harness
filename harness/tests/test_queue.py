import os
import tempfile
import threading
import time
import unittest

from harness.front_door.queue import enqueue
from harness.migrate import apply, connect
from harness.worker.run import run


class JobQueueTest(unittest.TestCase):
    def test_enqueue_returns_while_the_worker_is_stopped(self):
        connection, path = self._database()
        before = threading.active_count()
        try:
            started = time.time()
            job_id = enqueue(connection, "order-1", "discover")
            elapsed = time.time() - started
            self.assertLess(elapsed, 1)
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            self.assertEqual(row["order_id"], "order-1")
            self.assertEqual(row["job_type"], "discover")
            self.assertIsNone(row["locked_at"])
            self.assertIsNone(row["locked_by"])
            names = [info[1] for info in connection.execute("PRAGMA table_info(jobs)")]
            self.assertNotIn("factory_token", names)
            self.assertNotIn("app_token", names)
            self.assertEqual(threading.active_count(), before)
        finally:
            connection.close()
            os.unlink(path)

    def test_two_workers_and_one_job_has_one_claim(self):
        connection, path = self._database()
        connection.close()
        stop = threading.Event()
        first = []
        second = []
        workers = [
            threading.Thread(target=run, args=(path, "worker-a", stop, first)),
            threading.Thread(target=run, args=(path, "worker-b", stop, second)),
        ]
        for worker in workers:
            worker.start()
        try:
            owner = connect(path)
            try:
                enqueue(owner, "order-1", "build", available_at="2000-01-01T00:00:00.000000Z")
            finally:
                owner.close()
            deadline = time.time() + 2
            while time.time() < deadline and len(first) + len(second) == 0:
                time.sleep(0.01)
            self.assertEqual(len(first) + len(second), 1)
            claimed = (first or second)[0]
            self.assertEqual(claimed["order_id"], "order-1")
            self.assertEqual(claimed["job_type"], "build")
        finally:
            stop.set()
            for worker in workers:
                worker.join(timeout=2)
            os.unlink(path)

    def _database(self):
        handle = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        path = handle.name
        handle.close()
        connection = connect(path)
        apply(connection)
        return connection, path


if __name__ == "__main__":
    unittest.main()
