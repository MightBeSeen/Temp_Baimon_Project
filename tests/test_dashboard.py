import re
import unittest
from pathlib import Path


HTML = (Path(__file__).resolve().parents[1] / "index.html").read_text(
    encoding="utf-8"
)


class DashboardAssessmentContractTests(unittest.TestCase):
    def test_assessment_card_is_between_weekly_chart_and_footer(self):
        weekly = HTML.index('aria-labelledby="weekly-title"')
        assessment = HTML.index('id="ai-assessment"')
        footer = HTML.index('id="footer-note"')

        self.assertLess(weekly, assessment)
        self.assertLess(assessment, footer)
        self.assertIn("AI Temperature Assessment", HTML[assessment:footer])

    def test_confirmation_dialog_is_accessibly_labeled(self):
        dialog_match = re.search(
            r'<[^>]+role="dialog"[^>]+aria-modal="true"[^>]*>', HTML
        )
        self.assertIsNotNone(dialog_match)
        dialog_tag = dialog_match.group(0)
        labelled_by = re.search(r'aria-labelledby="([^"]+)"', dialog_tag)
        self.assertIsNotNone(labelled_by)
        self.assertRegex(
            HTML,
            rf'<h[1-6][^>]+id="{re.escape(labelled_by.group(1))}"[^>]*>',
        )

    def test_confirmation_dialog_has_cancel_and_send_actions(self):
        self.assertRegex(HTML, r'<button[^>]*>\s*Cancel\s*</button>')
        self.assertRegex(HTML, r'<button[^>]*>\s*Send to AI\s*</button>')

    def test_permanent_disclaimer_uses_exact_safety_language(self):
        self.assertIn(
            "Prototype only — uses skin-sensor data and is not a medical "
            "diagnosis. If you feel unwell or have severe symptoms, use a "
            "clinical thermometer and seek appropriate medical care.",
            HTML,
        )

    def test_empty_assessment_post_exists_only_in_confirmed_handler(self):
        post = "fetch('/api/assessment', { method: 'POST' })"
        self.assertEqual(1, HTML.count(post))

        handler = re.search(
            r'async function submitConfirmedAssessment\([^)]*\)\s*\{(?P<body>.*?)\n\s*\}',
            HTML,
            re.DOTALL,
        )
        self.assertIsNotNone(handler)
        self.assertIn(post, handler.group("body"))

        load_data = re.search(
            r'async function loadData\([^)]*\)\s*\{(?P<body>.*?)\n\s*\}',
            HTML,
            re.DOTALL,
        )
        self.assertIsNotNone(load_data)
        self.assertNotIn("/api/assessment", load_data.group("body"))

    def test_loading_label_is_exact(self):
        self.assertIn("Analyzing…", HTML)


if __name__ == "__main__":
    unittest.main()
