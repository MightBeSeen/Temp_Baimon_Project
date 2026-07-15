#include <Wire.h>
#include <math.h>

#include <Protocentral_MAX30205.h>

namespace {
constexpr int SDA_PIN = D2;  // GPIO4; do not use SD2
constexpr int SCL_PIN = D1;  // GPIO5; do not use SD1
constexpr uint32_t SENSOR_RETRY_MS = 5000;
constexpr uint32_t READING_INTERVAL_MS = 3000;
constexpr uint8_t REQUIRED_READINGS = 5;
constexpr float MIN_DEVICE_CELSIUS = 0.0F;
constexpr float MAX_DEVICE_CELSIUS = 50.0F;
constexpr uint8_t MIN_SENSOR_ADDRESS = 0x40;
constexpr uint8_t MAX_SENSOR_ADDRESS = 0x5F;
constexpr uint8_t TEMPERATURE_REGISTER = 0x00;

MAX30205 temperatureSensor;
uint8_t sensorAddress = 0;
uint32_t lastReadingMs = 0;
uint8_t validReadingCount = 0;
bool measurementComplete = false;

bool addressResponds(uint8_t address) {
  Wire.beginTransmission(address);
  return Wire.endTransmission() == 0;
}

uint8_t findSensorAddress() {
  // MAX30205 address-select pins allow any 7-bit address from 0x40 to 0x5F.
  for (uint8_t address = MIN_SENSOR_ADDRESS;
       address <= MAX_SENSOR_ADDRESS; ++address) {
    if (addressResponds(address)) {
      return address;
    }
  }
  return 0;
}

void waitForSensor() {
  while (true) {
    const uint8_t address = findSensorAddress();
    if (address != 0) {
      // ProtoCentral's helper scans only 0x48/0x49. Set the discovered address
      // directly so modules configured elsewhere in the valid range work too.
      temperatureSensor.sensorAddress = address;
      temperatureSensor.begin();
      sensorAddress = address;
      Serial.printf("MAX30205 detected at I2C address 0x%02X.\n", address);
      return;
    }

    Serial.println(
        "MAX30205 not found. Check 3.3 V, GND, SDA D2, and SCL D1. "
        "Retrying in 5 seconds.");
    delay(SENSOR_RETRY_MS);
  }
}

bool readTemperature(float &celsius) {
  Wire.beginTransmission(sensorAddress);
  Wire.write(TEMPERATURE_REGISTER);
  if (Wire.endTransmission(false) != 0) {
    return false;
  }

  const uint8_t received =
      Wire.requestFrom(sensorAddress, static_cast<uint8_t>(2));
  if (received != 2 || Wire.available() < 2) {
    while (Wire.available()) {
      Wire.read();
    }
    return false;
  }

  const uint16_t raw =
      (static_cast<uint16_t>(Wire.read()) << 8) | Wire.read();
  celsius = static_cast<int16_t>(raw) * 0.00390625F;
  return true;
}
}  // namespace

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("Starting MAX30205 USB temperature monitor.");

  pinMode(SDA_PIN, INPUT_PULLUP);
  pinMode(SCL_PIN, INPUT_PULLUP);
  Wire.begin(SDA_PIN, SCL_PIN);
  Wire.setClock(50000);
  waitForSensor();

  Serial.println("MEASUREMENT_START");
  Serial.println("Waiting 3 seconds before sample 1 of 5.");
  lastReadingMs = millis();
}

void loop() {
  if (measurementComplete) {
    delay(100);
    return;
  }

  const uint32_t now = millis();
  if (now - lastReadingMs < READING_INTERVAL_MS) {
    delay(50);
    return;
  }
  lastReadingMs = now;

  float celsius = 0.0F;
  if (!readTemperature(celsius)) {
    Serial.println("READ_ERROR: incomplete I2C read; retrying in 3 seconds");
    return;
  }

  if (!isfinite(celsius) || celsius <= MIN_DEVICE_CELSIUS ||
      celsius > MAX_DEVICE_CELSIUS) {
    Serial.println("READ_ERROR: invalid MAX30205 temperature; retrying in 3 seconds");
    return;
  }

  ++validReadingCount;
  Serial.printf("TEMP_C:%.2f\n", celsius);
  Serial.printf("Sample %u of %u complete.\n", validReadingCount,
                REQUIRED_READINGS);

  if (validReadingCount == REQUIRED_READINGS) {
    measurementComplete = true;
    Serial.println("MEASUREMENT_DONE");
    Serial.println("Measurement complete. Press RST to measure again.");
  }
}
