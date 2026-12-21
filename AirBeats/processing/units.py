# =============================================================================
# AirBeats — Physical units
# processing/units.py
#
# Every analog channel is a voltage divider: the sensor (flex or FSR) sits
# between VCC and the pin, a fixed resistor R_fixed goes from the pin to GND.
#
#   ADC -> voltage :  V = ADC * VREF / 1023
#   divider        :  V = VCC * R_fixed / (R_sensor + R_fixed)
#   -> resistance  :  R_sensor = R_fixed * (VCC - V) / V
#
# V -> 0 means R_sensor -> infinity (open circuit / FSR not pressed); that is
# returned as math.inf.
# =============================================================================

import math

import config


def adc_to_volts(adc: float) -> float:
    return adc * config.ADC_VREF_V / config.ADC_MAX


def divider_resistance(volts: float, r_fixed: float) -> float:
    if volts <= 0.0:
        return math.inf
    return r_fixed * (config.ADC_VREF_V - volts) / volts


def analog_units(pressure_adc: int, flex_adc: list) -> tuple:
    """([V pressure, V flex1..4], [ohm pressure, ohm flex1..4])"""
    adc = [pressure_adc] + list(flex_adc)
    volts = [adc_to_volts(a) for a in adc]
    r_fixed = [config.PRESSURE_R_FIXED_OHM] + [config.FLEX_R_FIXED_OHM] * len(flex_adc)
    ohms = [divider_resistance(v, r) for v, r in zip(volts, r_fixed)]
    return volts, ohms


def format_ohms(ohms: float) -> str:
    if math.isinf(ohms):
        return "open"
    if ohms >= 1e6:
        return f"{ohms / 1e6:.2f} MΩ"
    if ohms >= 1e3:
        return f"{ohms / 1e3:.1f} kΩ"
    return f"{ohms:.0f} Ω"
