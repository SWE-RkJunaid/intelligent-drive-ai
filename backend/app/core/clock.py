import time


def utc_ms() -> int:
    return time.time_ns() // 1_000_000


def monotonic() -> float:
    return time.monotonic()
