import json
import unittest

from ai_assessment import (
    AssessmentUnavailable,
    NO_UNUSUAL,
    UNUSUAL,
    apply_guardrails,
    request_temperature_assessment,
    validate_assessment,
)


SUMMARY = {
    "today_avg": 36.8,
    "daily_averages": [
        {"date": "2026-07-13", "day": "Monday", "celsius": 36.6},
        {"date": "2026-07-14", "day": "Tuesday", "celsius": 36.7},
        {"date": "2026-07-15", "day": "Wednesday", "celsius": 36.8},
    ],
}


class ValidationTests(unittest.TestCase):
    def test_rejects_unapproved_status(self):
        with self.assertRaises(AssessmentUnavailable):
            validate_assessment(
                {
                    "status": "NORMAL",
                    "why": "The averages are steady.",
                    "action": "Continue collecting readings.",
                }
            )


class GuardrailTests(unittest.TestCase):
    def test_upgrades_no_unusual_result_outside_prototype_range(self):
        result = apply_guardrails(
            {
                "status": NO_UNUSUAL,
                "why": "The averages show no unusual pattern.",
                "action": "Continue collecting readings.",
            },
            {"today_avg": 37.3, "daily_averages": []},
        )

        self.assertEqual(UNUSUAL, result["status"])
        self.assertIn("prototype range", result["why"].lower())

    def test_upgrades_no_unusual_result_for_half_degree_day_to_day_change(self):
        result = apply_guardrails(
            {
                "status": NO_UNUSUAL,
                "why": "The averages show no unusual pattern.",
                "action": "Continue collecting readings.",
            },
            {
                "today_avg": 36.8,
                "daily_averages": [
                    {"date": "2026-07-14", "day": "Tuesday", "celsius": 36.3},
                    {"date": "2026-07-15", "day": "Wednesday", "celsius": 36.8},
                ],
            },
        )

        self.assertEqual(UNUSUAL, result["status"])
        self.assertIn("day-to-day", result["why"].lower())


class RequestTests(unittest.TestCase):
    def test_guardrail_preserves_sparse_history_disclosure(self):
        sparse_summary = {
            "today_avg": 37.3,
            "daily_averages": [
                {"date": "2026-07-14", "day": "Tuesday", "celsius": 36.9},
                {"date": "2026-07-15", "day": "Wednesday", "celsius": 37.3},
            ],
        }

        def transport(*_args):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "status": NO_UNUSUAL,
                                    "why": "The averages show no unusual pattern.",
                                    "action": "Continue collecting readings.",
                                }
                            )
                        }
                    }
                ]
            }

        result = request_temperature_assessment(
            sparse_summary, "secret-api-key", "chosen/model", transport
        )

        self.assertEqual(UNUSUAL, result["status"])
        self.assertEqual(
            "Collect readings on at least two earlier days before relying on the "
            "seven-day trend.",
            result["action"],
        )

    def test_request_sends_only_aggregate_summary_and_returns_valid_result(self):
        captured = {}

        def transport(url, headers, payload, timeout):
            captured.update(
                url=url, headers=headers, payload=payload, timeout=timeout
            )
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "status": NO_UNUSUAL,
                                    "why": "Today's average is within the prototype range.",
                                    "action": "Continue collecting consistent measurements.",
                                }
                            )
                        }
                    }
                ]
            }

        result = request_temperature_assessment(
            SUMMARY, "secret-api-key", "chosen/model", transport
        )

        self.assertEqual(
            "https://openrouter.ai/api/v1/chat/completions", captured["url"]
        )
        self.assertEqual(20, captured["timeout"])
        self.assertNotIn("secret-api-key", json.dumps(captured["payload"]))
        user_message = next(
            message
            for message in captured["payload"]["messages"]
            if message["role"] == "user"
        )
        system_message = next(
            message
            for message in captured["payload"]["messages"]
            if message["role"] == "system"
        )
        self.assertEqual(SUMMARY, json.loads(user_message["content"]))
        self.assertIn(
            '{"status":"<status>","why":"<one sentence>","action":"<one sentence>"}',
            system_message["content"],
        )
        self.assertIn(
            f'The status value must be exactly either "{NO_UNUSUAL}" or "{UNUSUAL}".',
            system_message["content"],
        )
        self.assertEqual(NO_UNUSUAL, result["status"])

    def test_request_rejects_malformed_openrouter_content(self):
        def transport(*_args):
            return {"choices": [{"message": {"content": "not-json"}}]}

        with self.assertRaises(AssessmentUnavailable):
            request_temperature_assessment(
                SUMMARY, "secret-api-key", "chosen/model", transport
            )


if __name__ == "__main__":
    unittest.main()
