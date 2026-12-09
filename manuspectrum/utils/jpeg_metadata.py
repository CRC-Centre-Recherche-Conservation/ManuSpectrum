"""Removal of what identifies a person, a place or a device from a JPEG, without touching its scan data.

``stripped(upload)`` walks the marker segments of a JPEG. It keeps ``APP0``
(JFIF), ``APP2`` carrying an ICC profile, ``APP14`` (Adobe colour transform)
and every table and frame header. The ``APP1`` EXIF payload is rewritten
without the tags below (the technical ones stay: make, model, dates, exposure,
orientation, resolution, colour space, artist, copyright). XMP (``APP1``), IPTC
(``APP13``), every other ``APPn``, every comment and whatever follows the
end-of-image marker are dropped. The entropy-coded data is copied byte for
byte: nothing is decoded or re-encoded. An EXIF payload that cannot be read is
dropped whole. A file that does not start with the JPEG signature is returned
as it is.
"""

import mmap
import tempfile

from django.core.files import File
from PIL import Image

SOI = b"\xff\xd8"
EOI = 0xD9
SOS = 0xDA
RESTART = range(0xD0, 0xD8)
STANDALONE = {0x01, 0xD8, EOI, *RESTART}
APP0, APP1, APP2, APP14, APP15 = 0xE0, 0xE1, 0xE2, 0xEE, 0xEF
ICC = b"ICC_PROFILE\x00"
EXIF = b"Exif\x00\x00"
GPS_IFD = 0x8825
"""The pointer to the GPS IFD (position, altitude, direction), removed whole."""
EXIF_IFD = 0x8769
"""The pointer to the Exif sub-IFD, where ``IDENTIFYING_EXIF_TAGS`` live."""
IDENTIFYING_TAGS = (0x010E, 0x013C)
"""Free text of the main IFD: ImageDescription, HostComputer (Artist and Copyright are attribution and stay)."""
IDENTIFYING_EXIF_TAGS = (0x9286, 0x927C, 0xA420, 0xA430, 0xA431, 0xA435)
"""Of the Exif sub-IFD: UserComment, MakerNote, ImageUniqueID, CameraOwnerName, BodySerialNumber, LensSerialNumber."""
SPOOL_BYTES = 8 * 1024 * 1024
SLICE = 1024 * 1024


def _kept(marker, payload):
    """Whether the segment of *marker* with *payload* stays as it is (an EXIF ``APP1`` is rewritten, not kept: see ``_scrubbed``)."""
    if marker in (APP0, APP14):
        return True
    if marker == APP2:
        return payload.startswith(ICC)
    return not (0xE0 <= marker <= APP15 or marker == 0xFE)


def _scrubbed(payload):
    """The ``APP1`` segment (marker and length included) of the EXIF *payload* without the identifying tags, or ``None`` when it is not EXIF or cannot be rewritten."""
    if not payload.startswith(EXIF):
        return None
    try:
        exif = Image.Exif()
        exif.load(payload)
        for tag in (GPS_IFD, *IDENTIFYING_TAGS):
            exif.pop(tag, None)
        sub = exif.get_ifd(EXIF_IFD)
        for tag in IDENTIFYING_EXIF_TAGS:
            sub.pop(tag, None)
        body = exif.tobytes()
    except Exception:
        return None
    if len(body) + 2 > 0xFFFF:
        return None
    return b"\xff\xe1" + (len(body) + 2).to_bytes(2, "big") + body


def _end_of_scan(data, at):
    """The offset of the first marker after the entropy-coded data that starts at *at*."""
    found = data.find(b"\xff", at)
    while found != -1 and found + 1 < len(data):
        following = data[found + 1]
        if following == 0xFF:
            found += 1
        elif following == 0 or following in RESTART:
            found = data.find(b"\xff", found + 2)
        else:
            return found
    return len(data)


def _ranges(data):
    """The parts of *data* that stay, in order: ``(start, end)`` offsets, or the bytes of a rewritten EXIF segment; raises ``ValueError`` on a malformed segment."""
    keep, at = [(0, 2)], 2
    while at < len(data):
        if data[at] != 0xFF:
            raise ValueError("not a marker")
        marker = data[at + 1] if at + 1 < len(data) else None
        if marker is None:
            raise ValueError("truncated marker")
        if marker == 0xFF:
            at += 1
            continue
        if marker in STANDALONE:
            if marker == EOI:
                keep.append((at, at + 2))
                return keep
            keep.append((at, at + 2))
            at += 2
            continue
        if at + 4 > len(data):
            raise ValueError("truncated segment")
        size = int.from_bytes(data[at + 2 : at + 4], "big")
        end = at + 2 + size
        if size < 2 or end > len(data):
            raise ValueError("bad segment length")
        payload = bytes(data[at + 4 : end])
        if marker == APP1 and (rewritten := _scrubbed(payload)) is not None:
            keep.append(rewritten)
        elif _kept(marker, payload):
            keep.append((at, end))
        at = end
        if marker == SOS:
            scan_end = _end_of_scan(data, at)
            keep.append((at, scan_end))
            at = scan_end
    return keep


def _view(source):
    """The bytes of *source* as an object that slices and searches: a read-only map of the file when it has a descriptor, else its content."""
    try:
        return mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ)
    except (AttributeError, OSError, ValueError):
        source.seek(0)
        return source.read()


def stripped(source):
    """*source* (a file object or Django file) as a ``File`` without JPEG metadata, or *source* itself when it is not a JPEG.

    The result keeps the name of *source*, is positioned at its start and holds
    at most ``SPOOL_BYTES`` in memory. Raises ``ValueError`` for a JPEG whose
    segments cannot be read.
    """
    data = _view(source)
    try:
        if data[:2] != SOI:
            source.seek(0)
            return source
        spool = tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES)
        try:
            merged = []
            for part in _ranges(data):
                if (
                    isinstance(part, tuple)
                    and merged
                    and isinstance(merged[-1], tuple)
                    and merged[-1][1] == part[0]
                ):
                    merged[-1] = (merged[-1][0], part[1])
                else:
                    merged.append(part)
            for part in merged:
                if isinstance(part, bytes):
                    spool.write(part)
                    continue
                start, end = part
                for at in range(start, end, SLICE):
                    spool.write(data[at : min(at + SLICE, end)])
        except BaseException:
            spool.close()
            raise
    finally:
        if isinstance(data, mmap.mmap):
            data.close()
    spool.seek(0)
    return File(spool, name=getattr(source, "name", None))
