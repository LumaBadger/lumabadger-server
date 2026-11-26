"""HTTP byte-range parsing and file chunk iteration."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

_RANGE_PATTERN = re.compile(r"bytes=(\d*)-(\d*)", re.IGNORECASE)
CHUNK_SIZE = 64 * 1024


class RangeNotSatisfiable(ValueError):
    """Raised when an HTTP byte range cannot be served."""


@dataclass(frozen=True)
class ByteRange:
    start: int
    end: int


def parse_range_header(range_header: str | None, file_size: int) -> ByteRange | None:
    """Parse one RFC-style byte range, including open-ended and suffix ranges."""
    if file_size < 0:
        raise ValueError("file_size cannot be negative")
    if range_header is None:
        return None

    match = _RANGE_PATTERN.fullmatch(range_header.strip())
    if match is None or file_size == 0:
        raise RangeNotSatisfiable("Requested byte range is not satisfiable")

    first, last = match.groups()
    if not first and not last:
        raise RangeNotSatisfiable("Requested byte range is not satisfiable")
    try:
        if not first:
            suffix_length = int(last)
            if suffix_length == 0:
                raise RangeNotSatisfiable("Requested byte range is not satisfiable")
            start = max(file_size - suffix_length, 0)
            end = file_size - 1
        else:
            start = int(first)
            end = file_size - 1 if not last else min(int(last), file_size - 1)
    except ValueError as exc:
        raise RangeNotSatisfiable("Requested byte range is not satisfiable") from exc

    if start >= file_size or end < start:
        raise RangeNotSatisfiable("Requested byte range is not satisfiable")
    return ByteRange(start=start, end=end)


def file_chunks(path: Path, start: int, end: int) -> Iterator[bytes]:
    """Yield the inclusive byte range from a file."""
    with path.open("rb") as media_file:
        media_file.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = media_file.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                return
            yield chunk
            remaining -= len(chunk)
