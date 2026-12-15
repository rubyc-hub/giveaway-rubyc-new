import re


def parse_duration(value: str) -> int:
    match = re.fullmatch(r"\s*(\d+)\s*([smhd])\s*", value.lower())
    if not match:
        raise ValueError("Dauer muss z. B. 30m, 12h oder 3d sein.")
    amount = int(match.group(1))
    seconds = amount * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2)]
    if not 60 <= seconds <= 365 * 86400:
        raise ValueError("Die Dauer muss zwischen 1 Minute und 365 Tagen liegen.")
    return seconds
