"""Deposit into an analyses batch: files of any nature, one rule per nature.

Built on the measurement-files staging (``intake.stage_upload`` and
``expand_zip`` with the ``admit`` seam): ``admit`` tells the nature of a file
and the limit it is held to. A measurement goes in as the measurement intake
inserts it; an image, a table or an annotation export goes in ``prepared``,
``not_measure`` and ``aside`` so the measurement pipeline never claims it. A
document is never staged: its name is kept in ``run.options["set_aside"]``.
"""

from functools import partial

from django.conf import settings
from django.db import transaction
from django.db.models import Count

from manuspectrum.analysis_batches.nature import nature_of
from manuspectrum.constants.analysis_batches import RUN_KIND, TABLE_MAX_BYTES
from manuspectrum.measurement_files import intake, staging
from manuspectrum.models import MeasurementItem, MeasurementRun

SET_ASIDE_MAX = 200
COUNTED_NATURES = ("measure", "image", "table", "annotations")


def admit(name, relative_dir, head, size, *, measure_limit=None):
    """The nature of a deposited file and its byte limit, or a ``Rejection``.

    ``ignored`` is ``not_measure`` and a ``document`` is ``document_set_aside``;
    an image is held to ``ANALYSIS_IMAGE_MAX_BYTES`` (``image_too_large``), a
    table or an annotation export to ``TABLE_MAX_BYTES`` (``table_too_large``);
    a measurement keeps the measurement rule (``type_not_allowed``, limit
    *measure_limit*, else ``max_file_bytes()``; a caller that admits several
    files reads that limit once and passes it).
    """
    nature = nature_of(name, relative_dir, head)
    if nature == "ignored":
        return intake.Rejection(name, "not_measure")
    if nature == "document":
        return intake.Rejection(name, "document_set_aside")
    if nature == "measure":
        if not intake.type_allowed(name):
            return intake.Rejection(name, "type_not_allowed")
        return nature, (
            intake.max_file_bytes() if measure_limit is None else measure_limit
        )
    if nature == "image":
        limit, refusal = settings.ANALYSIS_IMAGE_MAX_BYTES, "image_too_large"
    else:
        limit, refusal = TABLE_MAX_BYTES, "table_too_large"
    if size is not None and size > limit:
        return intake.Rejection(name, refusal)
    return nature, limit


def _check_kind(run):
    if run.kind != RUN_KIND:
        raise ValueError("wrong_kind")


def _set_aside(run, rejections):
    """Append the names of the refused documents to ``run.options["set_aside"]``."""
    names = [
        staging.bounded_name(r.name)
        for r in rejections
        if r.reason == "document_set_aside"
    ]
    if not names:
        return
    with transaction.atomic():
        locked = MeasurementRun.objects.select_for_update().get(pk=run.pk)
        kept = list(locked.options.get("set_aside", []))
        kept.extend(names[: max(SET_ASIDE_MAX - len(kept), 0)])
        locked.options = {**locked.options, "set_aside": kept}
        locked.save(update_fields=["options"])
    run.options = locked.options


def _size_of(stream):
    """Bytes of a seekable *stream* from its start, else ``None``."""
    try:
        position = stream.tell()
        end = stream.seek(0, 2)
        stream.seek(position)
    except (AttributeError, OSError, ValueError):
        return None
    return end - position


def accept(run, name, relative_dir, stream, *, declared_size=None):
    """Stage and insert one deposited file; returns the item or a ``Rejection``.

    The size of a seekable stream is its declared size, so an oversized image
    or table is refused by its own code before any byte is staged.
    """
    _check_kind(run)
    if declared_size is None:
        declared_size = _size_of(stream)
    staged = intake.stage_upload(
        run,
        name,
        relative_dir,
        stream,
        declared_size=declared_size,
        admit=partial(admit, measure_limit=intake.max_file_bytes()),
    )
    if isinstance(staged, intake.Rejection):
        _set_aside(run, [staged])
        return staged
    return intake.insert_staged(run, [staged])[0]


def expand(run, stream):
    """Accept the members of a ZIP; returns ``(items, rejections)``.

    Raises ``intake.ZipRefused`` as ``intake.expand_zip`` does.
    """
    _check_kind(run)
    limit = intake.max_file_bytes()
    results = intake.expand_zip(
        run, stream, limit=limit, admit=partial(admit, measure_limit=limit)
    )
    rejected = [r for r in results if isinstance(r, intake.Rejection)]
    _set_aside(run, rejected)
    return [r for r in results if isinstance(r, MeasurementItem)], rejected


def counts(run):
    """Items of the run per nature, plus the documents set aside."""
    found = dict(
        run.items.values("nature").annotate(n=Count("pk")).values_list("nature", "n")
    )
    result = {nature: found.get(nature, 0) for nature in COUNTED_NATURES}
    run.refresh_from_db(fields=["options"])
    result["set_aside"] = len(run.options.get("set_aside", []))
    return result
