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
from django.db.models import Count

from manuspectrum.analysis_batches import rows
from manuspectrum.analysis_batches.nature import nature_of
from manuspectrum.constants.analysis_batches import (
    MANIFEST_SUFFIXES,
    RUN_KIND,
    TABLE_MAX_BYTES,
)
from manuspectrum.measurement_files import intake, staging
from manuspectrum.models import MeasurementItem
from manuspectrum.utils.image_head import readable_head

SET_ASIDE_MAX = 200
COUNTED_NATURES = ("measure", "image", "table", "annotations")


def admit(name, relative_dir, head, size, *, measure_limit=None):
    """The nature of a deposited file and its byte limit, or a ``Rejection``.

    ``ignored`` is ``not_measure`` and a ``document`` is ``document_set_aside``;
    an image is held to ``ANALYSIS_IMAGE_MAX_BYTES`` (``image_too_large``), a
    table or an annotation export to ``TABLE_MAX_BYTES`` (``table_too_large``);
    a measurement keeps the measurement rule (``type_not_allowed``, limit
    *measure_limit*, else ``max_file_bytes()``; a caller that admits several
    files reads that limit once and passes it). A file with no byte is ``empty``
    (before the duplicate rule sees it); a ``.jpg``, ``.jpeg``, ``.png``,
    ``.tif`` or ``.tiff`` whose first bytes are not a picture is ``not_an_image``.
    """
    nature = nature_of(name, relative_dir, head)
    if nature == "ignored":
        return intake.Rejection(name, "not_measure")
    if nature == "document":
        return intake.Rejection(name, "document_set_aside")
    if not head:
        return intake.Rejection(name, "empty")
    if (
        nature == "image"
        and name.lower().endswith(MANIFEST_SUFFIXES)
        and not readable_head(head)
    ):
        return intake.Rejection(name, "not_an_image")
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


def check_kind(run):
    """Refuse a run that is not a campaign deposit: ``ValueError("wrong_kind")``."""
    if run.kind != RUN_KIND:
        raise ValueError("wrong_kind")


def _set_aside(run, rejections):
    """Append the names of the refused documents to ``run.options["set_aside"]``, each name once."""
    names = [
        staging.bounded_name(r.name)
        for r in rejections
        if r.reason == "document_set_aside"
    ]
    if not names:
        return

    def merged(options):
        kept = list(options.get("set_aside", []))
        fresh = [n for n in dict.fromkeys(names) if n not in kept]
        kept.extend(fresh[: max(SET_ASIDE_MAX - len(kept), 0)])
        return {"set_aside": kept}

    rows.set_options(run, merged)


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
    check_kind(run)
    if declared_size is None:
        declared_size = _size_of(stream)
    result = intake.accept_upload(
        run,
        name,
        relative_dir,
        stream,
        declared_size=declared_size,
        admit=partial(admit, measure_limit=intake.max_file_bytes()),
    )
    if isinstance(result, intake.Rejection):
        _set_aside(run, [result])
    return result


def accept_many(run, uploads, *, limit):
    """Stage and insert deposited files in one pass; returns one result per upload, in order.

    *uploads* is a list of ``(name, relative_dir, stream, declared_size)``,
    *limit* the measurement byte limit the caller read once. The staged items
    go in with one ``insert_staged`` (one lock, one quota read, one duplicate
    query, one ``bulk_create``); the refused documents are recorded once.
    """
    check_kind(run)
    admitting = partial(admit, measure_limit=limit)
    results, staged = [], []
    try:
        for name, relative_dir, stream, size in uploads:
            result = intake.stage_upload(
                run, name, relative_dir, stream, declared_size=size, admit=admitting
            )
            if isinstance(result, MeasurementItem):
                staged.append((len(results), result))
            results.append(result)
        for (slot, _), result in zip(
            staged, intake.insert_staged(run, [i for _, i in staged])
        ):
            results[slot] = result
    except BaseException:
        intake.discard_staged(run, [i for _, i in staged])
        raise
    _set_aside(run, [r for r in results if isinstance(r, intake.Rejection)])
    return results


def expand(run, stream):
    """Accept the members of a ZIP; returns ``(items, rejections)``.

    Raises ``intake.ZipRefused`` as ``intake.expand_zip`` does.
    """
    check_kind(run)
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
