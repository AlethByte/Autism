"""
Adaptive transfer policy.

The brief calls for: always send lightweight analysis results, but only
send full footage "when signal quality allows." The device itself can't
see the phone's cellular signal bars - that's client-side information -
so the policy combines two things it *can* know:

  1. What the companion app tells us about its connection
     (X-Network-Type header: "wifi" / "cellular" / unset)
  2. A rolling measurement of how fast recent transfers on this
     connection actually went

This is intentionally simple. If you want the real thing, the companion
app is the right place to measure actual signal strength and pass a
richer hint - this class just gives the server something reasonable to
act on today.
"""

from collections import deque

import config


class NetworkQualityMonitor:
    def __init__(self, sample_window=5):
        self._recent_rates_bytes_per_sec = deque(maxlen=sample_window)

    def record_transfer(self, num_bytes: int, seconds: float):
        if seconds > 0:
            self._recent_rates_bytes_per_sec.append(num_bytes / seconds)

    def average_throughput(self):
        if not self._recent_rates_bytes_per_sec:
            return None
        return sum(self._recent_rates_bytes_per_sec) / len(self._recent_rates_bytes_per_sec)

    def allow_full_footage(self, network_type_header: str | None, force: bool = False) -> bool:
        if force:
            return True
        if network_type_header == "wifi":
            return True
        if network_type_header == "cellular":
            return False

        # Unknown network type: fall back to measured throughput. Optimistic
        # on the very first request (no data yet) so pairing/first sync
        # isn't blocked.
        avg = self.average_throughput()
        if avg is None:
            return True
        return avg > config.FULL_FOOTAGE_THROUGHPUT_FLOOR


# One shared instance per process (the sync server runs as a single
# process), imported wherever the policy needs to be checked or updated.
monitor = NetworkQualityMonitor()
