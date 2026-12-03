import sqlite3
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from conic.config import Settings, settings_for
from conic.mock import generate
from conic.storage import Store


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.test = Store(settings_for("test", self.root))
        self.production = Store(settings_for("production", self.root))
        self.test.initialize()
        self.production.initialize()
        self.items = list(generate(10, start=datetime(2026, 1, 1, tzinfo=timezone.utc)))

    def test_mock_is_isolated_and_deduplicated(self):
        self.assertEqual(self.test.insert_many(self.items), 10)
        self.assertEqual(self.test.insert_many(self.items), 0)
        self.assertEqual(self.test.summary()["sources"], {"mock": 10})
        self.assertEqual(self.production.summary()["measurements"], 0)

    def test_production_rejects_mock_and_accepts_sensor(self):
        with self.assertRaises(ValueError):
            self.production.insert_many(self.items)
        self.production.insert_many([replace(self.items[0], source="sensor")])
        self.assertEqual(self.production.summary()["sources"], {"sensor": 1})

    def test_database_also_rejects_mock(self):
        self.production.insert_many([replace(self.items[0], source="sensor")])
        with self.assertRaises(sqlite3.IntegrityError):
            with self.production.connection() as db:
                db.execute("UPDATE measurements SET source = 'mock'")

    def test_wrong_database_environment_is_rejected(self):
        wrong = Store(Settings("production", self.test.settings.database_path))
        with self.assertRaises(ValueError):
            wrong.initialize()

    def test_invalid_batch_does_not_partially_write(self):
        invalid = replace(self.items[1], temperature_c=float("nan"))
        with self.assertRaises(ValueError):
            self.test.insert_many([self.items[0], invalid])
        self.assertEqual(self.test.summary()["measurements"], 0)

    def test_mock_reproducibility(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(list(generate(10, seed=7, start=start)), list(generate(10, seed=7, start=start)))


if __name__ == "__main__":
    unittest.main()
