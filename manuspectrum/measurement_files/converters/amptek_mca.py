# SPDX-License-Identifier: AGPL-3.0-only
# Written from: Amptek's DP5 Product Family user manual and public Amptek .mca files studied as data
"""Amptek PMCA text spectrum (`.mca`).

Sections are introduced by `<<NAME>>` lines: the header (`KEY - value`), the
optional `<<CALIBRATION>>` (`LABEL - <unit>` then one `<channel> <energy>` point
per line) and `<<ROI>>`, `<<DATA>>` (one non-negative integer count per line,
channels numbered from 0) closed by `<<END>>`, then optional `<<DP5
CONFIGURATION>>` and `<<DPP STATUS>>` blocks. A file without `<<END>>` after
its data is `truncated`. The text is decoded as latin-1 (utf-8-sig behind a
BOM): the status block may hold a degree sign.

The energy axis needs a `LABEL` of `keV` and two calibration points on
different channels: energy = offset + gain x channel, by ordinary least squares
through every point (two points give the exact line), as Amptek's DP5 Product
Family user manual and the DPPMCA product page describe. A file whose points do
not say they are in keV keeps its channel axis and the warning
`calibration_unit_unknown`; the unit is never guessed. A non-positive gain is
`malformed`, more than `MAX_POINTS` points an `unsupported_variant`. Facts are the date (`START_TIME`, as written), the serial number
of the status block (else the header's, `0` skipped), the device type, live and
real time as written, the channel count and the calibration points. `TAG`,
`DESCRIPTION` and every other line are never read.
"""

import math
import re

from .base import MAX_CHANNELS, Fact, Reading, Series, UnreadableFile

FORMAT = "amptek_mca"
READER_VERSION = 1
MAX_POINTS = 64

_MARKER = "<<PMCA SPECTRUM>>"
_STAMP = re.compile(r"^[0-9][0-9/.: -]{5,30}$", re.ASCII)
_SERIAL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,31}$", re.ASCII)
_DEVICE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,31}$", re.ASCII)
_COUNT = re.compile(r"[0-9]{1,15}", re.ASCII)
_NUM = re.compile(
    r"[-+]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][-+]?[0-9]+)?", re.ASCII
)
_LABEL = re.compile(r"^LABEL\s*-\s*(.*)$")


def sniff(head: bytes) -> bool:
    return b"<<PMCA SPECTRUM>>" in head


def _number(text: str) -> float | None:
    """A finite number written with `.` or `,`, else None."""
    if not _NUM.fullmatch(text):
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
    lines = _decode(data).replace("\r\n", "\n").split("\n")
    lines = [line.strip(" \t\r") for line in lines]
    first = next((i for i, line in enumerate(lines) if line), None)
    if first is None or lines[first] != _MARKER:
        raise UnreadableFile("malformed")

    header: dict[str, str] = {}
    status: dict[str, str] = {}
    label = None
    points: list[tuple[float, float, str]] = []
    counts: list[int] = []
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
            elif name == "DPP STATUS":
                section = "status"
            else:
                section = "other"
            continue
        if not line:
            continue
        if section == "header":
            key, sep, value = line.partition(" - ")
            if sep:
                header.setdefault(key.strip(), value.strip())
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
            if all(point[:2] != (c, e) for c, e, _ in points):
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
        if serial != "0" and _SERIAL.match(serial):
            facts.append(Fact("serial_number", serial))
            break
    device = status.get("Device Type", "")
    if _DEVICE.match(device):
        facts.append(Fact("instrument", device))
    for key, name in (("live_time", "LIVE_TIME"), ("real_time", "REAL_TIME")):
        value = header.get(name, "")
        if _number(value) is not None:
            facts.append(Fact(key, value))
    facts.append(Fact("channels", str(len(counts))))
    if usable and kev:
        facts.append(Fact("calibration", "; ".join(w for _, _, w in points)))
    return Reading(
        format=FORMAT,
        reader_version=READER_VERSION,
        series=Series(columns, rows),
        content_preset=preset,
        facts=tuple(facts),
        warnings=tuple(warnings),
    )
