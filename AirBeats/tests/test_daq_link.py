# DAQ link regression tests — run with: python tests/test_daq_link.py
import math
import os
import struct
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))

from acquisition.link_stats import LinkStats, seq_gap
from acquisition.serial_reader import FRAME_START, SerialReader, crc8

_FRAME_FMT = "<HI5H6h"


class FakeSerial:
    """In-memory fake pyserial object for hardware-free SerialReader tests."""

    def __init__(self, data: bytes = b""):
        self._data = bytearray(data)
        self.is_open = True

    def feed(self, data: bytes):
        self._data.extend(data)

    @property
    def in_waiting(self) -> int:
        return len(self._data)

    def read(self, size: int = 1) -> bytes:
        if not self._data:
            return b""
        n = min(size, len(self._data))
        out = bytes(self._data[:n])
        del self._data[:n]
        return out

    def readline(self) -> bytes:
        if not self._data:
            return b""
        idx = self._data.find(b"\n")
        if idx == -1:
            out = bytes(self._data)
            self._data.clear()
            return out
        out = bytes(self._data[:idx + 1])
        del self._data[:idx + 1]
        return out


def make_reader(data: bytes = b"", protocol: str = "csv") -> SerialReader:
    reader = SerialReader(port="FAKE", baud=115200, protocol=protocol)
    reader._serial = FakeSerial(data)
    reader._connected = True
    return reader


def make_csv_v2(seq, t_us, pressure, flex, accel, gyro) -> bytes:
    fields = [
        str(seq),
        str(t_us),
        str(pressure),
        *[str(f) for f in flex],
        *[str(a) for a in accel],
        *[str(g) for g in gyro],
    ]
    body = ",".join(fields)
    c = crc8(body.encode("ascii"))
    return f"{body},{c}\r\n".encode("ascii")


def make_binary_frame(seq, t_us, pressure, flex, accel_mg, gyro_ddeg) -> bytes:
    payload = struct.pack(
        _FRAME_FMT,
        seq,
        t_us,
        pressure,
        flex[0],
        flex[1],
        flex[2],
        flex[3],
        accel_mg[0],
        accel_mg[1],
        accel_mg[2],
        gyro_ddeg[0],
        gyro_ddeg[1],
        gyro_ddeg[2],
    )
    return bytes([FRAME_START]) + payload + bytes([crc8(payload)])


print("=" * 60)
print("DAQ Link Regression Tests")
print("=" * 60)

# =============================================================================
# Test 1: CRC-8 known values
# =============================================================================
print()
assert crc8(b"") == 0x00, f"crc8(b'') should be 0x00, got {crc8(b''):#x}"
# Standard CRC-8 (poly 0x07, init 0x00, no reflect) check value for "123456789"
assert crc8(b"123456789") == 0xF4, (
    f"crc8(b'123456789') should be 0xF4, got {crc8(b'123456789'):#x}"
)
print("  PASS: crc8 matches known test vectors")

# =============================================================================
# Test 2: CSV v2 valid line parsing
# =============================================================================
print()
csv_line = make_csv_v2(
    seq=42,
    t_us=1234567,
    pressure=512,
    flex=[100, 200, 300, 400],
    accel=[0.01, -0.02, 0.98],
    gyro=[1.5, -2.5, 3.0],
)
assert len(csv_line.decode("ascii").strip().split(",")) == 14
reader = make_reader(csv_line, protocol="csv")
pkt = reader.read_packet()
assert pkt is not None, "Valid CSV v2 line should parse"
assert pkt["seq"] == 42, f"Expected seq=42, got {pkt['seq']}"
assert pkt["timestamp_us"] == 1234567, f"Expected t_us=1234567, got {pkt['timestamp_us']}"
assert pkt["timestamp_ms"] == 1234, f"Expected t_ms=1234, got {pkt['timestamp_ms']}"
assert pkt["pressure"] == 512, f"Expected pressure=512, got {pkt['pressure']}"
assert pkt["flex"] == [100, 200, 300, 400], f"Unexpected flex: {pkt['flex']}"
assert pkt["accelerometer"] == [0.01, -0.02, 0.98]
assert pkt["gyroscope"] == [1.5, -2.5, 3.0]
assert reader.stats.corrupted_total == 0
print("  PASS: CSV v2 valid line parses seq, timestamp_us, flex, and IMU")

# =============================================================================
# Test 3: CSV v2 single-digit corruption rejected and counted
# =============================================================================
print()
bad_csv = csv_line.replace(b"512", b"513", 1)
assert bad_csv != csv_line
reader = make_reader(bad_csv, protocol="csv")
pkt = reader.read_packet()
assert pkt is None, "Corrupted CSV v2 line should return None"
assert reader.stats.corrupted_total == 1, (
    f"Expected corrupted_total=1, got {reader.stats.corrupted_total}"
)
print("  PASS: CSV v2 line with one digit changed rejected and counted corrupted")

