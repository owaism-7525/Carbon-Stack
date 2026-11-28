"""Serial numbers look like PREFIX-000123. Ranges are inclusive."""
import re

_RX = re.compile(r"^(.*?)(\d+)$")


def parse(serial: str) -> tuple[str, int, int]:
    m = _RX.match(serial)
    if not m:
        raise ValueError(f"unparseable serial: {serial}")
    return m.group(1), int(m.group(2)), len(m.group(2))


def fmt(prefix: str, n: int, width: int) -> str:
    return f"{prefix}{n:0{width}d}"


def span(first: str, last: str) -> int:
    return parse(last)[1] - parse(first)[1] + 1
