"""Convert local raw instrument files to bare CSV, for inspection.

Reads files and directories (walked recursively, sorted, symlinks skipped) and
prints one tab-separated line per file: relative path, format, outcome (`csv`,
`raw-only`, `unreadable:<code>`, `unsupported`), rows, columns, content preset,
warnings. With `--out`, a converted file `<rel>/<name>` is written as
`<out>/<rel>/<csv name>` with its `.description.<lang>.txt` files. Paths are
read without the database and nothing is written inside an input tree; `--out`
may not lie inside an input nor contain one. `--document --user` converts the
stored raw files of a Document instead, and writes them only with `--apply`. A file that fails is a report line,
not a failure: the exit status stays 0.
"""

import hashlib
from pathlib import Path

import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError

from arches.app.models.models import File

from manuspectrum.constants.xy_presets import XY_PRESETS
from manuspectrum.measurement_files import catalogue, intake, prepare, writer

from manuspectrum.measurement_files.converters import (
    UnreadableFile,
    UnsupportedFormat,
    convert,
    csv_name,
    fits_viewer,
    write_csv,
)
from manuspectrum.measurement_files.converters.metadata import describe
from manuspectrum.models import MeasurementRun


def _walk(root: Path):
    """Yield the files under `root` in sorted order, symlinks skipped."""
    for entry in sorted(root.iterdir()):
        if entry.is_symlink():
            continue
        if entry.is_dir():
            yield from _walk(entry)
        elif entry.is_file():
            yield entry


