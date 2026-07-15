import json
import unittest

from ai_assessment import (
    AssessmentUnavailable,
    request_temperature_assessment,
)


SUMMARY = {
    "today_avg": 38.0,
    "daily_averages": [
        {
            "date": f"2026-07-{day:02d}",
            "day": "Today" if day == 15 else "Earlier",
            "celsius": 39.0 if day == 14 else (38.0 if day == 15 else None),
            "reading_count": 1 if day >= 14 else 0,
        }
        for day in range(9, 16)
    ],
}


class ActionGenerationContractTests(unittest.TestCase):
    def test_openrouter_receives_locked_status_and_returns_action_only(self):
        captured = {}

        def transport(url, headers, payload, timeout):
            captured.update(url=url, headers=headers, payload=payload, timeout=timeout)
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"action": "Continue monitoring consistently."}
                            )
                        }
                    }
                ]
            }

        result = request_temperature_assessment(
            SUMMARY, "IMPROVING", "secret", "chosen/model", transport
        )

        self.assertEqual({"action": "Continue monitoring consistently."}, result)
        system_prompt = captured["payload"]["messages"][0]["content"]
        self.assertIn('locked the status as "IMPROVING"', system_prompt)
        self.assertIn("You are Abdul", system_prompt)
        self.assertIn("inclusive 36.0-37.0 C range", system_prompt)
        self.assertIn('{"action":"<one short sentence>"}', system_prompt)
        self.assertNotIn('{"trend":', system_prompt)

    def test_openrouter_cannot_return_a_status_field(self):
        def transport(*_args):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "trend": "WORSENING",
                                    "action": "Continue monitoring consistently.",
                                }
                            )
                        }
                    }
                ]
            }

        with self.assertRaises(AssessmentUnavailable):
            request_temperature_assessment(
                SUMMARY, "NORMAL", "secret", "chosen/model", transport
            )


if __name__ == "__main__":
    unittest.main()
