import unittest

from harness.migrate import apply, connect
from harness.world.view import apply_view


class WrappedViewTest(unittest.TestCase):
    def test_the_real_worlds_wrapped_personas_are_read(self):
        connection = connect()
        apply(connection)
        connection.execute("INSERT INTO runs (run_id) VALUES ('r')")
        payload = {"ok": True, "error": None, "grade": None, "data": {
            "run": {"clock_origin": "2026-12-13T23:00:00Z"},
            "personas": [{"id": "rosa", "display_name": "Rosa"}, {"id": "sam", "display_name": "Sam"}],
        }}
        people = apply_view(connection, "r", payload)
        self.assertEqual([person["id"] for person in people], ["rosa", "sam"])

    def test_a_flat_people_list_still_works(self):
        connection = connect()
        apply(connection)
        connection.execute("INSERT INTO runs (run_id) VALUES ('r')")
        people = apply_view(connection, "r", {"people": [{"id": "ivy", "display_name": "Ivy"}]})
        self.assertEqual([person["id"] for person in people], ["ivy"])


if __name__ == "__main__":
    unittest.main()
