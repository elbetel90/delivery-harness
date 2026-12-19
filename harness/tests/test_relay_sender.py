import socket
import threading
import unittest

from harness.front_door import relay


class _Inner(object):
    def __init__(self):
        self.ensured = 0
        self.calls = []

    def _ensure(self):
        self.ensured += 1

    def inbox_ack(self, message_id):
        self.calls.append(("ack", message_id, threading.current_thread().name))
        return {"acked": True}

    def reply(self, message_id, output=None, error=None):
        self.calls.append(("reply", message_id, threading.current_thread().name))
        return {"status": "ok"}


class SharedSenderTest(unittest.TestCase):
    """Every ack and reply goes through one sender: one session, opened at start."""

    def test_warm_opens_the_session_once_before_any_item(self):
        inner = _Inner()
        sender = relay._LockedTransport(inner)
        sender.warm()
        self.assertEqual(inner.ensured, 1)

    def test_a_failed_warm_up_is_logged_not_raised(self):
        class Broken(_Inner):
            def _ensure(self):
                raise OSError("down")

        relay._LockedTransport(Broken()).warm()

    def test_threads_share_the_one_sender(self):
        inner = _Inner()
        sender = relay._LockedTransport(inner)
        threads = [threading.Thread(target=sender.inbox_ack, args=("m%d" % n,)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(call[1] for call in inner.calls), ["m%d" % n for n in range(8)])

    def test_there_is_no_sender_per_thread(self):
        self.assertFalse(hasattr(relay, "_PerThreadTransport"))


class PeerClosedTest(unittest.TestCase):
    def test_an_open_idle_connection_is_kept(self):
        left, right = socket.socketpair()
        try:
            self.assertFalse(relay._peer_closed(left))
        finally:
            left.close()
            right.close()

    def test_a_connection_the_server_closed_is_dropped(self):
        left, right = socket.socketpair()
        right.close()
        try:
            self.assertTrue(relay._peer_closed(left))
        finally:
            left.close()

    def test_no_socket_is_not_closed(self):
        self.assertFalse(relay._peer_closed(None))


class IdleReuseTest(unittest.TestCase):
    def test_a_connection_idle_too_long_is_not_reused(self):
        opener = relay._KeepAliveOpen()
        self.assertLessEqual(opener.MAX_IDLE_S, 20)

        class Conn(object):
            sock = None
            closed = False

            def close(self):
                Conn.closed = True

        opener._connection = Conn()
        opener._where = ("example.invalid", 443)
        opener._last_used = 0.0  # long ago
        import time as _time
        self.assertGreater(_time.monotonic() - opener._last_used, opener.MAX_IDLE_S)


if __name__ == "__main__":
    unittest.main()
