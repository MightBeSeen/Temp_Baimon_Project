import gc
import os
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import app as application


class DeterministicAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.original_db_path = application.DB_PATH
        self.original_legacy_db_path = application.LEGACY_DB_PATH
        self.original_environment = {
            name: os.environ.get(name)
            for name in ("OPENROUTER_API_KEY", "OPENROUTER_MODEL")
        }
        application.DB_PATH = Path(self.temp_directory.name) / "temperature.db"
        application.LEGACY_DB_PATH = Path(self.temp_directory.name) / "missing-legacy.db"
        application.init_db()
        application.app.config.update(TESTING=True)
        self.client = application.app.test_client()
        os.environ["OPENROUTER_API_KEY"] = "test-key"
        os.environ["OPENROUTER_MODEL"] = "test-model"

    def tearDown(self):
        self.client = None
        application.DB_PATH = self.original_db_path
        application.LEGACY_DB_PATH = self.original_legacy_db_path
        for name, value in self.original_environment.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        gc.collect()
        self.temp_directory.cleanup()

    def _insert_daily_average(self, days_ago, celsius):
        recorded_date = date.today() - timedelta(days=days_ago)
        response = self.client.post(
            "/api/reading",
            json={
                "celsius": celsius,
                "recorded_at": f"{recorded_date.isoformat()}T10:00:00",
            },
        )
        self.assertEqual(201, response.status_code)

    def _mock_action(self, request_action, action="Continue monitoring consistently."):
        request_action.return_value = {"action": action}

    @patch("app.request_temperature_assessment")
    def test_in_range_daily_averages_are_always_normal(self, request_action):
        self._mock_action(request_action)
        self._insert_daily_average(1, 36.2)
        self._insert_daily_average(0, 36.9)

        response = self.client.post("/api/assessment")

        self.assertEqual(200, response.status_code)
        self.assertEqual("NORMAL", response.get_json()["trend"])
        self.assertEqual("NORMAL", request_action.call_args.args[1])

    @patch("app.request_temperature_assessment")
    def test_leaving_normal_range_is_worsening(self, request_action):
        self._mock_action(request_action)
        self._insert_daily_average(1, 36.0)
        self._insert_daily_average(0, 39.0)

        response = self.client.post("/api/assessment")

        self.assertEqual("WORSENING", response.get_json()["trend"])

    @patch("app.request_temperature_assessment")
    def test_returning_to_normal_range_is_normal_improved(self, request_action):
        self._mock_action(request_action)
        self._insert_daily_average(1, 39.0)
        self._insert_daily_average(0, 36.5)

        response = self.client.post("/api/assessment")

        self.assertEqual("NORMAL_IMPROVED", response.get_json()["trend"])

    @patch("app.request_temperature_assessment")
    def test_single_normal_day_is_normal(self, request_action):
        self._mock_action(request_action)
        self._insert_daily_average(0, 36.5)

        response = self.client.post("/api/assessment")

        self.assertEqual("NORMAL", response.get_json()["trend"])

    @patch("app.request_temperature_assessment")
    def test_single_outside_range_day_is_not_enough_data(self, request_action):
        self._insert_daily_average(0, 38.0)

        response = self.client.post("/api/assessment")

        self.assertEqual("NOT ENOUGH DATA", response.get_json()["trend"])
        request_action.assert_not_called()

    @patch("app.request_temperature_assessment")
    def test_no_reading_today_is_not_enough_data(self, request_action):
        self._insert_daily_average(1, 36.5)

        response = self.client.post("/api/assessment")

        self.assertEqual("NOT ENOUGH DATA", response.get_json()["trend"])
        request_action.assert_not_called()

    @patch("app.request_temperature_assessment")
    def test_getting_closer_above_range_is_improving_but_still_above(self, request_action):
        self._mock_action(request_action)
        self._insert_daily_average(1, 39.0)
        self._insert_daily_average(0, 38.0)

        response = self.client.post("/api/assessment")

        assessment = response.get_json()
        self.assertEqual("IMPROVING", assessment["trend"])
        self.assertEqual(
            "Today's 38.0 °C average remains above the prototype range.",
            assessment["current_state"],
        )

    @patch("app.request_temperature_assessment")
    def test_change_within_point_two_tolerance_is_stable(self, request_action):
        self._mock_action(request_action)
        self._insert_daily_average(1, 38.0)
        self._insert_daily_average(0, 38.1)

        response = self.client.post("/api/assessment")

        self.assertEqual("STABLE", response.get_json()["trend"])

    @patch("app.request_temperature_assessment")
    def test_normal_to_just_above_range_is_worsening(self, request_action):
        self._mock_action(request_action)
        self._insert_daily_average(1, 36.5)
        self._insert_daily_average(0, 37.1)

        response = self.client.post("/api/assessment")

        self.assertEqual("WORSENING", response.get_json()["trend"])

    @patch("app.request_temperature_assessment")
    def test_crossing_from_below_to_above_range_is_worsening(self, request_action):
        self._mock_action(request_action)
        self._insert_daily_average(1, 35.8)
        self._insert_daily_average(0, 37.2)

        response = self.client.post("/api/assessment")

        self.assertEqual("WORSENING", response.get_json()["trend"])

    @patch("app.request_temperature_assessment")
    def test_distance_increase_greater_than_tolerance_is_worsening(self, request_action):
        self._mock_action(request_action)
        self._insert_daily_average(1, 38.0)
        self._insert_daily_average(0, 39.0)

        response = self.client.post("/api/assessment")

        self.assertEqual("WORSENING", response.get_json()["trend"])

    @patch("app.request_temperature_assessment")
    def test_rounded_today_average_at_upper_boundary_is_normal(self, request_action):
        self._mock_action(request_action)
        today = date.today().isoformat()
        for hour, celsius in ((9, 36.9), (10, 37.1)):
            response = self.client.post(
                "/api/reading",
                json={
                    "celsius": celsius,
                    "recorded_at": f"{today}T{hour:02d}:00:00",
                },
            )
            self.assertEqual(201, response.status_code)

        response = self.client.post("/api/assessment")

        self.assertEqual(37.0, self.client.get("/api/data").get_json()["today_avg"])
        self.assertEqual("NORMAL", response.get_json()["trend"])

    @patch("app.request_temperature_assessment")
    def test_most_recent_available_day_is_used_across_calendar_gap(self, request_action):
        self._mock_action(request_action)
        self._insert_daily_average(3, 39.0)
        self._insert_daily_average(0, 38.0)

        response = self.client.post("/api/assessment")

        self.assertEqual("IMPROVING", response.get_json()["trend"])

    @patch("app.request_temperature_assessment")
    def test_contradictory_model_status_cannot_override_server_status(self, request_action):
        request_action.return_value = {
            "trend": "IMPROVING",
            "action": "Continue monitoring consistently.",
        }
        self._insert_daily_average(1, 36.5)
        self._insert_daily_average(0, 39.0)

        response = self.client.post("/api/assessment")

        self.assertEqual("WORSENING", response.get_json()["trend"])

    def test_previous_format_assessment_is_ignored(self):
        self._insert_daily_average(0, 36.5)
        with closing(application.get_db()) as connection, connection:
            connection.execute(
                """
                INSERT INTO ai_assessment (
                    singleton_id, status, why, action, created_at,
                    newest_reading_id, data_through, format_version, data_signature
                ) VALUES (1, 'IMPROVING', 'Old state.', 'Old action.',
                          '2026-07-15T10:00:00', 1, '2026-07-15T09:00:00', 2, 'old')
                """
            )
            connection.commit()

        response = self.client.get("/api/data")

        self.assertIsNone(response.get_json()["assessment"])


if __name__ == "__main__":
    unittest.main()
