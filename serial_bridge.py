"""Forward MAX30205 readings from an ESP8266 USB serial port to Flask."""

import argparse
import json
import math
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

try:
    import serial
except ImportError:  # Give a clearer message than a module import traceback.
    serial = None


DEFAULT_PORT = "COM4"
DEFAULT_BAUD = 115200
DEFAULT_SERVER_URL = "http://localhost:5000/api/reading"
READING_PREFIX = "TEMP_C:"
MEASUREMENT_START = "MEASUREMENT_START"
REQUIRED_READINGS = 5


def parse_temperature(line):
    """Return a valid Celsius value from one firmware line, otherwise None."""
    if not line.startswith(READING_PREFIX):
        return None
    try:
        celsius = float(line[len(READING_PREFIX) :].strip())
    except ValueError:
        return None
    # The ProtoCentral library represents an incomplete two-byte I2C read as 0.0.
    # A body-temperature session must never count that sentinel as a real sample.
    if not math.isfinite(celsius) or not 0.0 < celsius <= 50.0:
        return None
    return celsius


def post_temperature(celsius, server_url):
    """POST one reading and return the HTTP response code."""
    body = json.dumps({"celsius": celsius}).encode("utf-8")
    request = Request(
        server_url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=5) as response:
        return response.status


class MeasurementCollector:
    """Collect one reset-delimited set of readings and return its average."""

    def __init__(self, required_readings=REQUIRED_READINGS):
        self.required_readings = required_readings
        self.active = False
        self.samples = []

    def process_line(self, line):
        """Process one firmware line and return a completed average, if any."""
        if line == MEASUREMENT_START:
            self.active = True
            self.samples = []
            return None

        if not self.active:
            return None

        celsius = parse_temperature(line)
        if celsius is None:
            return None

        self.samples.append(celsius)
        if len(self.samples) < self.required_readings:
            return None

        average = round(sum(self.samples) / self.required_readings, 2)
        self.active = False
        return average


def run_bridge(port, baud, server_url):
    """Reconnect forever and post one five-reading average after each reset."""
    if serial is None:
        raise SystemExit(
            "pyserial is required. Run: python -m pip install -r requirements.txt"
        )

    print(f"USB bridge waiting for ESP8266 on {port} at {baud} baud.")
    print("Close Arduino Serial Monitor before running this bridge.")

    while True:
        try:
            with serial.Serial(port, baud, timeout=2) as device:
                collector = MeasurementCollector()
                print(f"Connected to {port}. Press RST to start a five-reading measurement.")
                while True:
                    line = device.readline().decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    print(f"[ESP8266] {line}")
                    previous_count = len(collector.samples)
                    average = collector.process_line(line)
                    if line == MEASUREMENT_START:
                        print("[Bridge] New measurement started; collecting 5 samples.")
                    elif len(collector.samples) > previous_count:
                        print(
                            f"[Bridge] Collected sample "
                            f"{len(collector.samples)}/{collector.required_readings}."
                        )
                    if average is None:
                        continue
                    print(f"[Bridge] Five-sample average: {average:.2f} C.")
                    try:
                        response_code = post_temperature(average, server_url)
                        if response_code == 201:
                            print(f"[Flask] Stored average {average:.2f} C (HTTP 201).")
                            print("[Bridge] Waiting for the next RST press.")
                        else:
                            print(f"[Flask] Unexpected HTTP {response_code}.")
                    except HTTPError as error:
                        print(f"[Flask] HTTP {error.code}; press RST to try a new measurement.")
                    except URLError as error:
                        print(f"[Flask] Cannot reach server: {error.reason}; press RST to retry.")
        except serial.SerialException as error:
            print(f"[Serial] {error}. Retrying in 5 seconds.")
            time.sleep(5)


def main():
    parser = argparse.ArgumentParser(
        description="Forward ESP8266 MAX30205 USB readings to the Flask dashboard."
    )
    parser.add_argument("--port", default=DEFAULT_PORT, help="Serial port (default: COM4)")
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD)
    parser.add_argument("--url", default=DEFAULT_SERVER_URL)
    args = parser.parse_args()
    try:
        run_bridge(args.port, args.baud, args.url)
    except KeyboardInterrupt:
        print("\nUSB bridge stopped.")


if __name__ == "__main__":
    main()
