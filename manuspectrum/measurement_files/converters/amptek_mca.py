# SPDX-License-Identifier: AGPL-3.0-only
# Written from: Amptek's DP5 Product Family user manual and public .mca files (as data)
"""Amptek PMCA text spectrum (`.mca`).

Sections are introduced by `<<NAME>>` lines. The file starts with the marker
`<<PMCA SPECTRUM>>` (the first non-blank text, behind an optional UTF-8 BOM),
then the header (`KEY - value`), an optional `<<CALIBRATION>>` block (`LABEL -
<unit>`, then one `<channel> <energy>` point per line) and `<<ROI>>`, then
`<<DATA>>` (one non-negative ASCII integer per line, channels numbered from 0)
closed by `<<END>>`, then optional `<<DP5 CONFIGURATION>>` and `<<DPP STATUS>>`
blocks. A file without `<<END>>` after its data is `truncated`. The text is
decoded as latin-1 (utf-8-sig behind a BOM): the status block may hold a degree
sign. Only the first `<<DATA>>` and the `<<CALIBRATION>>` before it are read.

The energy axis needs a `LABEL` of `keV` and calibration points on two
different channels: energy = offset + gain x channel, by ordinary least squares
through every point (two points give the exact line), as Amptek's DP5 Product
Family user manual and the DPPMCA product page describe. A file whose points do
not say they are in keV keeps its channel axis and the warning
`calibration_unit_unknown`; the unit is never guessed. A non-positive gain is
`malformed`, more than `MAX_POINTS` points an `unsupported_variant`, a number
longer than 32 characters is not a number.

Only these lines are read, and nothing else (`TAG`, `DESCRIPTION` and the rest
of the header and of the status block never are). Header keys, last one wins (a
multi-line `DESCRIPTION` comes first): `START_TIME` (kept as written, when it
has the shape of a date and time), `SERIAL_NUMBER`, `LIVE_TIME`, `REAL_TIME`.
Status keys of the first `<<DPP STATUS>>` block, first one wins, nothing after
its end: `Device Type`, `Serial Number`, `Real Time`, `Dead Time`. The serial
number is 1 to 10 ASCII digits, the status one before the header one, `0`
skipped. The real time is the status one when the file has a status block
(nothing when it is blank), else the header one; the live time is the header
one, left out when it is 0 or when the status `Dead Time` is blank. The other
facts are the channel count and the calibration points, with the unit `keV`
only when the axis is in keV.
"""

import math
import re

from .base import MAX_CHANNELS, Fact, Reading, Series, UnreadableFile

FORMAT = "amptek_mca"
READER_VERSION = 1
MAX_POINTS = 64

_MARKER = "<<PMCA SPECTRUM>>"
_STAMP = re.compile(r"^[0-9][0-9/.: -]{5,30}$", re.ASCII)
_SERIAL = re.compile(r"[0-9]{1,10}", re.ASCII)
_DEVICE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,31}$", re.ASCII)
_COUNT = re.compile(r"[0-9]{1,15}", re.ASCII)
_NUM = re.compile(
    r"[-+]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][-+]?[0-9]+)?", re.ASCII
)
_LABEL = re.compile(r"^LABEL\s*-\s*(.*)$")


def sniff(head: bytes) -> bool:
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    return head.lstrip().startswith(b"<<PMCA SPECTRUM>>")


def _number(text: str) -> float | None:
    """A finite number of at most 32 characters, written with `.` or `,`."""
    if len(text) > 32 or not _NUM.fullmatch(text):
        return None
    value = float(text.replace(",", "."))
    return value if math.isfinite(value) else None


def _fit(points: list[tuple[float, float]]) -> tuple[float, float]:
    """(offset, gain) of the least-squares line through `points`."""
    n = len(points)
    mean_c = sum(c for c, _ in points) / n
    mean_e = sum(e for _, e in points) / n
    sxx = sum((c - mean_c) ** 2 for c, _ in points)
    sxy = sum((c - mean_c) * (e - mean_e) for c, e in points)
    gain = sxy / sxx
    return mean_e - gain * mean_c, gain


