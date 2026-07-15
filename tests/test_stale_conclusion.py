import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import app as application


class StaleConclusionRegressionTest(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.original_db_path = application.DB_PATH
        self.original_legacy_db_path = application.LEGACY_DB_PATH
        application.DB_PATH = Path(self.temp_directory.name) / "temperature.db"
        application.LEGACY_DB_PATH = Path(self.temp_directory.name) / "missing-legacy.db"
        application.init_db()
        application.app.config.update(TESTING=True)
        self.client = application.app.test_client()
        os.environ["OPENROUTER_API_KEY"] = "test-key"
        os.environ["OPENROUTER_MODEL"] = "test-model"

    def tearDown(self):
        application.DB_PATH = self.original_db_path
        application.LEGACY_DB_PATH = self.original_legacy_db_path
        self.temp_directory.cleanup()

    @patch("app.request_temperature_assessment")
    def test_editing_existing_reading_forces_new_analysis(self, analyze):
        analyze.side_effect = [
            {"action": "Continue monitoring the daily average."},
            {"action": "Review the elevated reading promptly."},
        ]
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        today = date.today().isoformat()
        self.client.post(
            "/api/reading",
            json={"celsius": 38.0, "recorded_at": f"{yesterday}T10:00:00"},
        )
        self.client.post(
            "/api/reading",
            json={"celsius": 36.0, "recorded_at": f"{today}T10:00:00"},
        )

        first = self.client.post("/api/assessment").get_json()
        self.assertEqual("NORMAL_IMPROVED", first["trend"])

        with closing(sqlite3.connect(application.DB_PATH)) as connection, connection:
            connection.execute(
                "UPDATE readings SET celsius = 40.0 WHERE date(recorded_at) = ?",
                (today,),
            )

        refreshed_data = self.client.get("/api/data").get_json()
        self.assertEqual(40.0, refreshed_data["today_avg"])
        self.assertTrue(refreshed_data["assessment"]["outdated"])

        second = self.client.post("/api/assessment").get_json()
        self.assertEqual("WORSENING", second["trend"])
        self.assertEqual(2, analyze.call_count)


if __name__ == "__main__":
    unittest.main()
