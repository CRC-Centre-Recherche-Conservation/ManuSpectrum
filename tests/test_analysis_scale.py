import collections
import io
import json
import os
import random
import re
import resource
import subprocess
import time
import uuid
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook

from manuspectrum.analysis_batches import intake as batch_intake
from manuspectrum.analysis_batches import rows
from manuspectrum.measurement_files import intake, prepare
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from tests import test_measurement_prepare as prepared
from tests.measurement_fixtures import elio_mca
from tests.test_analysis_source_annotate_on import export_bytes, line

BOUNDS = {
    "5 GET rows": 10,
    "4 GET run": 12,
    "7 PATCH row (date)": 20,
    "2a POST files (1 measurement)": 20,
    "2b POST files (1 image)": 20,
    "9 POST decisions (naming_rule)": 60,
    "10a PATCH options (include_existing)": 60,
    "11 PATCH options (date change)": 60,
    "13 POST file decision (keep)": 40,
    "14 PATCH row (word)": 30,
}
BUILD_BOUND = 40
ANALYSES = 80
UNFILED = 20
PAGES = 15
PER_PAGE = 10
ELEMENTS = (
    "Fe Ca Cu Pb Hg Zn Mn Ti Si Al K S Cl Sn".split()
)  # fmt: skip
TABLE_LINES = 142
EXPORT_LINES = 95
UUID_RE = re.compile(
    r"'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'"
)
STRING_RE = re.compile(r"'(?:[^']|'')*'")
IN_RE = re.compile(r"IN \([^)]*\)", re.IGNORECASE)
NUMBER_RE = re.compile(r"(?<![\w.\"])-?\d+(?:\.\d+)?(?![\w\"])")
SPACE_RE = re.compile(r"\s+")


def shape(sql):
    sql = UUID_RE.sub("?", sql)
    sql = STRING_RE.sub("?", sql)
    sql = IN_RE.sub("IN (?)", sql)
    sql = NUMBER_RE.sub("?", sql)
    return SPACE_RE.sub(" ", sql).strip()


def mca(page, number):
    generator = random.Random(page * 100 + number)
    return elio_mca([generator.randint(1, 999) for _ in range(60)])


def table_xlsx():
    book = Workbook()
    sheet = book.active
    sheet.append(["Code", "Folio", "Zone", "Date", "Prélèvement", "Technique"])
    for n in range(TABLE_LINES):
        page = n % PAGES + 1
        sheet.append(
            [
                f"X{n % PER_PAGE + 1:02d}",
                f"{page}v",
                f"zone {n}",
                f"2026-02-{n % 3 + 10}",
                "oui" if n % 2 else "",
                "XRF",
            ]
        )
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def annotate_export():
    lines = []
    for n in range(EXPORT_LINES):
        page = n % PAGES + 1
        fields = {
            "Name": f"XRF_{n % PER_PAGE + 1:02d}",
            "Identifier": f"{page}v",
            "X": f"{100 + n}.0",
            "Y": f"{200 + n}.5",
        }
        if n % 2:
            fields.update(Type="rectangle", W="50.0", H="30.0")
        lines.append(line(**fields))
    return export_bytes(lines)


