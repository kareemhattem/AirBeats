// =============================================================================
// AirBeats DAQ Firmware
// Arduino Mega 2560
//
// Acquires:
//   - Pressure sensor     (A0)
//   - Flex sensors 1-4    (A1-A4)
//   - IMU 6-axis          (I2C, address 0x68, AlashMPU library)
//
// Serial packet format (one line per sample):
//   timestamp_ms,pressure,flex1,flex2,flex3,flex4,ax,ay,az,gx,gy,gz
//
// Baud rate  : 115200
// Sample rate: 50 Hz (20 ms interval)
// =============================================================================

#include <Wire.h>
#include <AlashMPU.h>

// -----------------------------------------------------------------------------
// Pin configuration
// -----------------------------------------------------------------------------
static const int PIN_PRESSURE = A0;
static const int PIN_FLEX1    = A1;
static const int PIN_FLEX2    = A2;
static const int PIN_FLEX3    = A3;
static const int PIN_FLEX4    = A4;

// -----------------------------------------------------------------------------
// Timing configuration
// -----------------------------------------------------------------------------
static const unsigned long SAMPLE_INTERVAL_MS = 20;   // 50 Hz
static const unsigned long SERIAL_BAUD        = 115200;

// Each analog value is the average of this many readings, taken after one
// discarded reading (see readAnalog).
static const int ADC_SAMPLES = 16;

// I2C timeout. Without it, a loose SDA/SCL wire can freeze Wire forever and
// the whole data stream stops. 3000 us is far longer than a normal read.
static const unsigned long I2C_TIMEOUT_US = 3000;

// -----------------------------------------------------------------------------
// IMU instance
// -----------------------------------------------------------------------------
AlashMPU mpu;

// -----------------------------------------------------------------------------
// Timing state
// -----------------------------------------------------------------------------
unsigned long lastSampleTime = 0;

// False if the IMU did not answer at startup. Analog sensors still stream;
// the IMU fields are sent as 0.
bool imuOk = false;

// -----------------------------------------------------------------------------
// Setup
// -----------------------------------------------------------------------------
void setup() {
  Serial.begin(SERIAL_BAUD);

  // Allow serial monitor to connect before we send anything
  delay(500);

  // Initialise I2C bus and IMU
  Wire.begin();
  setI2cTimeout();

  imuOk = mpu.begin();
  setI2cTimeout();   // again, in case the library re-ran Wire.begin()

  if (imuOk) {
    // Calibrate the IMU offsets. Keep the glove completely still during setup.
    // The AlashMPU calibrate() function averages several readings to estimate
    // gyroscope bias and accelerometer offset.
    mpu.calibrate();
  } else {
    // Do NOT halt: the flex and pressure sensors still work without the IMU,
    // so keep streaming them and send 0 for the IMU fields. Check the IMU's
    // SDA (pin 20), SCL (pin 21), VCC and GND wires.
    Serial.println("ERROR:IMU_INIT_FAILED");
  }

  // Tell the Python serial reader that the firmware is running and ready.
  Serial.println("READY");
}

// -----------------------------------------------------------------------------
// Main loop
// Non-blocking: checks elapsed time instead of calling delay().
// delay() would stall the CPU and prevent anything else from running.
// -----------------------------------------------------------------------------
void loop() {
  unsigned long now = millis();

  if (now - lastSampleTime >= SAMPLE_INTERVAL_MS) {
    lastSampleTime = now;
    sendPacket(now);
  }
}

// -----------------------------------------------------------------------------
// setI2cTimeout
// If an I2C transfer stalls (loose wire, noise on long glove wires), give up
// after I2C_TIMEOUT_US and reset the bus instead of freezing the board.
// Needs Arduino AVR core 1.8.3 or newer (Boards Manager). Not wrapped in
// #if WIRE_HAS_TIMEOUT on purpose: core 1.8.8 has the function but does not
// define that macro, so the guard would silently skip the timeout.
// -----------------------------------------------------------------------------
void setI2cTimeout() {
  Wire.setWireTimeout(I2C_TIMEOUT_US, true);
}

// -----------------------------------------------------------------------------
// readAnalog
// The ADC has one sampling capacitor shared by all pins. With 34 kOhm flex
// dividers (the ATmega2560 datasheet asks for 10 kOhm or less), the first
// reading after switching pins can still hold some of the previous pin's
// voltage. Discard it, then average ADC_SAMPLES readings to lower the noise.
// The 0.1 uF capacitor on each pin does most of this work; this covers a
// missing or badly placed capacitor. Cost: ~1.9 ms per pin, ~9.5 ms per packet
// (of the 20 ms between packets). 16 readings halve the noise vs 4, which
// matters when a finger only moves the reading by 15-30 counts.
// -----------------------------------------------------------------------------
int readAnalog(int pin) {
  analogRead(pin);                 // discard: lets the sampling cap settle
  long sum = 0;
  for (int i = 0; i < ADC_SAMPLES; i++) {
    sum += analogRead(pin);
  }
  return (int)((sum + ADC_SAMPLES / 2) / ADC_SAMPLES);
}

// -----------------------------------------------------------------------------
// sendPacket
// Reads all sensors and transmits one CSV line to the serial port.
//
// Packet format:
//   timestamp_ms,pressure,flex1,flex2,flex3,flex4,ax,ay,az,gx,gy,gz
//
// Analog values are raw 10-bit ADC integers (0-1023).
// Accelerometer values are in g (gravitational units).
// Gyroscope values are in degrees per second.
// println() appends \r\n which the Python parser uses as the packet terminator.
// -----------------------------------------------------------------------------
void sendPacket(unsigned long timestamp_ms) {

  // Analog reads (10-bit ADC, 0-1023)
  int pressure = readAnalog(PIN_PRESSURE);
  int flex1    = readAnalog(PIN_FLEX1);
  int flex2    = readAnalog(PIN_FLEX2);
  int flex3    = readAnalog(PIN_FLEX3);
  int flex4    = readAnalog(PIN_FLEX4);

  // IMU reads via AlashMPU
  // accelX/Y/Z : gravitational units (g)
  // gyroX/Y/Z  : degrees per second (deg/s)
  float ax = 0, ay = 0, az = 0, gx = 0, gy = 0, gz = 0;
  if (imuOk) {
    ax = mpu.accelX();
    ay = mpu.accelY();
    az = mpu.accelZ();
    gx = mpu.gyroX();
    gy = mpu.gyroY();
    gz = mpu.gyroZ();
  }

  // Report a stalled I2C read on its own line (Python prints ERROR lines and
  // skips them), so a flaky IMU wire shows up instead of silently freezing.
  if (Wire.getWireTimeoutFlag()) {
    Wire.clearWireTimeoutFlag();
    Serial.println("ERROR:IMU_I2C_TIMEOUT");
  }

  // Transmit packet as comma-separated values, terminated by newline
  Serial.print(timestamp_ms);  Serial.print(',');
  Serial.print(pressure);       Serial.print(',');
  Serial.print(flex1);          Serial.print(',');
  Serial.print(flex2);          Serial.print(',');
  Serial.print(flex3);          Serial.print(',');
  Serial.print(flex4);          Serial.print(',');
  Serial.print(ax, 4);          Serial.print(',');
  Serial.print(ay, 4);          Serial.print(',');
  Serial.print(az, 4);          Serial.print(',');
  Serial.print(gx, 4);          Serial.print(',');
  Serial.print(gy, 4);          Serial.print(',');
  Serial.println(gz, 4);        // println adds \r\n — packet terminator
}
