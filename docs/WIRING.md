# AirBeats wiring

![Wiring schematic](wiring_schematic.png)

Board: **Arduino Mega 2560**, connected to the PC over USB (115200 baud).
The pins match `Arduino/AirBeats_DAQ/AirBeats_DAQ.ino`.

## Analog sensors (voltage dividers)

Each sensor is wired the same way: **sensor between +5V and the analog pin, a resistor from that pin to GND, and a 0.1 µF capacitor from that pin to GND.**

| Mega pin | Sensor | Resistor to GND | Capacitor to GND | Plays (Für Elise notes) |
|---|---|---|---|---|
| A0 | Pressure (FSR) | 10 kΩ | 0.1 µF | loudness (note velocity) |
| A1 | Flex 1 | 34 kΩ | 0.1 µF | E5 |
| A2 | Flex 2 | 34 kΩ | 0.1 µF | D#5 |
| A3 | Flex 3 | 34 kΩ | 0.1 µF | B4 |
| A4 | Flex 4 | 34 kΩ | 0.1 µF | A4 |

```
+5V ──[ flex / FSR ]──┬──────┬── Ax
                      │      │
                    [34k]  [0.1µF]     (10k for the FSR on A0)
                      │      │
                     GND    GND
```

Put each capacitor close to its Mega pin, between that pin and GND. Use ceramic capacitors (marked `104`); they have no polarity.

## IMU (MPU-6050 / GY-521, I2C address 0x68)

| MPU-6050 | Mega |
|---|---|
| VCC | 5V (the GY-521 board has its own 3.3 V regulator) |
| GND | GND |
| SDA | pin 20 (SDA) |
| SCL | pin 21 (SCL) |
| AD0 | GND or leave open (address 0x68) |
| INT | not connected |

On the Mega, I2C is on pins 20/21, **not** A4/A5, so A4 is free for Flex 4.

## Notes

- All +5V and GND symbols are the same net. Use one 5V rail and one GND rail on the breadboard.
- **Why 34 kΩ on the flex sensors:** with the old 10 kΩ resistors, a ~25 kΩ flex sensor read about 290 ADC when straight and moved only 10–40 counts when bent, which is close to the noise. A larger resistor, closer to the sensor's resistance, gives a much larger swing: about 585 ADC when straight, dropping by roughly 100–300 counts when fully bent (depending on the sensor).
- **Why the capacitors:** each 0.1 µF capacitor smooths electrical noise on its pin (time constant 34 kΩ × 0.1 µF ≈ 3.4 ms, far shorter than the 20 ms between samples, so it adds no noticeable delay). It also gives the Arduino's ADC a steady charge to sample from. That matters with 34 kΩ, because the ADC is designed for sources of 10 kΩ or less.
- **Recalibrate after rewiring.** The readings are completely different now, so press `c` in the app and calibrate all four fingers. Until you do, the old calibration makes every finger read as straight, so nothing plays. Calibration handles any resistor value and either wiring direction.
- Keep the glove still for the first second after power-up: the firmware calibrates the IMU then.

## Checking the wiring

Half a second after connecting, the app prints `[Wiring] OK` or a list of problems (also shown by the `d` command). With the hand at rest:

| Message | What to check |
|---|---|
| Flex*N* reads ~0 | The sensor's wire to +5V or to its pin is loose. |
| Flex*N* reads ~1023 | The 34 kΩ resistor from the pin to GND is loose or missing, or the sensor is shorted. |
| Flex*N* reads X, calibration expects Y–Z | The wiring changed. Press `c` and recalibrate. |
| Pressure (A0) reads ~1023 | The FSR is shorted, or the 10 kΩ resistor from A0 to GND is missing. |
| IMU sends all zeros / `ERROR:IMU_INIT_FAILED` | SDA → pin 20, SCL → pin 21, VCC, GND. The flex and pressure sensors keep working without the IMU. |
| `ERROR:IMU_I2C_TIMEOUT` (now and then) | A loose or long SDA/SCL wire. The firmware recovers by itself, but fix the wire. |

If the USB cable is pulled or the board resets (for example after a short on the 5V rail), the app stops all notes and reconnects by itself every 2 s.

Firmware needs Arduino AVR core 1.8.3 or newer (Boards Manager) for the I2C timeout.
