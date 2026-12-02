"""Format detection by content, and the one entry point `convert`.

`READERS` holds the content-signed formats in detection order; each reader
module has `FORMAT`, `READER_VERSION`, `sniff(head)` and `read(data)`. A new
reader goes into `READERS`, never after the fallback. A known format without a
reader is named in `KNOWN_UNREAD`. `FALLBACK` (plain text columns) is tried
last, after `KNOWN_UNREAD`, so a known unread format never falls into it; it
sniffs a wider window (`FALLBACK_HEAD_SIZE`) because its header is free text. File
names and extensions are never read.
"""

import logging
from dataclasses import replace

from celery.exceptions import SoftTimeLimitExceeded

from . import (
    amptek_mca,
    asd,
    bruker_spx,
    delimited,
    elio_mca,
    galactic_spc,
    mzxml,
    opus,
)
from .base import (
    MAX_FACT_LENGTH,
    Reading,
    UnreadableFile,
    UnsupportedFormat,
    check_series,
)

logger = logging.getLogger(__name__)

HEAD_SIZE = 4096
FALLBACK_HEAD_SIZE = 65536


READERS = (opus, asd, galactic_spc, bruker_spx, mzxml, elio_mca, amptek_mca)
FALLBACK = delimited

KNOWN_UNREAD = {
    "renishaw_wdf": lambda head: head.startswith(b"WDF1"),
}


def detect(data: bytes) -> str | None:
    head = data[:HEAD_SIZE]
    for reader in READERS:
        if reader.sniff(head):
            return reader.FORMAT
    for name, matches in KNOWN_UNREAD.items():
        if matches(head):
            return name
    window = data[:FALLBACK_HEAD_SIZE]
    if FALLBACK.sniff(window, truncated=len(data) > len(window)):
        return FALLBACK.FORMAT
    return None


def convert(data: bytes) -> Reading:
    """Read `data`; raises `UnsupportedFormat` or `UnreadableFile` only.

    Every series returned passes `check_series`, so `write_csv` accepts it; an
    `UnreadableFile` carries the detected `format`. A fact longer than
    `MAX_FACT_LENGTH` is left out, whichever reader gave it.
    """
    name = detect(data)
    if name is None or name in KNOWN_UNREAD:
        raise UnsupportedFormat(name)
    reader = next(r for r in (*READERS, FALLBACK) if r.FORMAT == name)
    try:
        reading = reader.read(data)
        if reading.series is not None:
            check_series(reading.series)
        return replace(
            reading,
            facts=tuple(f for f in reading.facts if len(f.value) <= MAX_FACT_LENGTH),
        )
    except UnreadableFile as error:
        error.format = error.format or name
        raise
    except UnsupportedFormat:
        raise
    except SoftTimeLimitExceeded:
        raise
    except Exception as error:
        logger.warning("%s reader failed: %s", name, type(error).__name__)
        raise UnreadableFile("malformed", format=name) from None
