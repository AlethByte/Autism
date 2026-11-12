# Decides whether full footage goes out now, from the app's X-Network-Type header and recent transfer speed.

from collections import deque

import config


class LinkMeter:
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

        # Unknown type: use measured speed, and allow the very first request so pairing isn't blocked.
        avg = self.average_throughput()
        if avg is None:
            return True
        return avg > config.FULL_FOOTAGE_THROUGHPUT_FLOOR


# One shared instance per process (the sync server runs as a single
# process), imported wherever the policy needs to be checked or updated.
monitor = LinkMeter()
