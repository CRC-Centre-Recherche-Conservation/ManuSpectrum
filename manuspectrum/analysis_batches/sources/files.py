"""Measurement files already prepared by the files pipeline, as partial records."""

import re
from datetime import date

from manuspectrum.analysis_batches.sources.base import (
    Claim,
    Partial,
    folio_key,
    row_key,
)
from manuspectrum.measurement_files import matching

CONTENT_RULE = "family of the file content"
READABLE_OUTCOMES = ("csv", "raw_only")
_DATE = re.compile(r"(\d{1,4})[/.\-](\d{1,2})[/.\-](\d{1,4})(?:[ T]\d.*)?$")


DAY_MONTH_READ = "day and month order read from the values"
DAY_MONTH_UNKNOWN = "day and month order unknown"


def _valid(year, month, day):
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _read_date(text):
    """``(value, rule)`` of an acquisition stamp, or ``None``.

    Year-first dates are ISO. A day/month/year date whose two orders differ
    and are both valid gives both candidates, day-first first.
    """
    found = _DATE.match((text or "").strip())
    if not found:
        return None
    first, second, third = found.groups()
    if len(first) == 4:
        iso = _valid(int(first), int(second), int(third))
        return (iso, "") if iso else None
    if len(third) != 4:
        return None
    year = int(third)
    day_first = _valid(year, int(second), int(first))
    month_first = _valid(year, int(first), int(second))
    if day_first and month_first and day_first != month_first:
        return {"candidates": [day_first, month_first]}, DAY_MONTH_UNKNOWN
    if day_first and month_first:
        return day_first, ""
    if day_first or month_first:
        return day_first or month_first, DAY_MONTH_READ
    return None


def _facts(item):
    return {f["key"]: f for f in item.facts}


def _claims(item, reading, folio, family, from_content):
    name = item.source_name
    claims = []
    code = "".join(t.piece for t in reading.tokens if t.meaning == "code")
    if code:
        claims.append(Claim("code", code, code, "name", name))
    if folio:
        raw = next((t.piece for t in reading.tokens if t.meaning == "folio"), "")
        claims.append(Claim("folio", folio, raw or folio, "name", name))
    if family:
        if from_content:
            claims.append(
                Claim(
                    "technique",
                    family,
                    item.content_preset,
                    "header",
                    name,
                    CONTENT_RULE,
                )
            )
        else:
            raw = next((t.piece for t in reading.tokens if t.meaning == "code"), family)
            claims.append(Claim("technique", family, raw, "name", name))
    facts = _facts(item)
    stamp = facts.get("acquired_at")
    if stamp:
        read = _read_date(stamp["value"])
        if read:
            value, rule = read
            claims.append(Claim("date", value, stamp["value"], "header", name, rule))
    instrument, serial = facts.get("instrument"), facts.get("serial_number")
    if instrument or serial:
        value = {
            "name": instrument["value"] if instrument else None,
            "serial": serial["value"] if serial else None,
        }
        raw = " ".join(f["value"] for f in (instrument, serial) if f)
        claims.append(Claim("instrument", value, raw, "header", name))
    return claims


def partials(items, shelfmark, codes):
    """One ``Partial`` per measurement named by the prepared files of *items*.

    Only items of nature ``measure``, state ``prepared`` and outcome ``csv`` or
    ``raw_only`` are read. A file whose name carries an alert word gives no
    partial. Files sharing family, number and folio are one partial (a
    reprise); a file whose name gives neither family nor number is a partial
    of its own, so no file is dropped.
    """
    groups = {}
    for item in sorted(items, key=lambda i: (i.relative_dir, i.source_name, str(i.id))):
        if (
            item.nature != "measure"
            or item.state != "prepared"
            or item.outcome not in READABLE_OUTCOMES
        ):
            continue
        reading = matching.read_name(
            item.source_name, item.relative_dir, shelfmark, codes
        )
        if reading.alerts:
            continue
        content = (
            matching.family_of(item.content_preset) if item.content_preset else None
        )
        family = content or reading.family
        folio = folio_key(reading.folio)
        if family is None or reading.number is None:
            key = f"?:{item.id}@?"
        else:
            key = row_key(family, reading.number, folio)
        group = groups.setdefault(
            key,
            {
                "folio": folio,
                "reading": reading,
                "family": family,
                "code": None,
                "claims": [],
                "ids": [],
                "analysis": None,
            },
        )
        claims = _claims(item, reading, folio, family, bool(content))
        group["claims"].extend(claims)
        group["ids"].append(str(item.id))
        group["code"] = group["code"] or next(
            (c.value for c in claims if c.field == "code"), None
        )
        if group["analysis"] is None and item.proposed_analysis_id:
            group["analysis"] = str(item.proposed_analysis_id)
    return [
        Partial(
            code=g["code"],
            family=g["family"],
            number=g["reading"].number,
            folio=g["folio"],
            claims=tuple(g["claims"]),
            item_ids=tuple(g["ids"]),
            analysis_id=g["analysis"],
            anchors=tuple(f"item:{i}" for i in g["ids"]),
        )
        for g in groups.values()
    ]
