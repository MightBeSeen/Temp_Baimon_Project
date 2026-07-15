import gc
import os
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import app as app_module


VALID_RESULT = {
    "status": "NO UNUSUAL TEMPERATURE PATTERN DETECTED",
    "why": "Today's average is within the prototype range.",
    "action": "Continue collecting consistent measurements.",
}


class AppAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = app_module.DB_PATH
        self.original_legacy_db_path = app_module.LEGACY_DB_PATH
        self.original_testing = app_module.app.config["TESTING"]
        self.original_environment = {
            name: os.environ.get(name)
            for name in ("OPENROUTER_API_KEY", "OPENROUTER_MODEL")
        }
        self.client = None
        self._state_restored = False
        self.addCleanup(self._restore_state)
        app_module.DB_PATH = Path(self.temp_dir.name) / "body_temperature.db"
        app_module.LEGACY_DB_PATH = Path(self.temp_dir.name) / "missing-heartbeat.db"
        app_module.app.config["TESTING"] = True
        os.environ["OPENROUTER_API_KEY"] = "test-secret"
        os.environ["OPENROUTER_MODEL"] = "test/model"
        app_module.init_db()
        self.client = app_module.app.test_client()

    def tearDown(self):
        self._restore_state()

    def _restore_state(self):
        if self._state_restored:
            return
        self.client = None
        app_module.DB_PATH = self.original_db_path
        app_module.LEGACY_DB_PATH = self.original_legacy_db_path
        app_module.app.config["TESTING"] = self.original_testing
        for name, value in self.original_environment.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        gc.collect()
        self.temp_dir.cleanup()
        self._state_restored = True

    def _insert(self, celsius, recorded_at):
        conn = app_module.get_db()
        try:
            cursor = conn.execute(
                "INSERT INTO readings (celsius, recorded_at) VALUES (?, ?)",
                (celsius, recorded_at),
            )
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()

    def _reading_rows(self):
        conn = app_module.get_db()
        try:
            return [
                tuple(row)
                for row in conn.execute(
                    "SELECT id, celsius, recorded_at FROM readings ORDER BY id"
                )
            ]
        finally:
            conn.close()

    def test_init_db_creates_singleton_assessment_table(self):
        conn = app_module.get_db()
        try:
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(ai_assessment)")
            }
        finally:
            conn.close()

        self.assertEqual(
            {
                "singleton_id",
                "status",
                "why",
                "action",
                "created_at",
                "newest_reading_id",
                "data_through",
            },
            columns,
        )

    def test_summary_uses_ordered_available_database_daily_averages(self):
        today = date(2026, 7, 15)
        self._insert(36.2, "2026-07-09T08:00:00")
        self._insert(36.4, "2026-07-10T08:00:00")
        self._insert(36.8, "2026-07-13T08:00:00")
        self._insert(37.0, "2026-07-13T18:00:00")
        self._insert(36.7, "2026-07-15T08:00:00")
        self._insert(36.8, "2026-07-15T18:00:00")

        self.assertTrue(hasattr(app_module, "build_assessment_summary"))
        conn = app_module.get_db()
        try:
            summary = app_module.build_assessment_summary(conn, today)
        finally:
            conn.close()

        self.assertEqual(36.8, summary["today_avg"])
        self.assertEqual(
            [
                {"date": "2026-07-09", "day": "Thursday", "celsius": 36.2},
                {"date": "2026-07-10", "day": "Friday", "celsius": 36.4},
                {"date": "2026-07-13", "day": "Monday", "celsius": 36.9},
                {"date": "2026-07-15", "day": "Today", "celsius": 36.8},
            ],
            summary["daily_averages"],
        )

    def test_summary_is_none_when_today_has_no_reading(self):
        today = date(2026, 7, 15)
        self._insert(36.8, (today - timedelta(days=1)).isoformat() + "T08:00:00")

        self.assertTrue(hasattr(app_module, "build_assessment_summary"))
        conn = app_module.get_db()
        try:
            summary = app_module.build_assessment_summary(conn, today)
        finally:
            conn.close()

        self.assertIsNone(summary)

    def test_no_reading_today_returns_insufficient_without_ai_call(self):
        self._insert(
            36.8,
            (date.today() - timedelta(days=1)).isoformat() + "T08:00:00",
        )
        readings_before = self._reading_rows()

        with patch.object(
            app_module, "request_temperature_assessment", create=True
        ) as request_ai:
            response = self.client.post("/api/assessment", json={"celsius": 99})

        self.assertEqual(200, response.status_code)
        self.assertEqual(
            {
                "status": "INSUFFICIENT DATA",
                "why": "No body temperature readings are available for today.",
                "action": "Collect a reading before requesting an AI assessment.",
            },
            response.get_json(),
        )
        request_ai.assert_not_called()
        self.assertEqual(readings_before, self._reading_rows())

    def test_success_uses_database_not_body_and_returns_persisted_metadata(self):
        recorded_at = datetime.now().isoformat(timespec="seconds")
        self._insert(36.7, recorded_at)
        self._insert(36.9, recorded_at)
        readings_before = self._reading_rows()

        with patch.object(
            app_module,
            "request_temperature_assessment",
            return_value=VALID_RESULT,
        ) as request_ai:
            response = self.client.post(
                "/api/assessment",
                json={
                    "today_avg": 99,
                    "daily_averages": [{"celsius": 99}],
                    "status": "CLIENT VALUE",
                },
            )

        self.assertEqual(200, response.status_code)
        summary, api_key, model = request_ai.call_args.args
        self.assertEqual(
            {
                "today_avg": 36.8,
                "daily_averages": [
                    {
                        "date": date.today().isoformat(),
                        "day": "Today",
                        "celsius": 36.8,
                    }
                ],
            },
            summary,
        )
        self.assertEqual("test-secret", api_key)
        self.assertEqual("test/model", model)
        result = response.get_json()
        self.assertEqual(VALID_RESULT["status"], result["status"])
        self.assertEqual(VALID_RESULT["why"], result["why"])
        self.assertEqual(VALID_RESULT["action"], result["action"])
        self.assertEqual(recorded_at, result["data_through"])
        self.assertFalse(result["outdated"])
        datetime.fromisoformat(result["created_at"])
        self.assertEqual(readings_before, self._reading_rows())

    def test_saved_assessment_persists_across_fresh_clients_and_is_singleton(self):
        recorded_at = datetime.now().isoformat(timespec="seconds")
        self._insert(36.8, recorded_at)
        with patch.object(
            app_module,
            "request_temperature_assessment",
            return_value=VALID_RESULT,
        ):
            first = self.client.post("/api/assessment")
            second = self.client.post("/api/assessment")
        self.assertEqual(200, first.status_code)
        self.assertEqual(200, second.status_code)

        fresh_client = app_module.app.test_client()
        response = fresh_client.get("/api/data")

        self.assertEqual(200, response.status_code)
        self.assertEqual(VALID_RESULT["status"], response.json["assessment"]["status"])
        self.assertFalse(response.json["assessment"]["outdated"])
        conn = app_module.get_db()
        try:
            saved_count = conn.execute("SELECT COUNT(*) FROM ai_assessment").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(1, saved_count)

    def test_saved_assessment_becomes_outdated_after_newer_reading(self):
        recorded_at = datetime.now().isoformat(timespec="seconds")
        self._insert(36.8, recorded_at)
        with patch.object(
            app_module,
            "request_temperature_assessment",
            return_value=VALID_RESULT,
        ) as request_ai:
            created = self.client.post("/api/assessment")
        self.assertEqual(200, created.status_code)
        self._insert(36.9, datetime.now().isoformat(timespec="seconds"))

        response = self.client.get("/api/data")

        self.assertTrue(response.json["assessment"]["outdated"])
        request_ai.assert_called_once()

    def test_older_assessment_cannot_overwrite_newer_saved_assessment(self):
        older_id = self._insert(36.7, "2026-07-15T08:00:00")
        newer_id = self._insert(36.8, "2026-07-15T09:00:00")
        delayed_result = {
            "status": "UNUSUAL TEMPERATURE PATTERN DETECTED",
            "why": "The delayed result describes older data.",
            "action": "Collect another consistent measurement.",
        }
        conn = app_module.get_db()
        try:
            app_module.save_assessment(
                conn,
                VALID_RESULT,
                "2026-07-15T09:01:00",
                newer_id,
                "2026-07-15T09:00:00",
            )
            app_module.save_assessment(
                conn,
                delayed_result,
                "2026-07-15T09:02:00",
                older_id,
                "2026-07-15T08:00:00",
            )
            conn.commit()
            saved = app_module.load_saved_assessment(conn)
        finally:
            conn.close()

        self.assertEqual(
            {
                **VALID_RESULT,
                "created_at": "2026-07-15T09:01:00",
                "data_through": "2026-07-15T09:00:00",
                "outdated": False,
            },
            saved,
        )

    def test_post_returns_persisted_outdated_state_when_reading_arrives_during_ai(self):
        covered_at = datetime.now().isoformat(timespec="seconds")
        self._insert(36.7, covered_at)

        def request_ai(*_args):
            self._insert(36.9, datetime.now().isoformat(timespec="seconds"))
            return VALID_RESULT

        with patch.object(
            app_module, "request_temperature_assessment", side_effect=request_ai
        ):
            response = self.client.post("/api/assessment")

        persisted = self.client.get("/api/data").json["assessment"]
        self.assertEqual(200, response.status_code)
        self.assertEqual(persisted, response.get_json())
        self.assertEqual(covered_at, response.json["data_through"])
        self.assertTrue(response.json["outdated"])

    def test_summary_and_coverage_metadata_use_the_same_database_snapshot(self):
        covered_at = date.today().isoformat() + "T08:00:00"
        inserted_during_aggregation_at = date.today().isoformat() + "T09:00:00"
        self._insert(36.7, covered_at)
        original_build_summary = app_module.build_assessment_summary
        snapshot_connection = {}

        def build_summary_then_insert(conn, today):
            snapshot_connection["conn"] = conn
            summary = original_build_summary(conn, today)
            self._insert(36.9, inserted_during_aggregation_at)
            return summary

        def request_ai(*_args):
            with self.assertRaises(sqlite3.ProgrammingError):
                snapshot_connection["conn"].execute("SELECT 1")
            return VALID_RESULT

        with (
            patch.object(
                app_module,
                "build_assessment_summary",
                side_effect=build_summary_then_insert,
            ),
            patch.object(
                app_module,
                "request_temperature_assessment",
                side_effect=request_ai,
            ) as request_ai,
        ):
            response = self.client.post("/api/assessment")

        self.assertEqual(200, response.status_code)
        self.assertEqual(36.7, request_ai.call_args.args[0]["today_avg"])
        self.assertEqual(covered_at, response.json["data_through"])
        self.assertTrue(response.json["outdated"])

    def test_api_data_has_null_assessment_before_one_is_saved(self):
        response = self.client.get("/api/data")

        self.assertEqual(200, response.status_code)
        self.assertIn("assessment", response.json)
        self.assertIsNone(response.json["assessment"])

    def test_missing_environment_returns_exact_sanitized_503(self):
        self._insert(36.8, datetime.now().isoformat(timespec="seconds"))
        readings_before = self._reading_rows()
        os.environ.pop("OPENROUTER_API_KEY", None)
        os.environ.pop("OPENROUTER_MODEL", None)

        with self.assertLogs(app_module.app.logger, level="ERROR") as logs:
            response = self.client.post(
                "/api/assessment",
                json={"api_key": "client-secret", "upstream_detail": "private"},
            )

        self.assertEqual(503, response.status_code)
        self.assertEqual(
            {
                "status": "AI UNAVAILABLE",
                "why": "The AI assessment could not be generated.",
                "action": "Check the server configuration or try again.",
            },
            response.get_json(),
        )
        self.assertNotIn("client-secret", response.get_data(as_text=True))
        self.assertNotIn("private", response.get_data(as_text=True))
        self.assertIn("assessment", " ".join(logs.output).lower())
        self.assertEqual(readings_before, self._reading_rows())


if __name__ == "__main__":
    unittest.main()
