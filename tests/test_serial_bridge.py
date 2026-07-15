import unittest
from unittest.mock import MagicMock, patch

from serial_bridge import MeasurementCollector, parse_temperature, post_temperature


class SerialTemperatureParserTests(unittest.TestCase):
    def test_parses_firmware_temperature_line(self):
        self.assertEqual(36.72, parse_temperature("TEMP_C:36.72"))

    def test_ignores_status_and_malformed_lines(self):
        invalid_lines = (
            "MAX30205 detected at I2C address 0x48.",
            "TEMP_C:not-a-number",
            "TEMP_C:nan",
            "TEMP_C:51",
            "",
        )
        for line in invalid_lines:
            with self.subTest(line=line):
                self.assertIsNone(parse_temperature(line))

    def test_rejects_zero_from_incomplete_i2c_reads(self):
        self.assertIsNone(parse_temperature("TEMP_C:0"))

    def test_accepts_device_range_upper_boundary(self):
        self.assertEqual(50.0, parse_temperature("TEMP_C:50"))

    @patch("serial_bridge.urlopen")
    def test_posts_only_celsius_to_flask(self, open_url):
        response = MagicMock()
        response.__enter__.return_value.status = 201
        open_url.return_value = response

        self.assertEqual(
            201,
            post_temperature(36.72, "http://localhost:5000/api/reading"),
        )

        request = open_url.call_args.args[0]
        self.assertEqual("POST", request.get_method())
        self.assertEqual(b'{"celsius": 36.72}', request.data)
        self.assertEqual("application/json", request.get_header("Content-type"))


class MeasurementCollectorTests(unittest.TestCase):
    def test_returns_rounded_average_after_five_readings(self):
        collector = MeasurementCollector()
        collector.process_line("MEASUREMENT_START")

        results = [
            collector.process_line(f"TEMP_C:{value}")
            for value in (36.10, 36.20, 36.30, 36.40, 36.55)
        ]

        self.assertEqual([None, None, None, None, 36.31], results)
        self.assertFalse(collector.active)
        self.assertIsNone(collector.process_line("TEMP_C:40.00"))

    def test_new_start_discards_incomplete_samples(self):
        collector = MeasurementCollector()
        collector.process_line("MEASUREMENT_START")
        collector.process_line("TEMP_C:35.00")
        collector.process_line("TEMP_C:36.00")

        collector.process_line("MEASUREMENT_START")

        self.assertEqual([], collector.samples)
        self.assertTrue(collector.active)

    def test_ignores_invalid_readings_until_five_valid_samples(self):
        collector = MeasurementCollector()
        collector.process_line("MEASUREMENT_START")

        for line in ("TEMP_C:nan", "READ_ERROR: invalid", "TEMP_C:0", "TEMP_C:51"):
            self.assertIsNone(collector.process_line(line))
        for _ in range(4):
            self.assertIsNone(collector.process_line("TEMP_C:36.50"))

        self.assertEqual(36.5, collector.process_line("TEMP_C:36.50"))

    def test_ignores_readings_outside_measurement_cycle(self):
        collector = MeasurementCollector()

        for _ in range(5):
            self.assertIsNone(collector.process_line("TEMP_C:36.50"))

        self.assertEqual([], collector.samples)


if __name__ == "__main__":
    unittest.main()
