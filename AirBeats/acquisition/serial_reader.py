# =============================================================================
# AirBeats — Serial Reader
# acquisition/serial_reader.py
#
# Responsibilities:
#   - Open and maintain a serial connection to the Arduino
#   - Read one line at a time from the serial port
#   - Parse the CSV packet into a structured Python dictionary
#   - Validate the packet (correct field count, numeric values)
#   - Return None for malformed or incomplete packets instead of crashing
#   - Report connection errors without killing the application
#
# Packet formats (see Arduino/AirBeats_DAQ/AirBeats_DAQ.ino):
#   CSV v2  (14 fields): seq,t_us,pressure,flex1..4,ax,ay,az,gx,gy,gz,crc
#   Binary  (30 bytes) : 0xAA, seq, t_us, 5 x ADC, 6 x IMU, CRC-8
#   Legacy  (12 fields): timestamp_ms,pressure,flex1..4,ax,ay,az,gx,gy,gz
#                        (old firmware: no sequence number, no CRC)
#
# Commands to the Arduino: set_rate(hz) -> "RATE hz", set_protocol() ->
# "MODE CSV" / "MODE BIN". Both are sent again after every (re)connect,
# because opening the port resets the board.
#
# Returned dictionary:
#   {
#       "seq"           : int or None,
#       "timestamp_us"  : int (board micros(); legacy: ms * 1000),
#       "timestamp_ms"  : int,
#       "pressure"      : int,
#       "flex"          : [int, int, int, int],
#       "accelerometer" : [float, float, float],
#       "gyroscope"     : [float, float, float],
#   }
# =============================================================================

import struct
import time

import serial
import serial.tools.list_ports

# Config is imported from the project-level config.py.
# Because serial_reader.py lives in a sub-package (acquisition/), Python needs
# the parent package on sys.path. main.py handles that by running from the
# AirBeats/ directory, which makes "import config" work everywhere.
import config
from acquisition.link_stats import LinkStats

# Field counts of the two text formats
_EXPECTED_FIELDS = 12          # legacy firmware
_CSV_V2_FIELDS   = 14          # seq + t_us + 11 values + crc

FRAME_START = 0xAA
FRAME_LEN   = 30
_FRAME_FMT  = "<HI5H6h"        # seq, t_us, 5 ADC, 6 IMU  (28 bytes)


def crc8(data: bytes) -> int:
    """CRC-8, polynomial 0x07, init 0 (same as the firmware)."""
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def list_ports() -> list:
    """[(device, description), ...] of the serial ports on this PC."""
    return [(p.device, p.description) for p in serial.tools.list_ports.comports()]