# =============================================================================
# Test 4: Legacy 12-field CSV line parses with seq=None
# =============================================================================
print()
legacy_line = b"2500,300,111,222,333,444,0.0,0.1,1.0,5.0,-6.0,7.0\r\n"
assert len(legacy_line.decode("ascii").strip().split(",")) == 12
reader = make_reader(legacy_line, protocol="csv")
pkt = reader.read_packet()
assert pkt is not None, "Legacy 12-field line should parse"
assert pkt["seq"] is None, f"Legacy packet seq should be None, got {pkt['seq']}"
assert pkt["timestamp_us"] == 2500000, f"Expected t_us=2500000, got {pkt['timestamp_us']}"
assert pkt["timestamp_ms"] == 2500
assert pkt["pressure"] == 300
assert pkt["flex"] == [111, 222, 333, 444]
assert reader.legacy_firmware is True
assert reader.stats.corrupted_total == 0
print("  PASS: Legacy 12-field CSV line parses with seq=None")

# =============================================================================
# Test 5: Text lines READY / OK / ERROR return None and are not corrupted
# =============================================================================
print()
text_stream = b"READY\r\nOK RATE 100\r\nERROR BAD CMD\r\n"
reader = make_reader(text_stream, protocol="csv")
for expected_label in ("READY", "OK", "ERROR"):
    pkt = reader.read_packet()
    assert pkt is None, f"{expected_label} line should return None"
assert reader.stats.corrupted_total == 0, (
    f"Text lines must not count as corrupted, got {reader.stats.corrupted_total}"
)
print("  PASS: READY/OK/ERROR return None and are not counted corrupted")

# =============================================================================
# Test 6: Binary frame decoding (accel milli-g, gyro 0.1 deg/s)
# =============================================================================
print()
f1 = make_binary_frame(
    seq=7,
    t_us=50000,
    pressure=600,
    flex=[101, 202, 303, 404],
    accel_mg=[1000, -250, 500],
    gyro_ddeg=[125, -45, 0],
)
assert len(f1) == 30
reader = make_reader(f1, protocol="binary")
pkt = reader.read_packet()
assert pkt is not None, "Valid binary frame should decode"
assert pkt["seq"] == 7
assert pkt["timestamp_us"] == 50000
assert pkt["timestamp_ms"] == 50
assert pkt["pressure"] == 600
assert pkt["flex"] == [101, 202, 303, 404]
assert math.isclose(pkt["accelerometer"][0], 1.0, abs_tol=1e-9)
assert math.isclose(pkt["accelerometer"][1], -0.25, abs_tol=1e-9)
assert math.isclose(pkt["accelerometer"][2], 0.5, abs_tol=1e-9)
assert math.isclose(pkt["gyroscope"][0], 12.5, abs_tol=1e-9)
assert math.isclose(pkt["gyroscope"][1], -4.5, abs_tol=1e-9)
assert math.isclose(pkt["gyroscope"][2], 0.0, abs_tol=1e-9)
assert reader.stats.corrupted_total == 0
print("  PASS: Binary frame decodes with milli-g accel and 0.1 deg/s gyro")

# =============================================================================
# Test 7: Binary text message between frames
# =============================================================================
print()
f2 = make_binary_frame(
    seq=8,
    t_us=70000,
    pressure=610,
    flex=[110, 210, 310, 410],
    accel_mg=[0, 0, 1000],
    gyro_ddeg=[10, 20, -30],
)
reader = make_reader(f1 + b"OK MODE BIN\r\n" + f2, protocol="binary")
p1 = reader.read_packet()
p2 = reader.read_packet()
assert p1 is not None and p1["seq"] == 7, f"Expected first frame seq=7, got {p1}"
assert p2 is not None and p2["seq"] == 8, f"Expected second frame seq=8, got {p2}"
assert reader.stats.corrupted_total == 0, (
    f"Text line between binary frames must not count as corrupted, got {reader.stats.corrupted_total}"
)
print("  PASS: Text line 'OK MODE BIN' between binary frames is skipped cleanly")

