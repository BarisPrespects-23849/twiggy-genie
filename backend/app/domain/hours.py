"""Opening hours. `is_open` is the authoritative switch; hours are informational unless
ENFORCE_OPENING_HOURS is on (enforcing them would make results depend on when a test runs)."""

from datetime import time


def parse_hours(open_hours: str) -> tuple[time, time]:
    start, end = open_hours.split("-")
    sh, sm = (int(x) for x in start.split(":"))
    eh, em = (int(x) for x in end.split(":"))
    return time(sh % 24, sm), time(eh % 24, em)


def within_hours(open_hours: str, at: time) -> bool:
    start, end = parse_hours(open_hours)
    if start == end:
        return True  # open all day
    if start < end:
        return start <= at < end
    return at >= start or at < end  # crosses midnight, e.g. 18:00-02:00
