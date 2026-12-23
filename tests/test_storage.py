import unittest

from storage import Store


class StoreTests(unittest.TestCase):
    def test_user_settings_and_position_lifecycle(self):
        store = Store(":memory:")
        user = store.upsert_user(123, 456, "dana")
        self.assertEqual(user["exchange"], "nobitex")
        self.assertEqual(store.first_user_id(), 123)
        store.update_user(123, exchange="wallex", capital="1000000", capital_currency="TMN")
        self.assertEqual(store.get_user(123)["exchange"], "wallex")
        position_id = store.create_position(
            user_id=123,
            chat_id=456,
            exchange="wallex",
            symbol="BTC",
            quote="TMN",
            entry="100",
            stop="90",
            target="120",
            quantity="1",
        )
        self.assertEqual(len(store.open_positions(123)), 1)
        self.assertTrue(store.set_position_status(position_id, 123, "target_hit"))
        self.assertEqual(store.open_positions(123), [])
        self.assertEqual(store.get_position(position_id, 123)["status"], "target_hit")

    def test_user_cannot_close_someone_elses_position(self):
        store = Store(":memory:")
        store.upsert_user(1, 101, "a")
        store.upsert_user(2, 202, "b")
        position_id = store.create_position(
            user_id=1,
            chat_id=101,
            exchange="nobitex",
            symbol="BTC",
            quote="RLS",
            entry="100",
            stop="90",
            target="120",
            quantity="1",
        )
        self.assertFalse(store.set_position_status(position_id, 2, "closed"))


if __name__ == "__main__":
    unittest.main()