def _within(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


class Command(BaseCommand):
    help = (
        "Convert local raw instrument files to CSV (no database), or with "
        "--document the stored raw files of a Document (--apply writes)."
    )

    def add_arguments(self, parser):
        parser.add_argument("paths", nargs="*", metavar="PATH")
        parser.add_argument(
            "--out", help="Directory receiving the CSV and descriptions."
        )
        parser.add_argument("--document", help="Convert the stored raw files of it.")
        parser.add_argument("--project", help="Only the Analyses of this Project.")
        parser.add_argument("--user", help="Username acting on the Document.")
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write (default: dry run). The dry run does not detect a second "
            "file of the same format sent to the same Analysis in this batch; "
            "apply sets it aside.",
        )
        parser.add_argument(
            "--language", help="Language of the run (default: LANGUAGE_CODE)."
        )

    def handle(self, *args, paths=(), out=None, document=None, **options):
        if document:
            if paths or out:
                raise CommandError("--document and local paths, not both.")
            return self._document(document, **options)
        if not paths:
            raise CommandError("Give local paths or --document.")
        inputs = []
        for raw in paths:
            path = Path(raw)
            if not path.exists():
                raise CommandError(f"No such file or directory: {raw}")
            inputs.append(path.resolve())
        out_dir = Path(out).resolve() if out else None
        if out_dir is not None:
            for path in inputs:
                if _within(out_dir, path) or _within(path, out_dir):
                    raise CommandError(
                        f"--out {out_dir} and the input {path} may not contain each other."
                    )
        for root in inputs:
            if root.is_file():
                items = [(root, Path(root.name))]
            else:
                items = [(f, f.relative_to(root)) for f in _walk(root)]
            for file, rel in items:
                self._report(file, rel, out_dir)

    def _report(self, file: Path, rel: Path, out_dir):
        data = file.read_bytes()
        fmt, outcome = "-", "unsupported"
        rows = columns = preset = warnings = ""
        reading = None
        try:
            reading = convert(data)
        except UnsupportedFormat as exc:
            fmt = f"unsupported:{exc.format or 'unknown'}"
        except UnreadableFile as exc:
            fmt = exc.format or "-"
            outcome = f"unreadable:{exc.code}"
        if reading is not None:
            fmt = reading.format
            outcome = "csv" if reading.series is not None else "raw-only"
            if reading.series is not None:
                rows = str(len(reading.series.rows))
                columns = str(len(reading.series.columns))
            preset = reading.content_preset or ""
            warnings = ",".join(reading.warnings)
            if out_dir is not None and reading.series is not None:
                self._write(reading, data, file, rel, out_dir)
        self.stdout.write(
            "\t".join([rel.as_posix(), fmt, outcome, rows, columns, preset, warnings])
        )

    def _write(self, reading, data, file, rel, out_dir):
        target = out_dir / rel.parent / csv_name(rel.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(write_csv(reading.series))
        texts = describe(
            reading, source_name=file.name, sha256=hashlib.sha256(data).hexdigest()
        )
        for lang, _name in settings.LANGUAGES:
            if lang in texts:
                path = target.with_name(f"{target.name}.description.{lang}.txt")
                path.write_text(texts[lang], encoding="utf-8")

    def _document(
        self, document, project=None, user=None, apply=False, language=None, **_
    ):
        if not user:
            raise CommandError("--user is required with --document.")
        try:
            actor = get_user_model().objects.get(username=user)
        except get_user_model().DoesNotExist:
            raise CommandError(f"Unknown user: {user}")
        try:
            document_id = uuid.UUID(document)
            project_id = uuid.UUID(project) if project else None
        except ValueError:
            raise CommandError("--document and --project take a UUID.")
        run = MeasurementRun(
            id=uuid.uuid4(),
            user=actor,
            document_id=document_id,
            project_id=project_id,
            language=language or settings.LANGUAGE_CODE,
        )
        try:
            cards = catalogue.document_analyses(document_id, actor, project_id)
        except PermissionDenied:
            raise CommandError(f"{user} cannot read the Document {document}.")
        if apply and not any(card.editable for card in cards):
            raise CommandError(f"{user} cannot edit any Analysis of the Document.")
        candidates = intake.stored_candidates(run, actor)
        if not apply:
            hashes = {}
            for card, stored in candidates:
                self._preview(card, stored, cards, hashes)
            return
        if not candidates:
            self.stdout.write("No raw file without CSV twin.")
            return
        self._apply(run, actor, candidates)

    def _preview(self, card, stored, cards, hashes):
        fmt, outcome, cause, display = "-", "unsupported", "", ""
        row = File.objects.filter(pk=stored.file_id).first()
        try:
            with row.path.open("rb") as handle:
                data = handle.read()
        except (AttributeError, OSError, ValueError):
            outcome = "missing"
            data = None
        reading = None
        if data is not None:
            try:
                reading = convert(data)
            except UnsupportedFormat as exc:
                fmt = f"unsupported:{exc.format or 'unknown'}"
            except UnreadableFile as exc:
                fmt = exc.format or "-"
                outcome = f"unreadable:{exc.code}"
        if reading is not None:
            fmt = reading.format
            if reading.series is None:
                outcome = "raw-only"
            elif not fits_viewer(write_csv(reading.series)):
                outcome, cause = "raw-only", "too_large"
            else:
                outcome = "csv"
                config_id, _source, cause = prepare.display_for(
                    card, reading.content_preset
                )
                cause = cause or ""
                if prepare.format_vs_technique(card, reading.content_preset):
                    cause = "format_vs_technique"
                display = next(
                    (k for k, v in XY_PRESETS.items() if v["config_id"] == config_id),
                    "",
                )
        if data is not None and prepare.in_database(
            hashlib.sha256(data).hexdigest(), stored.file_id, cards, card, hashes
        ):
            outcome, cause, display = "aside", "in_database", ""
        self.stdout.write(
            "\t".join([stored.name, fmt, outcome, cause, display, card.name])
        )

    def _apply(self, run, actor, candidates):
        run.save(force_insert=True)
        self.stdout.write(f"run\t{run.id}")
        _accepted, rejected = intake.select_stored(
            run, actor, [stored.file_id for _card, stored in candidates]
        )
        intake.transition(run.pk, "collecting", "preparing")
        for rejection in rejected:
            self.stdout.write(f"aside\t{rejection.name}\t{rejection.reason}")
        if not self._loop(prepare.prepare_run, run):
            raise CommandError(
                f"Preparation stopped with no progress; run {run.id} left in preparing."
            )
        aside = run.items.filter(state="prepared").exclude(decision="ready")
        aside = aside | run.items.filter(state="prepared", decision="ready").exclude(
            cause=""
        )
        for item in aside.distinct():
            self.stdout.write(f"aside\t{item.source_name}\t{self._cause(item)}")
        aside.update(decision="aside")
        intake.transition(run.pk, ("preparing", "review"), "writing")
        self._loop(writer.write_run, run)
        for item in run.items.filter(state__in=("written", "failed")):
            self.stdout.write(f"{item.state}\t{item.source_name}\t{item.error}")

    @staticmethod
    def _cause(item):
        return item.cause or item.reason or item.outcome or "pending"

    def _loop(self, step, run):
        """Call *step* until it reports nothing left; stop at a second failure with no item moved since the first.

        Returns whether the step finished.
        """
        failed_at = None
        while True:
            try:
                if not step(run):
                    return True
                failed_at = None
            except Exception as exc:
                self.stderr.write(f"{step.__name__}: {exc.__class__.__name__}")
                states = sorted(run.items.values_list("pk", "state"))
                if states == failed_at:
                    self.stderr.write(f"{step.__name__}: stopped, no progress")
                    return False
                failed_at = states