# =============================================================================
# Test 8: Binary corrupted payload byte counted and next frame still found
# =============================================================================
print()
bad_bin = bytearray(
    make_binary_frame(
        seq=9,
        t_us=90000,
        pressure=123,
        flex=[10, 20, 30, 40],
        accel_mg=[10, 20, 30],
        gyro_ddeg=[1, 2, 3],
    )
)
bad_bin[5] ^= 0x01  # flip a single bit in the payload
assert FRAME_START not in bad_bin[1:], "Test frame should not contain stray 0xAA bytes"
good_after = make_binary_frame(
    seq=10,
    t_us=110000,
    pressure=456,
    flex=[50, 60, 70, 80],
    accel_mg=[0, 0, 1000],
    gyro_ddeg=[0, 0, 0],
)
reader = make_reader(bytes(bad_bin) + good_after, protocol="binary")
pkt = reader.read_packet()
assert pkt is not None and pkt["seq"] == 10, f"Expected recovery to seq=10, got {pkt}"
assert reader.stats.corrupted_total == 1, (
    f"Expected corrupted_total=1, got {reader.stats.corrupted_total}"
)
print("  PASS: Binary frame with flipped payload byte is counted corrupted and resyncs")

# =============================================================================
# Test 9: Binary frame with ADC > 1023 rejected and counted corrupted
# =============================================================================
print()
adc_bad_frame = make_binary_frame(
    seq=11,
    t_us=130000,
    pressure=500,
    flex=[1024, 200, 300, 400],
    accel_mg=[0, 0, 1000],
    gyro_ddeg=[0, 0, 0],
)
reader = make_reader(adc_bad_frame, protocol="binary")
pkt = reader.read_packet()
assert pkt is None, "Binary frame with flex ADC > 1023 should be rejected"
assert reader.stats.corrupted_total == 1, (
    f"Expected corrupted_total=1 for ADC > 1023, got {reader.stats.corrupted_total}"
)
print("  PASS: Binary frame with ADC > 1023 is rejected and counted corrupted")

# =============================================================================
# Test 10: LinkStats — seq gaps, corrupt inside gap, 16-bit wrap
# =============================================================================
print()
stats = LinkStats(window_s=10.0)
stats.on_packet(10, 0, host_time=1.0)
stats.on_packet(13, 60000, host_time=1.06)  # seq 11 and 12 missing -> 2 lost
assert stats.lost_total == 2, f"Expected lost_total=2, got {stats.lost_total}"
assert stats.corrupted_total == 0

# Corrupt packet inside a gap of 1 (seq 13 -> corrupt -> seq 15) must NOT count lost
stats.on_corrupt(host_time=1.08)
stats.on_packet(15, 100000, host_time=1.10)
assert stats.corrupted_total == 1, f"Expected corrupted_total=1, got {stats.corrupted_total}"
assert stats.lost_total == 2, (
    f"Corrupted packet inside gap must not also be counted lost (expected 2, got {stats.lost_total})"
)

# 1 corrupted + 1 truly missing inside gap (seq 15 -> corrupt -> seq 18) -> +1 lost
stats.on_corrupt(host_time=1.12)
stats.on_packet(18, 160000, host_time=1.16)
assert stats.corrupted_total == 2
assert stats.lost_total == 3, f"Expected lost_total=3, got {stats.lost_total}"
print("  PASS: LinkStats counts seq gaps and subtracts pending corrupt packets")

# 16-bit seq wrap (65535 -> 0) is consecutive
assert seq_gap(65535, 0) == 1
stats = LinkStats(window_s=10.0)
stats.on_packet(65534, 0, host_time=1.0)
stats.on_packet(65535, 20000, host_time=1.02)
stats.on_packet(0, 40000, host_time=1.04)
stats.on_packet(1, 60000, host_time=1.06)
assert stats.lost_total == 0, f"Expected 0 lost across 16-bit wrap, got {stats.lost_total}"
snap = stats.snapshot()
assert math.isclose(snap["jitter_ms"], 0.0, abs_tol=1e-9), (
    f"Periodic timestamps should have jitter 0, got {snap['jitter_ms']}"
)
assert math.isclose(snap["rate_hz"], 1e6 / 20000.0, rel_tol=1e-9), (
    f"Expected rate_hz=50.0, got {snap['rate_hz']}"
)
print("  PASS: 16-bit seq wrap is consecutive, jitter=0, rate_hz matches 1e6/interval_us")

# Non-periodic timestamps -> jitter > 0
stats = LinkStats(window_s=10.0)
t_us_list = [0, 10000, 25000, 32000, 50000]
for i, t_us in enumerate(t_us_list):
    stats.on_packet(i, t_us, host_time=1.0 + t_us / 1e6)
snap = stats.snapshot()
assert snap["jitter_ms"] > 0.0, f"Expected jitter_ms > 0, got {snap['jitter_ms']}"
mean_interval_us = (t_us_list[-1] - t_us_list[0]) / (len(t_us_list) - 1)
assert math.isclose(snap["rate_hz"], 1e6 / mean_interval_us, rel_tol=1e-9), (
    f"Expected rate_hz={1e6 / mean_interval_us}, got {snap['rate_hz']}"
)
print("  PASS: Non-periodic timestamps give jitter > 0 and accurate rate_hz")

print()
print("=" * 60)
print("All DAQ link tests passed.")
print("=" * 60)
