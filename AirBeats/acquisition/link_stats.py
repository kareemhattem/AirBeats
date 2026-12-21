# =============================================================================
# AirBeats — Link statistics
# acquisition/link_stats.py
#
# Live packet-loss, corruption, jitter and real sampling-rate measurement.
#
#   lost      : sequence-number gaps (seq jumps from 41 to 44 -> 2 lost),
#               minus packets that did arrive but failed their CRC.
#   corrupted : packets that arrived but failed the CRC / field check.
#   jitter    : standard deviation of the interval between consecutive
#               samples, measured with the Arduino's own timestamps (us).
#   rate      : 1 / mean interval  (the real sampling rate of the board).
#
# Everything is reported over a sliding window (config.LINK_STATS_WINDOW_S)
# and as totals since the last reset.
# =============================================================================

import collections
import time

import numpy as np

SEQ_MOD = 1 << 16       # sequence numbers are 16-bit on the wire
TIME_MOD = 1 << 32      # micros() wraps after 2^32 us (~71 minutes)


def seq_gap(prev: int, cur: int) -> int:
    """Packets advanced from prev to cur (1 = consecutive), wrap-safe."""
    return (cur - prev) % SEQ_MOD


class LinkStats:
    def __init__(self, window_s: float = 2.0):
        self.window_s = window_s
        self.reset()

    def reset(self):
        self.received_total  = 0
        self.lost_total      = 0
        self.corrupted_total = 0
        self._prev_seq  = None
        self._prev_t_us = None
        self._corrupt_pending = 0
        # (host_time, lost, corrupted, interval_ms or None)
        self._events = collections.deque()

    # -------------------------------------------------------------------------
    def on_packet(self, seq, t_us, host_time: float = None):
        host_time = time.perf_counter() if host_time is None else host_time
        lost, interval_ms = 0, None

        if seq is not None and self._prev_seq is not None:
            gap = seq_gap(self._prev_seq, seq)
            if 0 < gap < SEQ_MOD // 2:          # a huge gap = board restarted
                # packets that arrived but were corrupted are not "lost"
                lost = max(0, gap - 1 - self._corrupt_pending)
                if gap == 1 and self._prev_t_us is not None:
                    interval_ms = ((t_us - self._prev_t_us) % TIME_MOD) / 1000.0
        elif seq is None and self._prev_t_us is not None:
            interval_ms = ((t_us - self._prev_t_us) % TIME_MOD) / 1000.0

        self._prev_seq, self._prev_t_us = seq, t_us
        self._corrupt_pending = 0
        self.received_total += 1
        self.lost_total += lost
        self._events.append((host_time, lost, 0, interval_ms))
        self._trim(host_time)

    def on_corrupt(self, host_time: float = None):
        host_time = time.perf_counter() if host_time is None else host_time
        self.corrupted_total += 1
        self._corrupt_pending += 1
        self._events.append((host_time, 0, 1, None))
        self._trim(host_time)

    def _trim(self, now):
        while self._events and now - self._events[0][0] > self.window_s:
            self._events.popleft()

    # -------------------------------------------------------------------------
    def snapshot(self) -> dict:
        """Current window statistics (safe to call from another thread)."""
        events = list(self._events)
        received  = sum(1 for e in events if e[2] == 0)
        lost      = sum(e[1] for e in events)
        corrupted = sum(e[2] for e in events)
        intervals = np.array([e[3] for e in events if e[3] is not None])
        expected  = received + lost + corrupted

        if len(intervals) >= 2:
            mean = float(intervals.mean())
            rate = 1000.0 / mean if mean > 0 else 0.0
            jitter = float(intervals.std())
            jitter_pk = float(np.abs(intervals - mean).max())
        else:
            mean = rate = jitter = jitter_pk = 0.0

        return {
            "rate_hz":        rate,
            "interval_ms":    mean,
            "jitter_ms":      jitter,
            "jitter_peak_ms": jitter_pk,
            "loss_pct":       100.0 * lost / expected if expected else 0.0,
            "corrupt_pct":    100.0 * corrupted / expected if expected else 0.0,
            "received":       self.received_total,
            "lost":           self.lost_total,
            "corrupted":      self.corrupted_total,
        }
