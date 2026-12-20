// =============================================================================
// AirBeats DAQ Firmware
// Arduino Mega 2560
//
// Acquires:
//   - Pressure sensor     (A0)
//   - Flex sensors 1-4    (A1-A4)
//   - IMU 6-axis          (I2C, address 0x68, AlashMPU library)
//
// Sampling is driven by a HARDWARE TIMER INTERRUPT (Timer1, CTC mode). The ISR
// fires exactly every 1/rate seconds (crystal accurate), stamps the time and
// raises a flag; loop() then reads the sensors. Unlike "if millis() - last >=
// 20", the sample instants never drift and do not depend on how long the
// previous loop took. The ISR also counts ticks: that count is the packet
// SEQUENCE NUMBER, so a sample that could not be sent in time shows up on the
// PC as a gap in the sequence (a lost packet), never silently.
//
// Two packet formats (the PC chooses with a command):
//
//  CSV text (default), one line per sample, 14 fields:
//    seq,t_us,pressure,flex1,flex2,flex3,flex4,ax,ay,az,gx,gy,gz,crc
//    crc = CRC-8 (poly 0x07) of every character before ",crc", in decimal.
//
//  Binary, 30 bytes per sample (little-endian):
//    [0]      0xAA start byte
//    [1..2]   seq       uint16
//    [3..6]   t_us      uint32  (micros() at the timer tick)
//    [7..16]  pressure, flex1..flex4   5 x uint16 (raw ADC 0-1023)
//    [17..22] ax, ay, az               3 x int16  (milli-g)
//    [23..28] gx, gy, gz               3 x int16  (0.1 deg/s)
//    [29]     CRC-8 of bytes 1..28
//
// Commands from the PC (text line ending in \n), answered with "OK ...":
//    RATE <hz>   sample rate, 10-500 Hz (default 50)
//    MODE CSV    text packets
//    MODE BIN    binary packets
//
// Floating-input check: once per second per channel the pin's internal
// pull-up is switched on for ~130 us and the pin is read. A pin with nothing
// connected jumps to ~1023; a wired divider (34k / 10k to GND) barely moves.
// The result is sent as a text line "FLOAT <mask>" (bit 0 = A0 ... bit 4 =
// A4) whenever it changes and every 2 s, so the packet format is unchanged.
//
// Text lines (READY, OK ..., FLOAT ..., ERROR:...) may appear in either mode.
// Timer1 is taken over for the sample clock: do not use analogWrite on
// pins 11/12 or tone() in this sketch.
// Baud rate: 115200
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

static const unsigned long SERIAL_BAUD = 115200;
static const uint16_t DEFAULT_RATE_HZ  = 50;

// One analogRead takes ~112 us. The number of readings averaged per channel
// is picked from the rate so the 5 channels use at most half of each period
// (16 at 25-50 Hz, 7 at 100 Hz, 3 at 200 Hz).
static const int MAX_ADC_SAMPLES = 16;

// I2C timeout. Without it, a loose SDA/SCL wire can freeze Wire forever and
// the whole data stream stops. 3000 us is far longer than a normal read.
static const unsigned long I2C_TIMEOUT_US = 3000;

static const uint8_t FRAME_START = 0xAA;
static const uint8_t FRAME_LEN   = 30;

AlashMPU mpu;
bool imuOk = false;

// -----------------------------------------------------------------------------
// Timer state (written by the ISR)
// -----------------------------------------------------------------------------
volatile uint16_t isrSeq     = 0;
volatile uint32_t isrTimeUs  = 0;
volatile bool     sampleDue  = false;

uint16_t sampleRateHz = DEFAULT_RATE_HZ;
int      adcSamples   = MAX_ADC_SAMPLES;
bool     binaryMode   = false;

char cmdBuf[32];
uint8_t cmdLen = 0;

// Floating-input check state
static const int   ANALOG_PINS[5]       = {A0, A1, A2, A3, A4};
static const int   FLOAT_THRESHOLD_ADC  = 1000;
uint8_t       floatMask      = 0;     // confirmed floating channels
uint8_t       floatSuspect   = 0;     // first positive probe, awaiting confirm
uint8_t       probeChannel   = 0;
uint16_t      probeCountdown = 0;
uint8_t       lastSentMask   = 0xFF;
unsigned long lastFloatSent  = 0;

// -----------------------------------------------------------------------------
// Timer1 compare-match interrupt: the sample clock
// -----------------------------------------------------------------------------
ISR(TIMER1_COMPA_vect) {
  isrSeq++;              // counts every tick, sent or not
  isrTimeUs = micros();
  sampleDue = true;
}

