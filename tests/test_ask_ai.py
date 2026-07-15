import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import app as application
from ai_assessment import AssessmentUnavailable, request_general_answer


class GeneralAnswerContractTests(unittest.TestCase):
    def test_prompt_contains_question_server_context_and_language_rules(self):
        captured = {}
        summary = {
            "today_avg": 38.0,
            "daily_averages": [
                {
                    "date": (date.today() - timedelta(days=6 - index)).isoformat(),
                    "day": "Today" if index == 6 else "Earlier",
                    "celsius": 38.0 if index == 6 else None,
                    "reading_count": 1 if index == 6 else 0,
                }
                for index in range(7)
            ],
        }

        def transport(url, headers, payload, timeout):
            captured.update(payload=payload, headers=headers)
            return {"choices": [{"message": {"content": '{"answer":"คำตอบสั้น ๆ"}'}}]}

        result = request_general_answer(
            "วันนี้เป็นอย่างไร", summary, "NOT ENOUGH DATA", "secret", "model", transport
        )

        self.assertEqual({"answer": "คำตอบสั้น ๆ"}, result)
        system = captured["payload"]["messages"][0]["content"]
        user = json.loads(captured["payload"]["messages"][1]["content"])
        self.assertIn("same language", system)
        self.assertIn("You are Abdul", system)
        self.assertIn("authoritative", system)
        self.assertIn("no live web access", system)
        self.assertIn("clinical thermometer", system)
        self.assertIn("3 to 5 short sentences", system)
        self.assertIn("trouble breathing", system)
        self.assertIn("skin-sensor", system)
        self.assertEqual("วันนี้เป็นอย่างไร", user["question"])
        self.assertEqual("NOT ENOUGH DATA", user["dashboard_context"]["locked_status"])
        self.assertEqual(summary["daily_averages"], user["dashboard_context"]["daily_averages"])

    def test_rejects_malformed_empty_and_oversized_answers(self):
        summary = {"today_avg": None, "daily_averages": []}
        bad_contents = ('not json', '{"answer":""}', json.dumps({"answer": "x" * 1201}))
        for content in bad_contents:
            with self.subTest(content=content[:20]):
                with self.assertRaises(AssessmentUnavailable):
                    request_general_answer(
                        "question", summary, "NOT ENOUGH DATA", "key", "model",
                        lambda *_args, content=content: {
                            "choices": [{"message": {"content": content}}]
                        },
                    )


class AskEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.original_db_path = application.DB_PATH
        self.original_legacy_db_path = application.LEGACY_DB_PATH
        application.DB_PATH = Path(self.temp_directory.name) / "temperature.db"
        application.LEGACY_DB_PATH = Path(self.temp_directory.name) / "missing.db"
        application.init_db()
        application.app.config.update(TESTING=True)
        self.client = application.app.test_client()
        os.environ["OPENROUTER_API_KEY"] = "key"
        os.environ["OPENROUTER_MODEL"] = "model"

    def tearDown(self):
        application.DB_PATH = self.original_db_path
        application.LEGACY_DB_PATH = self.original_legacy_db_path
        self.temp_directory.cleanup()

    @patch("app.request_general_answer")
    def test_uses_server_readings_and_locked_status_not_client_context(self, ask):
        ask.return_value = {"answer": "Server-derived answer."}
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        today = date.today().isoformat()
        self.client.post("/api/reading", json={"celsius": 36.5, "recorded_at": f"{yesterday}T10:00:00"})
        self.client.post("/api/reading", json={"celsius": 39.0, "recorded_at": f"{today}T10:00:00"})

        response = self.client.post(
            "/api/ask",
            json={"question": " What is the status? ", "today_avg": 36.5, "locked_status": "NORMAL"},
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual({"answer": "Server-derived answer."}, response.get_json())
        question, summary, status, key, model = ask.call_args.args
        self.assertEqual("What is the status?", question)
        self.assertEqual(39.0, summary["today_avg"])
        self.assertEqual("WORSENING", status)
        self.assertEqual(("key", "model"), (key, model))

    @patch("app.request_general_answer")
    def test_invalid_requests_return_400_without_ai_call(self, ask):
        requests = [
            self.client.post("/api/ask", data="plain text", content_type="text/plain"),
            self.client.post("/api/ask", data="{", content_type="application/json"),
            self.client.post("/api/ask", json=[]),
            self.client.post("/api/ask", json={}),
            self.client.post("/api/ask", json={"question": "   "}),
            self.client.post("/api/ask", json={"question": "x" * 501}),
        ]
        self.assertTrue(all(response.status_code == 400 for response in requests))
        ask.assert_not_called()

    @patch("app.request_general_answer", side_effect=AssessmentUnavailable("secret detail"))
    def test_upstream_failure_is_sanitized(self, _ask):
        response = self.client.post("/api/ask", json={"question": "Hello"})
        self.assertEqual(503, response.status_code)
        self.assertEqual({"error": "AI unavailable — check server side"}, response.get_json())


class AskDashboardTests(unittest.TestCase):
    def test_card_order_behavior_and_localization(self):
        html = (Path(__file__).resolve().parents[1] / "index.html").read_text(encoding="utf-8")
        self.assertLess(html.index('id="ai-assessment"'), html.index('id="ask-ai"'))
        self.assertLess(html.index('id="ask-ai"'), html.index('id="footer-note"'))
        for expected in (
            "askForm.addEventListener('submit', submitQuestion)",
            "if (isAsking) return",
            "askAnswer.textContent = result.answer",
            "askAnswer.hidden = false",
            "askTitle: 'Ask Abdul!'",
            "askTitle: 'อับดุล ตอบได้!'",
            "data-i18n-placeholder=\"askPlaceholder\"",
            'class="section-divider"',
            "aiConclusion: 'Review your 7-day trend'",
            "analyzeTrend: 'Analyze readings'",
            "aiAnalysis: 'ภาพรวมจาก AI'",
            'id="ai-model">google/gemini-2.5-flash-lite</code>',
            'id="ask-ai-model">google/gemini-2.5-flash-lite</code>',
            "document.getElementById('ai-model').textContent = d.ai_model || t('notConfigured')",
            "document.getElementById('ask-ai-model').textContent = d.ai_model || t('notConfigured')",
            'class="service-status offline"',
            "setServiceStatus(true)",
            "setServiceStatus(false)",
            "currentStateLabel.textContent = `${t('currentStateLabel')}: `",
            "actionLabel.textContent = `${t('actionLabel')}: `",
            "result.append(currentState, action)",
        ):
            self.assertIn(expected, html)
        self.assertNotIn("trendHeading", html)


if __name__ == "__main__":
    unittest.main()