class SerialReader:
    """
    Wraps a pyserial connection to the Arduino and parses incoming packets.

    Usage:
        reader = SerialReader()
        reader.connect()
        while True:
            packet = reader.read_packet()
            if packet is not None:
                # use packet
    """

    def __init__(self, port: str = None, baud: int = None,
                 rate_hz: int = None, protocol: str = None):
        """
        Parameters
        ----------
        port : str, optional
            Serial port string, e.g. "COM4". Defaults to config.SERIAL_PORT.
        baud : int, optional
            Baud rate. Defaults to config.SERIAL_BAUD.
        """
        self.port    = port or config.SERIAL_PORT
        self.baud    = baud or config.SERIAL_BAUD
        self.rate_hz  = int(rate_hz or config.SAMPLE_RATE_HZ)
        self.protocol = protocol or config.SERIAL_PROTOCOL   # "csv" / "binary"
        self.stats    = LinkStats(config.LINK_STATS_WINDOW_S)
        self.bytes_received = 0
        self.legacy_firmware = False   # True once a 12-field line is seen
        # Floating (nothing connected) channels reported by the firmware's
        # pull-up probe: [pressure, flex1..4], None until the first report.
        self.fw_floating = None
        self._buf = bytearray()
        self._serial = None          # serial.Serial instance, set in connect()
        self._connected = False

        self.packets_received  = 0

    # -------------------------------------------------------------------------
    # Connection management
    # -------------------------------------------------------------------------

    def connect(self) -> bool:
        """
        Open the serial port and wait for the Arduino READY message.

        Returns True if the connection succeeded, False otherwise.
        """
        # Close a previous (dead) handle before reopening, e.g. on reconnect.
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None
        try:
            self._serial = serial.Serial(
                port=self.port,
                baudrate=self.baud,
                timeout=config.SERIAL_TIMEOUT_S,
            )
            print(f"[SerialReader] Connected to {self.port} at {self.baud} baud.")

            # Wait for the "READY" line the firmware sends after calibration.
            # This prevents us from parsing partial lines that arrive before
            # the Arduino has fully started.
            print("[SerialReader] Waiting for Arduino READY signal...")
            self._wait_for_ready()

            # Drop anything still buffered from before READY (partial lines,
            # boot noise) so the first packet we parse is a whole, fresh one.
            self._serial.reset_input_buffer()
            self._buf.clear()

            self._connected = True
            self.stats.reset()
            self.fw_floating = None
            # The board starts at 50 Hz CSV after every reset: tell it ours.
            self.send_command("MODE BIN" if self.protocol == "binary" else "MODE CSV")
            self.send_command(f"RATE {self.rate_hz}")
            return True

        except (serial.SerialException, OSError) as e:
            print(f"[SerialReader] ERROR: Could not open {self.port}: {e}")
            self._list_available_ports()
            return False

    def disconnect(self):
        """Close the serial port cleanly."""
        if self._serial and self._serial.is_open:
            self._serial.close()
            self._connected = False
            print("[SerialReader] Disconnected.")

    def send_command(self, cmd: str) -> bool:
        """Send one text command line to the Arduino (two-way link)."""
        if self._serial is None or not self._serial.is_open:
            return False
        try:
            self._serial.write((cmd.strip() + "\n").encode("ascii"))
            print(f"[SerialReader] -> {cmd}")
            return True
        except (serial.SerialException, OSError) as e:
            print(f"[SerialReader] Could not send '{cmd}': {e}")
            return False

    def set_rate(self, hz: int):
        self.rate_hz = int(hz)
        self.send_command(f"RATE {self.rate_hz}")
        self.stats.reset()

    def set_protocol(self, protocol: str):
        self.protocol = protocol
        self._buf.clear()
        self.send_command("MODE BIN" if protocol == "binary" else "MODE CSV")
        self.stats.reset()

    @property
    def packets_malformed(self) -> int:
        """Corrupted packets (CRC / format errors). Kept for old callers."""
        return self.stats.corrupted_total

    @property
    def is_connected(self) -> bool:
        return self._connected and self._serial is not None and self._serial.is_open

    # -------------------------------------------------------------------------
    # Packet reading
    # -------------------------------------------------------------------------

    def read_packet(self) -> dict | None:
        """
        Read one line from the serial port and parse it.

        Returns a packet dictionary on success, None on failure.
        Never raises an exception — errors are logged and None is returned
        so the calling loop can continue without crashing.
        """
        if not self.is_connected:
            return None

        try:
            if self.protocol == "binary":
                return self._read_binary()
            raw_line = self._serial.readline()
        except (serial.SerialException, OSError) as e:
            # USB cable pulled, or the board reset/browned out. The
            # acquisition thread sees is_connected == False and reconnects.
            print(f"[SerialReader] Serial read error: {e}")
            self._connected = False
            return None

        if not raw_line:
            return None          # timeout, no data within SERIAL_TIMEOUT_S
        self.bytes_received += len(raw_line)

        line = raw_line.decode("utf-8", errors="replace").strip()
        if self._is_text_message(line):
            return None
        return self._parse_line(line)

    def _is_text_message(self, line: str) -> bool:
        """READY / OK / FLOAT / ERROR / blank lines are messages, not data."""
        if line.startswith("FLOAT"):
            try:
                mask = int(line.split()[1])
                self.fw_floating = [bool(mask >> i & 1) for i in range(5)]
            except (IndexError, ValueError):
                pass
            return True
        if not line or line.startswith(("READY", "OK", "ERROR")):
            if line.startswith(("ERROR", "OK")):
                print(f"[SerialReader] Arduino reported: {line}")
            return True
        return False

    def _read_binary(self) -> dict | None:
        """Pull bytes until one valid 30-byte frame is found (or timeout)."""
        buf = self._buf
        while True:
            # Text line in front of the next frame (OK / ERROR messages)?
            if buf and buf[0] != FRAME_START:
                start = buf.find(bytes([FRAME_START]))
                nl = buf.find(b"\n")
                if nl != -1 and (start == -1 or nl < start):
                    self._is_text_message(buf[:nl].decode("ascii", "replace").strip())
                    del buf[:nl + 1]
                    continue
                if start == -1:
                    if len(buf) > 256:      # garbage with no frame start
                        buf.clear()
                else:
                    del buf[:start]
                    continue
            elif len(buf) >= FRAME_LEN:
                frame = bytes(buf[:FRAME_LEN])
                if crc8(frame[1:29]) == frame[29]:
                    del buf[:FRAME_LEN]
                    packet = self._decode_frame(frame)
                    if packet is not None:
                        return packet
                    continue
                self.stats.on_corrupt()
                del buf[:1]                 # resync on the next 0xAA
                continue

            chunk = self._serial.read(max(1, min(self._serial.in_waiting, 4096)))
            if not chunk:
                return None                 # timeout
            self.bytes_received += len(chunk)
            buf.extend(chunk)

    def _decode_frame(self, frame: bytes) -> dict | None:
        seq, t_us, p, f1, f2, f3, f4, ax, ay, az, gx, gy, gz = \
            struct.unpack(_FRAME_FMT, frame[1:29])
        if max(p, f1, f2, f3, f4) > config.ADC_MAX:
            self.stats.on_corrupt()
            return None
        return self._finish(seq, t_us, p, [f1, f2, f3, f4],
                            [ax / 1000.0, ay / 1000.0, az / 1000.0],
                            [gx / 10.0, gy / 10.0, gz / 10.0])

    def _finish(self, seq, t_us, pressure, flex, accel, gyro) -> dict:
        host = time.perf_counter()
        self.stats.on_packet(seq, t_us, host)
        self.packets_received += 1
        return {
            "seq"          : seq,
            "timestamp_us" : t_us,
            "timestamp_ms" : t_us // 1000,
            "host_time"    : host,
            "pressure"     : pressure,
            "flex"         : flex,
            "accelerometer": accel,
            "gyroscope"    : gyro,
            "fw_floating"  : self.fw_floating,
        }

    # -------------------------------------------------------------------------
    # Parsing
    # -------------------------------------------------------------------------

    def _parse_line(self, line: str) -> dict | None:
        """
        Parse one CSV line (v2 with seq + CRC, or legacy 12 fields).
        Returns the packet dict, or None (counted as corrupted).

        An 18-field legacy line is two packets glued at a \r\n boundary; the
        CRC of the v2 format catches that and any other damaged line.
        """
        parts = line.split(',')
        try:
            if len(parts) == _CSV_V2_FIELDS:
                body, crc = line.rsplit(',', 1)
                if crc8(body.encode("ascii", "replace")) != int(crc):
                    return self._corrupt(line, "CRC mismatch")
                seq, t_us = int(parts[0]), int(parts[1])
                values = parts[2:13]
            elif len(parts) == _EXPECTED_FIELDS:
                if not self.legacy_firmware:
                    self.legacy_firmware = True
                    print("[SerialReader] Old firmware (no sequence number / "
                          "CRC). Upload the new AirBeats_DAQ.ino for loss, "
                          "CRC and rate control.")
                seq, t_us = None, int(parts[0]) * 1000
                values = parts[1:12]
            else:
                return self._corrupt(line, f"{len(parts)} fields")

            adc = [int(v) for v in values[0:5]]
            imu = [float(v) for v in values[5:11]]
        except ValueError as e:
            return self._corrupt(line, str(e))

        # A real 10-bit reading is always 0-1023.
        if any(v < config.ADC_MIN or v > config.ADC_MAX for v in adc):
            return self._corrupt(line, "ADC out of range")

        return self._finish(seq, t_us, adc[0], adc[1:5], imu[0:3], imu[3:6])

    def _corrupt(self, line: str, why: str):
        self.stats.on_corrupt()
        n = self.stats.corrupted_total
        if n <= 10 or n % 100 == 0:
            preview = line if len(line) <= 120 else line[:117] + "..."
            print(f"[SerialReader] Corrupted packet #{n} ({why}): '{preview}'")
        return None

    # -------------------------------------------------------------------------
    # Internal helpers
    # -------------------------------------------------------------------------

    def _wait_for_ready(self, max_lines: int = 100):
        """
        Read lines until "READY" is received or max_lines is exhausted.
        This discards any partial data sent before the Arduino was ready.
        """
        for _ in range(max_lines):
            try:
                raw = self._serial.readline()
                line = raw.decode("utf-8", errors="replace").strip()
                print(f"[SerialReader] Arduino says: {line}")
                if line == "READY":
                    print("[SerialReader] Arduino is ready. Starting acquisition.")
                    return
            except Exception:
                return  # If anything goes wrong, just proceed

        print("[SerialReader] Warning: READY not received. Proceeding anyway.")

    @staticmethod
    def _list_available_ports():
        """Print available serial ports to help the user pick the right one."""
        ports = serial.tools.list_ports.comports()
        if ports:
            print("[SerialReader] Available serial ports:")
            for p in ports:
                print(f"  {p.device} — {p.description}")
        else:
            print("[SerialReader] No serial ports detected.")