class ScaleMeasure(prepared.PrepareCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.big_document = cls.new_resource("document", "Scale manuscript")
        cls.big_project = cls.new_resource("project", "Scale campaign")
        cls.tile(cls.big_project, "studied_object", cls.refs(cls.big_document))
        components = {}
        unfiled_pages = range(PAGES + 1, PAGES + 1 + UNFILED // PER_PAGE)
        for page in (*range(1, PAGES + 1), *unfiled_pages):
            comp = cls.new_resource("component", f"f. {page}v")
            cls.tile(
                comp, "item_visual_is_part_of_document", cls.refs(cls.big_document)
            )
            components[page] = comp
        cls.analyses = []
        for n in range(ANALYSES):
            page = n // PER_PAGE + 1
            if n >= ANALYSES - UNFILED:
                page = PAGES + 1 + (n - (ANALYSES - UNFILED)) // PER_PAGE
            analysis = cls.new_resource(
                "analysis", f"X{n % PER_PAGE + 1:02d} - f{page}v"
            )
            cls.tile(analysis, "component_observed", cls.refs(components[page]))
            cls.tile(analysis, "analysis_technique_used", [cls.technique_entry("xrf")])
            if n % 2 == 0:
                cls.tile(analysis, "analysis_by_project", cls.refs(cls.big_project))
            cls.analyses.append(analysis)

    def setUp(self):
        super().setUp()
        self.client.force_login(self.editor)
        self.records = []

    def url(self, route, run=None, **kwargs):
        if run is not None:
            kwargs = {"run_id": run.id, **kwargs}
        return reverse(f"api-analysis-{route}", kwargs=kwargs or None)

    def record(self, name, call):
        with CaptureQueriesContext(connection) as captured:
            start = time.perf_counter()
            result = call()
            elapsed = (time.perf_counter() - start) * 1000
        shapes = collections.Counter(shape(q["sql"]) for q in captured.captured_queries)
        response = result if hasattr(result, "status_code") else None
        entry = {
            "name": name,
            "status": response.status_code if response is not None else "-",
            "sql": len(captured),
            "ms": elapsed,
            "bytes": len(response.content) if response is not None else "-",
            "shapes": shapes.most_common(3),
        }
        self.records.append(entry)
        return result

    def send(self, method, url, body=None):
        return getattr(self.client, method)(
            url,
            json.dumps(body) if body is not None else "",
            content_type="application/json",
        )

    def test_measure_sql_per_call(self):
        created = self.record(
            "1 POST runs",
            lambda: self.send(
                "post",
                self.url("run-create"),
                {
                    "workflow_id": str(uuid.uuid4()),
                    "document_id": str(self.big_document.pk),
                    "project_id": str(self.big_project.pk),
                    "language": "en",
                    "options": {"date_start": "2026-02-10", "date_end": "2026-02-12"},
                },
            ),
        )
        run = MeasurementRun.objects.get(pk=created.json()["run"]["id"])

        measure_names = [
            f"S1_f{page}v_X{number:02d}.mca"
            for page in range(1, PAGES + 1)
            for number in range(1, PER_PAGE + 1)
        ]
        image_names = [
            (f"cartes{folder}", f"S1_f{folder}v_map{folder}-{element}.png")
            for folder in (1, 2)
            for element in ELEMENTS
        ]

        def page_of(name):
            return int(re.search(r"_f(\d+)v_", name).group(1))

        self.record(
            "2a POST files (1 measurement)",
            lambda: self.client.post(
                self.url("files", run),
                {
                    "files": SimpleUploadedFile(
                        measure_names[0], mca(1, 1), "application/octet-stream"
                    )
                },
            ),
        )
        folder, name = image_names[0]
        self.record(
            "2b POST files (1 image)",
            lambda: self.client.post(
                self.url("files", run),
                {
                    "files": SimpleUploadedFile(name, b"\x89PNG-0", "image/png"),
                    "paths": folder,
                },
            ),
        )
        for name in measure_names[1:]:
            number = int(name[-6:-4])
            result = batch_intake.accept(
                run, name, "", io.BytesIO(mca(page_of(name), number))
            )
            self.assertIsInstance(result, MeasurementItem, result)
        for count, (folder, name) in enumerate(image_names[1:], 1):
            result = batch_intake.accept(
                run, name, folder, io.BytesIO(b"\x89PNG-%d" % count)
            )
            self.assertIsInstance(result, MeasurementItem, result)
        for name, data in (
            ("points.xlsx", table_xlsx()),
            ("export.csv", annotate_export()),
        ):
            result = batch_intake.accept(run, name, "", io.BytesIO(data))
            self.assertIsInstance(result, MeasurementItem, result)

        build = {}
        real_build = rows.build_rows

        def timed_build(target, cards=None):
            with CaptureQueriesContext(connection) as captured:
                start = time.perf_counter()
                real_build(target, cards)
                build["ms"] = (time.perf_counter() - start) * 1000
            build["sql"] = len(captured)
            build["shapes"] = collections.Counter(
                shape(q["sql"]) for q in captured.captured_queries
            ).most_common(3)

        def prepare_all():
            with mock.patch.object(intake, "current_app"):
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.post(self.url("prepare", run))
            with mock.patch.object(rows, "build_rows", timed_build):
                while prepare.prepare_run(run):
                    pass
            run.refresh_from_db()
            return response

        self.record("3 prepare (pipeline + build_rows)", prepare_all)
        self.assertEqual(run.state, "review")
        self.records.insert(
            len(self.records),
            {
                "name": "3b of which build_rows",
                "status": "-",
                "sql": build["sql"],
                "ms": build["ms"],
                "bytes": "-",
                "shapes": build["shapes"],
            },
        )

        sources = MeasurementItem.objects.filter(
            run=run, nature__in=("table", "annotations")
        )
        self.assertEqual(sources.count(), 2)
        self.assertEqual({i.state for i in sources}, {"prepared"})
        claimed = {
            claim["source"]
            for row in AnalysisRow.objects.filter(run=run)
            for cell in row.cells.values()
            for claim in cell["claims"]
        }
        self.assertLessEqual({"table", "annotations"}, claimed)
        rows_before = AnalysisRow.objects.filter(run=run).count()

        self.record("4 GET run", lambda: self.client.get(self.url("run", run)))
        listing = self.record(
            "5 GET rows", lambda: self.client.get(self.url("rows", run))
        )
        row_list = listing.json()["rows"]
        row_id = row_list[0]["id"]
        self.record(
            "6 GET one row with claims",
            lambda: self.client.get(f"{self.url('rows', run)}?row={row_id}&claims=1"),
        )
        self.record(
            "7 PATCH row (date)",
            lambda: self.send(
                "patch",
                self.url("row", run, row_id=row_id),
                {"field": "date", "value": "2026-02-11"},
            ),
        )
        decide = self.record(
            "8 GET to-decide", lambda: self.client.get(self.url("to-decide", run))
        )
        pending = decide.json()["items"]
        self.record(
            "9 POST decisions (naming_rule)",
            lambda: self.send(
                "post",
                self.url("decisions", run),
                {"kind": "naming_rule", "key": "files", "action": "confirm"},
            ),
        )
        self.record(
            "10a PATCH options (include_existing)",
            lambda: self.send(
                "patch", self.url("options", run), {"include_existing": True}
            ),
        )
        self.assertEqual(
            AnalysisRow.objects.filter(run=run).count(), rows_before + UNFILED
        )
        self.record(
            "10b GET rows (with existing)",
            lambda: self.client.get(self.url("rows", run)),
        )
        self.record(
            "11 PATCH options (date change)",
            lambda: self.send(
                "patch",
                self.url("options", run),
                {"date_start": "2026-03-01", "date_end": "2026-03-05"},
            ),
        )
        blank = MeasurementItem.objects.create(
            run=run,
            origin="upload",
            source_name="S1_f12v_X03_blank.mca",
            sha256="b" * 64,
            size=1,
            nature="measure",
            state="prepared",
            outcome="csv",
            decision="ready",
            cause="name_alert",
            touched_at=timezone.now(),
        )
        self.record(
            "13 POST file decision (keep)",
            lambda: self.send(
                "post",
                self.url("file-decisions", run),
                {"items": [str(blank.id)], "action": "keep"},
            ),
        )
        self.record(
            "14 PATCH row (word)",
            lambda: self.send(
                "patch",
                self.url("row", run, row_id=row_id),
                {"field": "word", "value": "Lettrine"},
            ),
        )
        self.record("12 GET settings", lambda: self.client.get(self.url("settings")))

        facts = {
            "analyses on the document": ANALYSES,
            "measurement files": len(measure_names),
            "images": len(image_names),
            "table lines": TABLE_LINES,
            "annotation lines": EXPORT_LINES,
            "items in the run": MeasurementItem.objects.filter(run=run).count(),
            "rows built (before include_existing)": len(row_list),
            "rows now": AnalysisRow.objects.filter(run=run).count(),
            "to decide (first listing)": len(pending),
            "ru_maxrss (KB)": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        }

        for entry in self.records:
            if entry["status"] != "-":
                self.assertTrue(200 <= entry["status"] < 300, entry["name"])
        path = os.environ.get("ANALYSIS_SCALE_REPORT")
        if path:
            self.write_report(path, facts)
        found = {e["name"]: e["sql"] for e in self.records}
        for name, bound in BOUNDS.items():
            self.assertLessEqual(found[name], bound, name)
        self.assertLessEqual(build["sql"], BUILD_BOUND, "build_rows")

    def write_report(self, path, facts):
        commit = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        ).stdout.strip()
        out = [
            "# SQL per call, analysis campaign API",
            "",
            f"Commit: {commit}",
            "",
            "## Data",
            "",
        ]
        out += [f"- {key}: {value}" for key, value in facts.items()]
        out += [
            "",
            "## Calls",
            "",
            "| call | status | SQL | ms | bytes |",
            "|---|---|---|---|---|",
        ]
        for e in self.records:
            out.append(
                f"| {e['name']} | {e['status']} | {e['sql']} | {e['ms']:.0f} | {e['bytes']} |"
            )
        out += ["", "## Most repeated query shapes", ""]
        for e in self.records:
            out.append(f"### {e['name']}")
            out.append("")
            for sql, count in e["shapes"]:
                out.append(f"- {count} x `{sql[:400]}`")
            out.append("")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(out))