def _decode(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            data = data[3:]
    return data.decode("latin-1")


def read(data: bytes) -> Reading:
    lines = _decode(data).split("\n")
    lines = [line.strip(" \t\r") for line in lines]
    first = next((i for i, line in enumerate(lines) if line), None)
    if first is None or lines[first] != _MARKER:
        raise UnreadableFile("malformed")

    header: dict[str, str] = {}
    status: dict[str, str] = {}
    label = None
    points: list[tuple[float, float, str]] = []
    seen: set[tuple[float, float]] = set()
    counts: list[int] = []
    has_status = False
    section = "header"
    seen_data = ended = False
    for line in lines[first + 1 :]:
        if section == "data":
            if line == "<<END>>":
                ended, section = True, "after"
            elif line:
                if not _COUNT.fullmatch(line):
                    raise UnreadableFile("malformed")
                counts.append(int(line))
                if len(counts) > MAX_CHANNELS:
                    raise UnreadableFile("too_large")
            continue
        if line.startswith("<<") and line.endswith(">>"):
            name = line[2:-2]
            if name == "DATA" and not seen_data:
                seen_data = True
                section = "data"
            elif name == "CALIBRATION" and not seen_data:
                section = "calibration"
            elif name == "DPP STATUS" and not has_status:
                section, has_status = "status", True
            else:
                section = "other"
            continue
        if not line:
            continue
        if section == "header":
            key, sep, value = line.partition(" - ")
            if not sep and line.endswith(" -"):
                key, sep = line[:-2], " - "
            if sep:
                header[key.strip()] = value.strip()
        elif section == "status":
            key, sep, value = line.partition(":")
            if sep:
                status.setdefault(key.strip(), value.strip())
        elif section == "calibration":
            found = _LABEL.match(line)
            if found:
                label = found.group(1).strip()
                continue
            parts = line.split()
            numbers = [_number(p) for p in parts]
            if len(parts) != 2 or None in numbers:
                raise UnreadableFile("malformed")
            point = (numbers[0], numbers[1], " ".join(parts))
            if point[:2] not in seen:
                seen.add(point[:2])
                if len(points) == MAX_POINTS:
                    raise UnreadableFile("unsupported_variant")
                points.append(point)

    if not seen_data:
        raise UnreadableFile("malformed")
    if not ended:
        raise UnreadableFile("truncated")
    if not counts:
        raise UnreadableFile("malformed")

    usable = len({c for c, _, _ in points}) >= 2
    kev = label is not None and label.lower() == "kev"
    warnings = []
    if usable and kev:
        try:
            offset, gain = _fit([(c, e) for c, e, _ in points])
        except (OverflowError, ZeroDivisionError):
            raise UnreadableFile("malformed") from None
        if not (math.isfinite(offset) and math.isfinite(gain) and gain > 0):
            raise UnreadableFile("malformed")
        columns, preset = ("energy_keV", "counts"), "xrf"
        rows = tuple((offset + gain * i, float(n)) for i, n in enumerate(counts))
    else:
        columns, preset = ("channel", "counts"), "xrf_channel"
        rows = tuple((float(i), float(n)) for i, n in enumerate(counts))
        warnings.append("calibration_unit_unknown" if usable else "no_calibration")

    facts = []
    stamp = header.get("START_TIME", "")
    if _STAMP.match(stamp):
        facts.append(Fact("acquired_at", stamp))
        warnings.insert(0, "date_order_unknown")
    for serial in (status.get("Serial Number", ""), header.get("SERIAL_NUMBER", "")):
        if serial != "0" and _SERIAL.fullmatch(serial):
            facts.append(Fact("serial_number", serial))
            break
    device = status.get("Device Type", "")
    if _DEVICE.match(device):
        facts.append(Fact("instrument", device))
    live = header.get("LIVE_TIME", "")
    if _number(live) and status.get("Dead Time", "x") != "":
        facts.append(Fact("live_time", live))
    real = status.get("Real Time", "") if has_status else header.get("REAL_TIME", "")
    if _number(real) is not None:
        facts.append(Fact("real_time", real))
    facts.append(Fact("channels", str(len(counts))))
    if usable:
        unit = "keV" if kev else None
        facts.append(Fact("calibration", "; ".join(w for _, _, w in points), unit))
    return Reading(
        format=FORMAT,
        reader_version=READER_VERSION,
        series=Series(columns, rows),
        content_preset=preset,
        facts=tuple(facts),
        warnings=tuple(warnings),
    )
