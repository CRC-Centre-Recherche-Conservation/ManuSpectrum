"""Audit the IIIF manifests, their canvases and the uploaded files, read-only.

Deleting a manifest removes only its ``iiif_manifests`` row: the ``files`` rows and
the files in ``uploadedfiles/`` stay, and Arches' own guard looks only at Arches
annotations, comparing the image service id exactly. This command tells, before
anything is deleted by hand in the admin, what still uses each manifest, canvas and
file. It writes nothing to the database: everything is read in one ``REPEATABLE
READ READ ONLY`` transaction.

``--output-dir DIR`` writes five CSV files (UTF-8 with a byte order mark; ``defusedcsv``
neutralises a cell that opens a spreadsheet formula); ``--report NAME`` prints one of
them on standard output (for a local or development run: in the image the output is
mixed with log lines). In the web container write under ``/srv/media/...``: it is
``MEDIA_HOST_DIR`` on the host, where the files can be read and removed
(``make -C deploy manage ARGS="audit_iiif --output-dir /srv/media/audit-iiif-YYYYMMDD"``).
``--checksums`` adds the ``sha256`` columns of
``files.csv``, computed only for files that share their size with another file.

``manifests.csv``, one row per manifest: ``id``, ``globalid``, ``label``, ``kind``
(``local``: created here; ``external``: imported), ``public_url``, ``admin_url``,
``canvases``, ``tiles_citing_manifest``, ``tiles_citing_canvases``,
``tiles_citing_images`` (tiles, provisional edits included), ``canvases_cited``,
``resources`` (id, name, model of the resources citing it), ``nodes``,
``same_label_manifests``, ``status`` (``used``; ``unused``; ``empty``: no canvas and
not cited), ``hint`` (``same images as #n``, ``shares images with #n``, ``only copy
of these images``, ``no canvas``) and ``last_edit_date`` / ``last_edit_type`` (the
latest ``edit_log`` row mentioning the manifest's uuid or one of its canvas uuids; an
empty value does not mean it was never edited).

``canvases.csv``, one row per canvas of a local manifest: ``manifest_id``,
``position``, ``label``, ``canvas_uuid``, ``file_name``, ``tiles_citing_canvas``,
``tiles_citing_image``, ``file_row_present``, ``file_on_disk`` (``unknown`` without a ``files`` row; the row is found
by canvas uuid or by file name),
``other_canvases_same_image`` (``manifest#position``). A canvas nothing cites is not
unused: a manifest linked as a whole shows all its canvases, and removing one shifts
the ``page-<n>`` annotation URLs of the next ones.

``files.csv``, one row per ``files`` row: ``fileid``, ``path``, ``size``, ``tileid``,
``manifests`` (ids of those with a canvas on this image), ``tiles_citing``,
``on_disk`` (``yes``, ``no``, ``unknown``), ``status`` (``used``: cited by a tile, used by a
canvas of a manifest by name or by uuid, or attached to a tile; else ``orphan``) and, with
``--checksums``, ``sha256`` and ``same_content`` (fileids).

``dangling.csv``, one row per reference stored in a tile to a manifest, canvas or
local image that does not exist: ``kind``, ``reference``, ``host``, ``tiles``,
``resources``. Any row means a stored form the matching may not know: do not trust
the ``unused`` verdicts until it is explained. ``kind`` is ``manifest`` (a ``/manifest/<uuid>``
naming no stored manifest), ``canvas``, ``image`` or ``external-unregistered`` (an absolute
manifest URL that no ``iiif_manifests`` row carries; listed, but not counted in the self-check
nor in the warning; an external manifest whose host is another registered manifest's gets
the hint « cited under another URL of its host? »). A reference is local when it is relative,
on one of this site's hosts, or when its path is ``/manifest/<uuid>`` or
``/iiif/manifest/<uuid>`` on any host (an old host of this site; the query is ignored); another
host's ``/<lang>/manifest/<uuid>`` is an external manifest.

``other_mentions.csv``: ``table_column``, ``kind`` (``manifest``, ``file id``, ``image``,
``url``), ``value``, ``rows``, ``manifests`` for a
mention outside ``tiles`` (``cards.config`` and ``cards_x_nodes_x_widgets.config``
such as a ``defaultManifest``, ``workflow_history.componentdata``,
``load_staging.value``). It never makes a manifest ``used``.
"""

import io
from pathlib import Path

from defusedcsv import csv
from django.core.management.base import (
    BaseCommand,
    CommandError,
    DjangoHelpFormatter,
)

from manuspectrum.utils import iiif_audit

BOM = "\ufeff"


class _RawHelpFormatter(DjangoHelpFormatter):
    """Keeps the line breaks of the description (the column lists)."""

    def _fill_text(self, text, width, indent):
        return "".join(indent + line for line in text.splitlines(keepends=True))


def csv_text(columns, rows):
    """*rows* (dicts) as CSV text with a byte order mark; ``defusedcsv`` neutralises a cell that opens a formula."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([row[c] for c in columns])
    return BOM + out.getvalue()


class Command(BaseCommand):
    help = __doc__

    def create_parser(self, prog_name, subcommand, **kwargs):
        return super().create_parser(
            prog_name, subcommand, formatter_class=_RawHelpFormatter, **kwargs
        )

    def add_arguments(self, parser):
        parser.add_argument(
            "--output-dir",
            help="Directory the five CSV files are written to (created when missing): "
            "a path the container can write and the host can read.",
        )
        parser.add_argument(
            "--report",
            choices=sorted(iiif_audit.REPORTS),
            help="Print one CSV on standard output instead of writing files.",
        )
        parser.add_argument(
            "--checksums",
            action="store_true",
            help="Add sha256 and same_content to files.csv (slow on large files; "
            "computed only for files that share their size).",
        )

    def handle(self, *args, **options):
        directory, report = options["output_dir"], options["report"]
        if bool(directory) == bool(report):
            raise CommandError("Give exactly one of --output-dir and --report.")
        if options["checksums"] and report not in (None, "files"):
            raise CommandError("--checksums only applies to the files report.")
        facts = iiif_audit.collect()
        audit = iiif_audit.Report(facts, checksums=options["checksums"])
        if report:
            self.stdout.write(
                csv_text(audit.columns(report), audit.rows(report)), ending=""
            )
        else:
            self._write(Path(directory), audit)
        self._summary(facts, audit, quiet=bool(report))

    def _write(self, directory, audit):
        directory.mkdir(parents=True, exist_ok=True)
        for name in iiif_audit.REPORTS:
            rows = audit.rows(name)
            (directory / f"{name}.csv").write_text(
                csv_text(audit.columns(name), rows), encoding="utf-8", newline=""
            )
            self.stdout.write(f"{name}.csv: {len(rows)} row(s)")

    def _summary(self, facts, audit, quiet):
        trusted = iiif_audit.trusted_dangling(facts)
        if not quiet:
            statuses = {}
            for row in audit.rows("manifests"):
                statuses[row["status"]] = statuses.get(row["status"], 0) + 1
            self.stdout.write(
                "manifests by status: "
                + ", ".join(f"{k} {v}" for k, v in sorted(statuses.items()))
            )
            self.stdout.write(f"dangling references: {len(trusted)}")
            apart = len(facts.dangling) - len(trusted)
            if apart:
                self.stdout.write(f"external manifests not registered: {apart}")
        if trusted:
            self.stderr.write(
                self.style.WARNING(
                    f"{len(trusted)} dangling reference(s): a stored form may be "
                    "unknown to this audit, do not trust the `unused` verdicts until "
                    "dangling.csv is explained."
                )
            )
