import unittest
from pathlib import Path


HTML = (Path(__file__).resolve().parents[1] / "index.html").read_text(encoding="utf-8")


class DashboardStatusTests(unittest.TestCase):
    def test_dashboard_indicator_uses_inclusive_normal_range(self):
        self.assertIn("celsius >= 36.0 && celsius <= 37.0", HTML)
        self.assertNotIn("celsius >= 36.1 && celsius <= 37.2", HTML)

    def test_normal_statuses_have_english_and_thai_labels(self):
        for expected in (
            "normal: 'Normal'",
            "normalImproved: 'Normal — Improved'",
            "normal: 'ปกติ'",
            "normalImproved: 'ปกติ — ดีขึ้น'",
            "NORMAL: t('normal')",
            "NORMAL_IMPROVED: t('normalImproved')",
        ):
            self.assertIn(expected, HTML)

    def test_language_switch_rerenders_saved_normal_status(self):
        self.assertIn("else renderAssessment(latestAssessment);", HTML)
        self.assertIn("if (latestDashboardData) renderDashboard(latestDashboardData);", HTML)

    def test_normal_status_has_light_and_dark_styling(self):
        self.assertIn(".assessment-status.normal", HTML)
        self.assertIn(":root[data-theme=\"dark\"] .assessment-status.normal", HTML)
        self.assertIn("state.classList.add('normal')", HTML)

    def test_chart_hover_temperature_stays_on_one_tooltip_line(self):
        self.assertRegex(
            HTML,
            r"(?s)\.value\s*\{[^}]*display:inline-flex[^}]*white-space:nowrap",
        )
        self.assertIn("line-height:1", HTML)

    def test_thai_bold_ui_uses_bundled_kanit_font(self):
        project_root = Path(__file__).resolve().parents[1]
        font_path = project_root / "assets" / "fonts" / "Kanit-Bold.ttf"
        license_path = project_root / "assets" / "fonts" / "OFL.txt"
        self.assertTrue(font_path.is_file())
        self.assertGreater(font_path.stat().st_size, 100_000)
        self.assertIn('@font-face', HTML)
        self.assertIn('url("assets/fonts/Kanit-Bold.ttf")', HTML)
        self.assertIn(':lang(th) .brand', HTML)
        self.assertIn("SIL OPEN FONT LICENSE", license_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
