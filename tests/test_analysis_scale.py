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

from manuspectrum.analysis_batches import geometry
from manuspectrum.analysis_batches import intake as batch_intake
from manuspectrum.analysis_batches import rows
from manuspectrum.measurement_files import intake, prepare
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from tests import test_measurement_prepare as prepared
from tests.measurement_fixtures import elio_mca
from tests.test_analysis_geometry import manifest_of
from tests.test_analysis_source_annotate_on import export_bytes, line
from tests.test_analysis_targets import offer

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
BULK_ROWS = 100
PAGE_CANVASES = 300
WRITTEN_ROWS = 80
"""Rows of the written run the report is measured on (the Analyses of the fixture, one each)."""
# Measured on the manuscript-sized campaign, process memos warm, + 15 %.
ROUTE_BOUNDS = {
    "GET fields": 14,
    "GET settings": 9,
    "GET techniques?family=": 4,
    "GET tables": 7,
    "GET targets": 14,
    "GET files (page 1)": 9,
    "GET document-manifest": 7,
    "GET workbook": 9,
    "GET files?row=": 8,
    "GET rows?row=&claims=1": 7,
    "PATCH rows (note, 100 rows)": 17,
    "PATCH rows (word, 100 rows)": 28,
    "GET pages (150 to 300 canvases)": 6,
    "POST placements (50 to 100 items)": 30,
    "POST rows": 13,
    "DELETE rows/<id>": 14,
    "POST decisions (component, pending)": 41,
    "POST decisions (component, decided again)": 40,
    "GET to-decide (with decided)": 7,
    "GET plan (a named difference)": 50,
    "GET report (written)": 18,
    "GET report?format=csv (written)": 15,
    "POST undo (nothing written)": 22,
    "GET report (undone)": 7,
}
GROWS = {
    "POST undo (nothing written)": "one DELETE per 100 items and per 100 rows (Django's delete_batch); a run holds at most run_files files",
}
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