// Timer1 in CTC mode, prescaler 64: 16 MHz / 64 = 250 kHz (4 us per count).
// OCR1A = 250000 / rate - 1   (25 Hz -> 9999, 200 Hz -> 1249)
void setRate(uint16_t hz) {
  if (hz < 10)  hz = 10;
  if (hz > 500) hz = 500;
  noInterrupts();
  TCCR1A = 0;
  TCCR1B = 0;
  TCNT1  = 0;
  OCR1A  = (uint16_t)(250000UL / hz - 1);
  TCCR1B = _BV(WGM12) | _BV(CS11) | _BV(CS10);   // CTC, clk/64
  TIMSK1 = _BV(OCIE1A);
  interrupts();
  sampleRateHz = hz;

  long budgetUs = 500000L / hz;                  // half the period
  long n = budgetUs / (5L * 112L) - 1;
  adcSamples = (int)constrain(n, 1L, (long)MAX_ADC_SAMPLES);
}

// -----------------------------------------------------------------------------
// CRC-8, polynomial 0x07 (same code in acquisition/serial_reader.py)
// -----------------------------------------------------------------------------
uint8_t crc8(const uint8_t *data, size_t len) {
  uint8_t crc = 0;
  while (len--) {
    crc ^= *data++;
    for (uint8_t i = 0; i < 8; i++) {
      crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x07) : (uint8_t)(crc << 1);
    }
  }
  return crc;
}

// -----------------------------------------------------------------------------
// Setup
// -----------------------------------------------------------------------------
void setup() {
  Serial.begin(SERIAL_BAUD);
  delay(500);

  Wire.begin();
  setI2cTimeout();

  imuOk = mpu.begin();
  setI2cTimeout();   // again, in case the library re-ran Wire.begin()

  if (imuOk) {
    // Keep the glove completely still during setup.
    mpu.calibrate();
  } else {
    // Do NOT halt: the flex and pressure sensors still work without the IMU.
    // Check SDA (pin 20), SCL (pin 21), VCC and GND.
    Serial.println("ERROR:IMU_INIT_FAILED");
  }

  // Probe every analog pin now (twice), so the very first FLOAT report is
  // already right and a floating pin is muted from the first packet.
  for (uint8_t ch = 0; ch < 5; ch++) {
    if (pullupReading(ANALOG_PINS[ch]) >= FLOAT_THRESHOLD_ADC &&
        pullupReading(ANALOG_PINS[ch]) >= FLOAT_THRESHOLD_ADC) {
      floatMask |= 1 << ch;
    }
  }

  Serial.println("READY");
  setRate(DEFAULT_RATE_HZ);
}

// -----------------------------------------------------------------------------
// Main loop: handle PC commands, take a sample whenever the timer says so
// -----------------------------------------------------------------------------
void loop() {
  handleCommands();

  if (sampleDue) {
    noInterrupts();
    uint16_t seq = isrSeq;
    uint32_t t   = isrTimeUs;
    sampleDue    = false;
    interrupts();
    sendPacket(seq, t);
  }
}

void setI2cTimeout() {
  Wire.setWireTimeout(I2C_TIMEOUT_US, true);
}

// -----------------------------------------------------------------------------
// Commands
// -----------------------------------------------------------------------------
void handleCommands() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      if (cmdLen > 0) {
        cmdBuf[cmdLen] = '\0';
        runCommand(cmdBuf);
        cmdLen = 0;
      }
    } else if (cmdLen < sizeof(cmdBuf) - 1) {
      cmdBuf[cmdLen++] = c;
    }
  }
}

void runCommand(const char *cmd) {
  if (strncmp(cmd, "RATE ", 5) == 0) {
    setRate((uint16_t)atoi(cmd + 5));
    Serial.print("OK RATE ");
    Serial.println(sampleRateHz);
  } else if (strcmp(cmd, "MODE BIN") == 0) {
    binaryMode = true;
    Serial.println("OK MODE BIN");
  } else if (strcmp(cmd, "MODE CSV") == 0) {
    binaryMode = false;
    Serial.println("OK MODE CSV");
  } else {
    Serial.print("ERROR:UNKNOWN_COMMAND ");
    Serial.println(cmd);
  }
}

// -----------------------------------------------------------------------------
// readAnalog
// The ADC has one sampling capacitor shared by all pins. With 34 kOhm flex
// dividers the first reading after switching pins can still hold some of the
// previous pin's voltage. Discard it, then average adcSamples readings.
// -----------------------------------------------------------------------------
int readAnalog(int pin) {
  analogRead(pin);
  long sum = 0;
  for (int i = 0; i < adcSamples; i++) {
    sum += analogRead(pin);
  }
  return (int)((sum + adcSamples / 2) / adcSamples);
}

// -----------------------------------------------------------------------------
// probeFloating: test one channel per call, spread so every channel is tested
// about once a second. Called right after the channel was read, so the tiny
// charge the pull-up adds to a wired pin's 0.1 uF capacitor (~16 counts,
// decaying with tau ~1.4 ms) is gone long before its next reading.
// A channel is reported floating (or wired again) after 2 probes that agree.
// -----------------------------------------------------------------------------
int pullupReading(int pin) {
  pinMode(pin, INPUT_PULLUP);
  delayMicroseconds(20);
  int v = analogRead(pin);
  pinMode(pin, INPUT);
  return v;
}

void probeFloating() {
  uint16_t every = sampleRateHz / 5;          // 5 channels per second
  if (every == 0) every = 1;
  if (++probeCountdown >= every) {
    probeCountdown = 0;
    uint8_t ch  = probeChannel;
    uint8_t bit = 1 << ch;
    bool floating = pullupReading(ANALOG_PINS[ch]) >= FLOAT_THRESHOLD_ADC;
    bool current  = floatMask & bit;
    if (floating != current) {
      if (floatSuspect & bit) {               // second probe agrees: switch
        floatMask ^= bit;
        floatSuspect &= ~bit;
      } else {
        floatSuspect |= bit;
      }
    } else {
      floatSuspect &= ~bit;
    }
    probeChannel = (probeChannel + 1) % 5;
  }

  unsigned long now = millis();
  if (floatMask != lastSentMask || now - lastFloatSent >= 2000) {
    Serial.print("FLOAT ");
    Serial.println(floatMask);
    lastSentMask  = floatMask;
    lastFloatSent = now;
  }
}

static void put16(uint8_t *p, uint16_t v) { p[0] = v & 0xFF; p[1] = v >> 8; }
static void put32(uint8_t *p, uint32_t v) {
  p[0] = v & 0xFF; p[1] = (v >> 8) & 0xFF; p[2] = (v >> 16) & 0xFF; p[3] = v >> 24;
}
static int16_t scale16(float v, float k) {
  float s = v * k;
  if (s > 32767.0f)  s = 32767.0f;
  if (s < -32768.0f) s = -32768.0f;
  return (int16_t)(s >= 0 ? s + 0.5f : s - 0.5f);
}

// -----------------------------------------------------------------------------
// sendPacket: read all sensors and send one packet (CSV or binary)
// -----------------------------------------------------------------------------
void sendPacket(uint16_t seq, uint32_t tUs) {
  int adc[5];
  adc[0] = readAnalog(PIN_PRESSURE);
  adc[1] = readAnalog(PIN_FLEX1);
  adc[2] = readAnalog(PIN_FLEX2);
  adc[3] = readAnalog(PIN_FLEX3);
  adc[4] = readAnalog(PIN_FLEX4);

  float imu[6] = {0, 0, 0, 0, 0, 0};
  if (imuOk) {
    imu[0] = mpu.accelX();  imu[1] = mpu.accelY();  imu[2] = mpu.accelZ();
    imu[3] = mpu.gyroX();   imu[4] = mpu.gyroY();   imu[5] = mpu.gyroZ();
  }

  if (Wire.getWireTimeoutFlag()) {
    Wire.clearWireTimeoutFlag();
    Serial.println("ERROR:IMU_I2C_TIMEOUT");
  }

  probeFloating();

  if (binaryMode) {
    uint8_t f[FRAME_LEN];
    f[0] = FRAME_START;
    put16(f + 1, seq);
    put32(f + 3, tUs);
    for (int i = 0; i < 5; i++) put16(f + 7 + 2 * i, (uint16_t)adc[i]);
    for (int i = 0; i < 3; i++) put16(f + 17 + 2 * i, (uint16_t)scale16(imu[i], 1000.0f));
    for (int i = 0; i < 3; i++) put16(f + 23 + 2 * i, (uint16_t)scale16(imu[3 + i], 10.0f));
    f[29] = crc8(f + 1, 28);
    Serial.write(f, FRAME_LEN);
    return;
  }

  // CSV: build the whole line first so the CRC covers exactly what is sent.
  char line[128];
  char num[16];
  snprintf(line, sizeof(line), "%u,%lu,%d,%d,%d,%d,%d",
           seq, (unsigned long)tUs, adc[0], adc[1], adc[2], adc[3], adc[4]);
  for (int i = 0; i < 6; i++) {
    dtostrf(imu[i], 1, 4, num);
    strncat(line, ",", sizeof(line) - strlen(line) - 1);
    strncat(line, num, sizeof(line) - strlen(line) - 1);
  }
  uint8_t crc = crc8((const uint8_t *)line, strlen(line));
  Serial.print(line);
  Serial.print(',');
  Serial.println(crc);
}