def campaign_names(divisor=1):
    """The measurement and image names of a campaign of ``1 / divisor`` of the manuscript."""
    measures = [
        f"S1_f{page}v_X{number:02d}.mca"
        for page in range(1, PAGES + 1)
        for number in range(1, PER_PAGE + 1)
    ]
    images = [
        (f"cartes{folder}", f"S1_f{folder}v_map{folder}-{element}.png")
        for folder in (1, 2)
        for element in ELEMENTS
    ]
    return measures[: len(measures) // divisor], images[: len(images) // divisor]


def table_xlsx(lines=TABLE_LINES):
    book = Workbook()
    sheet = book.active
    sheet.append(["Code", "Folio", "Zone", "Date", "Prélèvement", "Technique"])
    for n in range(lines):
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


def annotate_export(count=EXPORT_LINES):
    lines = []
    for n in range(count):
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
        cls.other_operator = cls.new_resource("person", "Other, A.")
        offer(cls, ("analysis", "performed_by_actor"), "person", "group")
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
            cls.tile(analysis, "performed_by_actor", cls.refs(cls.operator))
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

    def deposit(self, run, divisor, skip=0):
        """Deposit a campaign of ``1 / divisor`` of the manuscript, its two table files included, from the *skip*-th measurement and image on."""
        measures, images = campaign_names(divisor)
        for name in measures[skip:]:
            page, number = int(name.split("_f")[1].split("v")[0]), int(name[-6:-4])
            result = batch_intake.accept(run, name, "", io.BytesIO(mca(page, number)))
            self.assertIsInstance(result, MeasurementItem, result)
        for count, (folder, name) in enumerate(images[skip:], skip):
            result = batch_intake.accept(
                run, name, folder, io.BytesIO(b"\x89PNG\r\n\x1a\n-%d" % count)
            )
            self.assertIsInstance(result, MeasurementItem, result)
        for name, data in (
            ("points.xlsx", table_xlsx(TABLE_LINES // divisor)),
            ("export.csv", annotate_export(EXPORT_LINES // divisor)),
        ):
            result = batch_intake.accept(run, name, "", io.BytesIO(data))
            self.assertIsInstance(result, MeasurementItem, result)

    def prepare_all(self, run, build_rows=None):
        """``POST prepare``, then the pipeline run in this process; *build_rows* replaces ``rows.build_rows`` while it runs."""
        with mock.patch.object(intake, "current_app"):
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(self.url("prepare", run))
        with mock.patch.object(rows, "build_rows", build_rows or rows.build_rows):
            while prepare.prepare_run(run):
                pass
        run.refresh_from_db()
        return response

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

        measure_names, image_names = campaign_names()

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
                    "files": SimpleUploadedFile(
                        name, b"\x89PNG\r\n\x1a\n-0", "image/png"
                    ),
                    "paths": folder,
                },
            ),
        )
        self.deposit(run, 1, skip=1)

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

        self.record(
            "3 prepare (pipeline + build_rows)",
            lambda: self.prepare_all(run, timed_build),
        )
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

    def counted(self, found, name, call):
        with CaptureQueriesContext(connection) as captured:
            result = call()
        found[name] = len(captured)
        status = getattr(result, "status_code", None)
        self.assertTrue(status is None or 200 <= status < 300, (name, status))
        return result

    def route_counts(self, divisor):
        """The SQL count of each route of ``ROUTE_BOUNDS`` on a campaign of ``1 / divisor`` of the manuscript."""
        found = {}
        created = self.send(
            "post",
            self.url("run-create"),
            {
                "workflow_id": str(uuid.uuid4()),
                "document_id": str(self.big_document.pk),
                "project_id": str(self.big_project.pk),
                "language": "en",
                "options": {"date_start": "2026-02-10", "date_end": "2026-02-12"},
            },
        )
        run = MeasurementRun.objects.get(pk=created.json()["run"]["id"])
        self.deposit(run, divisor)
        self.prepare_all(run)
        self.assertEqual(run.state, "review")
        get = self.client.get
        for name, path, query in (
            ("GET fields", self.url("fields"), ""),
            ("GET settings", self.url("settings"), ""),
            ("GET techniques?family=", self.url("techniques"), "?family=xrf"),
            ("GET tables", self.url("tables", run), ""),
            ("GET targets", self.url("targets", run), ""),
            ("GET files (page 1)", self.url("files", run), ""),
            ("GET document-manifest", self.url("document-manifest", run), ""),
            ("GET workbook", self.url("workbook", run), ""),
        ):
            self.counted(found, name, lambda: get(path + query))
        listing = get(self.url("rows", run)).json()["rows"]
        self.assertGreaterEqual(len(listing), BULK_ROWS // divisor)
        row_id = next(r["id"] for r in listing if r["files"])
        self.counted(
            found,
            "GET files?row=",
            lambda: get(f"{self.url('files', run)}?row={row_id}"),
        )
        self.counted(
            found,
            "GET rows?row=&claims=1",
            lambda: get(f"{self.url('rows', run)}?row={row_id}&claims=1"),
        )
        ids = [r["id"] for r in listing[: BULK_ROWS // divisor]]
        self.counted(
            found,
            "PATCH rows (note, 100 rows)",
            lambda: self.send(
                "patch",
                self.url("rows", run),
                {"rows": ids, "field": "note", "value": "checked"},
            ),
        )
        self.counted(
            found,
            "PATCH rows (word, 100 rows)",
            lambda: self.send(
                "patch",
                self.url("rows", run),
                {"rows": ids, "field": "word", "value": "Lettrine"},
            ),
        )
        self.pages_and_placements(found, run, ids, divisor)
        added = self.counted(
            found, "POST rows", lambda: self.send("post", self.url("rows", run), {})
        )
        self.counted(
            found,
            "DELETE rows/<id>",
            lambda: self.client.delete(
                self.url("row", run, row_id=added.json()["row"]["id"])
            ),
        )
        pending = get(self.url("to-decide", run)).json()["items"]
        group = next(i["key"] for i in pending if i["kind"] == "component")
        for name in (
            "POST decisions (component, pending)",
            "POST decisions (component, decided again)",
        ):
            self.counted(
                found,
                name,
                lambda: self.send(
                    "post",
                    self.url("decisions", run),
                    {"kind": "component", "key": group, "action": "document"},
                ),
            )
        answer = self.counted(
            found,
            "GET to-decide (with decided)",
            lambda: get(self.url("to-decide", run)),
        )
        self.assertTrue(answer.json()["decided"])
        self.send(
            "patch",
            self.url("options", run),
            {
                "include_existing": True,
                "operators": [str(self.other_operator.pk)],
            },
        )
        planned = self.counted(
            found, "GET plan (a named difference)", lambda: get(self.url("plan", run))
        )
        named = [
            d
            for r in planned.json()["rows"]
            for d in r["differences"]
            if d["field"] == "operators"
        ]
        self.assertTrue(named and named[0]["stored_names"][0])
        self.counted(
            found,
            "POST undo (nothing written)",
            lambda: self.send("post", self.url("undo", run)),
        )
        run.refresh_from_db()
        self.assertEqual(run.state, "undone")
        self.counted(found, "GET report (undone)", lambda: get(self.url("report", run)))
        written = self.written_run(WRITTEN_ROWS // divisor)
        self.counted(
            found, "GET report (written)", lambda: get(self.url("report", written))
        )
        self.counted(
            found,
            "GET report?format=csv (written)",
            lambda: get(self.url("report", written) + "?format=csv"),
        )
        return found

    def pages_and_placements(self, found, run, ids, divisor):
        """The counts of ``GET pages`` on a manifest of 300 (or 150) canvases and of ``POST placements`` for *ids*, then the positions taken away again."""
        canvases = PAGE_CANVASES // divisor
        manifest = manifest_of(canvases)
        place = [
            {
                "row": row_id,
                "position": {
                    "image": "https://h/iiif/3/p1",
                    "width": 100,
                    "height": 200,
                    "shape": "point",
                    "x": 5,
                    "y": 6,
                },
            }
            for row_id in ids
        ]
        with (
            mock.patch.object(
                geometry, "_stored_manifest", return_value=("https://h/m", manifest)
            ),
            mock.patch.object(
                geometry,
                "document_canvases",
                return_value=("https://h/m", geometry.canvases_of(manifest)),
            ),
        ):
            self.counted(
                found,
                "GET pages (150 to 300 canvases)",
                lambda: self.client.get(self.url("pages", run)),
            )
            answer = self.counted(
                found,
                "POST placements (50 to 100 items)",
                lambda: self.send(
                    "post", self.url("placements", run), {"items": place}
                ),
            )
        self.assertEqual(answer.status_code, 200, answer.content)
        for item in place:
            item["position"] = None
        self.send("post", self.url("placements", run), {"items": place})

    def written_run(self, count):
        """A run in ``written`` whose *count* rows each created one stored Analysis, as their journals say."""
        run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=self.big_document.pk,
            project_id=self.big_project.pk,
            language="en",
            kind="analyses",
            state="written",
        )
        for position, analysis in enumerate(self.analyses[:count]):
            AnalysisRow.objects.create(
                run=run,
                position=position,
                key=f"written-{position}",
                origin="sources",
                cells={
                    "code": {"value": f"X{position}", "claims": []},
                    "technique": {"value": "xrf", "claims": []},
                },
                state="written",
                written={
                    "action": "create",
                    "resources": [{"model": "analysis", "id": str(analysis.pk)}],
                },
            )
        return run

    def snapshot(self, run):
        """What the person sees of *run*: each row's cells (value, degree, conflict) by key, and the items to decide by kind and key."""
        return {
            "rows": {
                r.key: (
                    r.kind,
                    {
                        f: (c["value"], c["degree"], c["conflict"])
                        for f, c in r.cells.items()
                    },
                )
                for r in AnalysisRow.objects.filter(run=run)
            },
            "to_decide": sorted(
                (d.kind, d.key, len(d.rows)) for d in rows.to_decide(run)
            ),
        }

    def test_the_workbook_dropped_back_changes_nothing(self):
        created = self.send(
            "post",
            self.url("run-create"),
            {
                "workflow_id": str(uuid.uuid4()),
                "document_id": str(self.big_document.pk),
                "project_id": str(self.big_project.pk),
                "language": "en",
                "options": {"date_start": "2026-02-10", "date_end": "2026-02-12"},
            },
        )
        run = MeasurementRun.objects.get(pk=created.json()["run"]["id"])
        self.deposit(run, 1)
        self.prepare_all(run)
        self.assertEqual(run.state, "review")
        before = self.snapshot(run)
        self.assertGreater(len(before["rows"]), BULK_ROWS)
        answer = self.client.get(self.url("workbook", run))
        self.assertEqual(answer.status_code, 200)
        result = batch_intake.accept(
            run, "campaign.xlsx", "", io.BytesIO(answer.content)
        )
        self.assertIsInstance(result, MeasurementItem, result)
        self.prepare_all(run)
        self.assertEqual(run.state, "review")
        item = MeasurementItem.objects.get(pk=result.pk)
        self.assertEqual((item.nature, item.state), ("table", "prepared"))
        after = self.snapshot(run)
        self.assertEqual(len(after["rows"]), len(before["rows"]))
        self.assertEqual(after["to_decide"], before["to_decide"])
        self.assertEqual(set(after["rows"]), set(before["rows"]))
        checkbox = any(
            cells.get("sample", (None,))[0] is True
            for _, cells in before["rows"].values()
        )
        for key, (kind, cells) in after["rows"].items():
            was = before["rows"][key]
            self.assertEqual(kind, was[0], key)
            for field, cell in cells.items():
                if field in was[1]:
                    self.assertEqual(cell, was[1][field], (key, field))
                else:
                    added = field == "file" or (
                        (field, cell[0]) == ("sample", False) and checkbox
                    )
                    self.assertTrue(added, (key, field, cell))
            self.assertEqual(set(was[1]) - set(cells), set(), key)
        written = {
            claim["locator"].split("!")[0]
            for r in AnalysisRow.objects.filter(run=run)
            for c in r.cells.values()
            for claim in c["claims"]
        }
        self.assertIn("campaign.xlsx", written)

    def test_bounds_of_the_routes_the_screens_use(self):
        self.route_counts(
            2
        )  # process memos (graphs, lists, permissions) warm before counting
        full, half = self.route_counts(1), self.route_counts(2)
        report = os.environ.get("ANALYSIS_SCALE_ROUTES")
        if report:
            with open(report, "w", encoding="utf-8") as handle:
                for name in ROUTE_BOUNDS:
                    handle.write(f"{name}\t{full[name]}\t{half[name]}\n")
        for name, bound in ROUTE_BOUNDS.items():
            self.assertLessEqual(full[name], bound, name)
            if name not in GROWS:
                self.assertEqual(full[name], half[name], f"{name} grows with the rows")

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
