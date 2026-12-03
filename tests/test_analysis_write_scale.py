"""The cost of writing an analyses campaign of the size of one manuscript.

142 rows over 12 component groups (6 created, 4 existing, 2 on the Document), 20
sampled rows over 8 spots, 30 rows that complete one of 80 stored analyses, 60
rows with a position on 15 pages, one file per row. The images are not read
(frames patched) and the index is mocked: the counts are database queries.

``ANALYSIS_SCALE_REPORT=<path>`` writes the measures as Markdown.

Usage:
    python manage.py test tests.test_analysis_write_scale --settings=ms82_test_settings --noinput
"""

import collections
import json
import os
import re
import statistics
import subprocess
import time
import tracemalloc
from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from manuspectrum.analysis_batches import geometry, plan, publish, undo, writer
from manuspectrum.models import AnalysisRow, MeasurementItem, MeasurementRun
from tests.test_analysis_plan import CANVAS, MANIFEST, position
from tests.test_analysis_scale import shape as sql_shape
from tests.test_analysis_undo import UndoCase

ROWS = 142
GROUPS = 12
CREATED_GROUPS, EXISTING_GROUPS = 6, 4
SAMPLED_GROUPS = (0, 1)
POINTS_PER_GROUP = 4
STORED = 80
COMPLETED = 30
PAGES = 15
EXTRA_COMPONENTS = 3
SMALL = 20

TILE_SAVE_BOUNDS = {  # ANALYSIS_BATCH_BULK_WRITE off: the maximum measured over the campaign plus at most 15 %, by call
    "plan (GET, 20 rows)": 50,
    "plan (GET, 142 rows)": 50,
    "write_row, new row, no zone": 280,
    "write_row, new row with a zone": 300,
    "write_row, new row with a sample": 390,
    "write_row, new row with a sample and a zone": 415,
    "write_row, completed row": 80,
    "write_row, first row of a created group": 570,
    "write_run, one chunk of 5 rows": 1950,
    "undo, one created row": 54,
    "undo, one completed row": 75,
    "publish, 5 created resources": 90,
}
BULK_BOUNDS = {  # ANALYSIS_BATCH_BULK_WRITE on, same rule
    "plan (GET, 20 rows)": 50,
    "plan (GET, 142 rows)": 50,
    "write_row, new row, no zone": 63,
    "write_row, new row with a zone": 134,
    "write_row, new row with a sample": 96,
    "write_row, new row with a sample and a zone": 209,
    "write_row, completed row": 80,
    "write_row, first row of a created group": 271,
    "write_run, one chunk of 5 rows": 769,
    "undo, one created row": 54,
    "undo, one completed row": 75,
    "publish, 5 created resources": 90,
}
SQL_VERB = re.compile(r"^\s*(\w+)")
SQL_TABLE = re.compile(r'\b(?:FROM|INTO|UPDATE|JOIN)\s+"?([A-Za-z0-9_]+)"?', re.I)


def shape_of(sql):
    """``VERB table`` of a statement (``SELECT ... FOR UPDATE`` marked), the unit of the breakdown."""
    verb = SQL_VERB.match(sql).group(1).upper()
    if verb in ("SAVEPOINT", "RELEASE", "ROLLBACK", "SET", "SHOW"):
        return verb
    table = SQL_TABLE.search(sql)
    lock = " FOR UPDATE" if re.search(r"\bFOR (NO KEY )?UPDATE\b", sql, re.I) else ""
    return f"{verb}{lock} {table.group(1) if table else '(no table)'}"


def shapes(queries):
    return collections.Counter(shape_of(q["sql"]) for q in queries)


class CampaignScale(UndoCase):
    """The campaign written with the tiles of created resources in bulk (``ANALYSIS_BATCH_BULK_WRITE`` on); ``CampaignScaleTileSave`` repeats it with the switch off."""

    BULK = True
    BOUNDS = BULK_BOUNDS

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.stored_analyses = []
        for n in range(STORED):
            analysis = cls.new_resource("analysis", f"S{n:02d} - f12v")
            cls.tile(analysis, "component_observed", cls.refs(cls.document))
            if n % 2 == 0:
                cls.tile(analysis, "analysis_start_date", "2025-11-03")
            cls.stored_analyses.append(analysis)
        cls.stored_components = [cls.part]
        for n in range(EXTRA_COMPONENTS):
            component = cls.new_resource("component", f"Stored component {n}")
            cls.tile(
                component, "item_visual_is_part_of_document", cls.refs(cls.document)
            )
            cls.stored_components.append(component)

    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(ANALYSIS_BATCH_BULK_WRITE=self.BULK))
        self.client.force_login(self.user)
        log = collections.deque(connection.queries_log, maxlen=10**6)
        saved = connection.queries_log
        connection.queries_log = log
        self.addCleanup(setattr, connection, "queries_log", saved)
        canvases = [
            {
                "id": f"https://h.example/canvas/{page}v",
                "label": f"f{page}v",
                "image": {
                    "service": self.service(page),
                    "url": None,
                    "width": CANVAS["image"]["width"],
                    "height": CANVAS["image"]["height"],
                },
            }
            for page in range(1, PAGES + 1)
        ]
        patcher = mock.patch.object(
            geometry, "document_canvases", return_value=(MANIFEST, canvases)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def service(page):
        return f"https://h.example/iiif/3/f{page}v.tif"

    def folio(self, group):
        return f"{group + 1}v"

    def choices(self):
        found = {}
        for group in range(GROUPS):
            key = f"{self.folio(group)}|w{group}"
            if group < CREATED_GROUPS:
                found[key] = {
                    "action": "create",
                    "name": {"en": f"Initial {group}", "fr": f"Lettrine {group}"},
                    "type": self.type_item,
                    "colour": self.colour_item,
                }
            elif group < CREATED_GROUPS + EXISTING_GROUPS:
                stored = self.stored_components[group - CREATED_GROUPS]
                found[key] = {"action": "existing", "component": str(stored.pk)}
            else:
                found[key] = {"action": "document"}
        return found

    def build_rows(self, run, count=ROWS):
        """The campaign's rows in position order; returns the list of ``(row, kind)``."""
        completed = set(range(2, ROWS, 5)) | {ROWS - 2, ROWS - 1}
        recognised = iter(self.stored_analyses[::2][:COMPLETED])
        zoned = iter(range(1, 5))
        built, new = [], 0
        for index in range(count):
            if index in completed:
                cells = {"code": f"S{index:03d}", "folio": "12v", "technique": "xrf"}
                if next(zoned, None):
                    cells["position"] = self.where(index)
                row = self.row(run, analysis_id=next(recognised).pk, **cells)
                built.append((row, "completed"))
                continue
            group = new % GROUPS
            cells = {
                "code": f"X{index:03d}",
                "technique": "xrf",
                "folio": self.folio(group),
                "word": f"w{group}",
            }
            if group in SAMPLED_GROUPS:
                cells.update(
                    sample=True, point=f"pt{(new // GROUPS) % POINTS_PER_GROUP}"
                )
            if new % 2 == 0:
                cells["position"] = self.where(index)
            built.append((self.new_row(run, **cells), "new"))
            new += 1
        return built

    def where(self, index):
        page = index % PAGES + 1
        return position(x=100 + index, y=200 + index, image=self.service(page))

    def run_of_campaign(self, state):
        run = self.run_of(components=self.choices())
        MeasurementRun.objects.filter(pk=run.pk).update(state=state)
        run.refresh_from_db()
        return run

    def count(self, call):
        with CaptureQueriesContext(connection) as captured:
            start = time.perf_counter()
            result = call()
            elapsed = time.perf_counter() - start
        return result, len(captured), elapsed, captured.captured_queries

    def plan_queries(self, run):
        answer, queries, elapsed, _ = self.count(
            lambda: self.client.get(reverse("api-analysis-plan", args=[run.id]))
        )
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json(), queries, elapsed

    def spied(self, owner, name, log):
        real = getattr(owner, name)

        def spy(run, row_id, *args):
            with CaptureQueriesContext(connection) as captured:
                result = real(run, row_id, *args)
            log[str(row_id)] = (
                len(captured),
                shapes(captured.captured_queries),
                collections.Counter(
                    sql_shape(q["sql"]) for q in captured.captured_queries
                ),
            )
            return result

        return mock.patch.object(owner, name, side_effect=spy)

    def kind_of(self, row):
        written = row.written
        models = {made["model"] for made in written["resources"]}
        if written["action"] == "complete":
            return "write_row, completed row"
        zone = "position" in row.cells
        sample = "sample" in models
        if "component" in models:
            return "write_row, first row of a created group"
        return {
            (False, False): "write_row, new row, no zone",
            (True, False): "write_row, new row with a zone",
            (False, True): "write_row, new row with a sample",
            (True, True): "write_row, new row with a sample and a zone",
        }[(zone, sample)]

    def test_the_cost_of_a_manuscript_campaign(self):
        small = self.run_of_campaign("review")
        self.build_rows(small, SMALL)
        big = self.run_of_campaign("review")
        built = self.build_rows(big)
        self.assertEqual(AnalysisRow.objects.filter(run=big).count(), ROWS)
        for row, _ in built:
            self.deposit(row, f"scale-{row.position:03d}.csv")
        self.assertEqual(MeasurementItem.objects.filter(run=big).count(), ROWS)

        found, cold = {}, {}
        for name, run in (("20", small), ("142", big)):
            _, cold[name], _ = self.plan_queries(run)
        body, found["plan (GET, 20 rows)"], _ = self.plan_queries(small)
        self.assertEqual(len(body["rows"]), SMALL)
        body, found["plan (GET, 142 rows)"], plan_ms = self.plan_queries(big)
        counts = body["counts"]
        self.assertEqual(len(body["rows"]), ROWS)
        self.assertEqual(counts["blocked"], 0, counts)
        self.assertEqual(counts["complete"] + counts["nothing"], COMPLETED)
        tracemalloc.start()
        plan.plan_run(big)
        plan_peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()

        MeasurementRun.objects.filter(pk=big.pk).update(state="writing")
        big.refresh_from_db()
        self.run = big
        row_log, chunks, chunk_peak = {}, [], None
        with self.spied(writer, "write_row", row_log):
            start = time.perf_counter()
            rows_ms = None
            with self.commit_at_once():
                while True:
                    ready = AnalysisRow.objects.filter(run=big, state="ready").count()
                    if ready and chunk_peak is None and len(chunks) == 3:
                        tracemalloc.start()
                    with CaptureQueriesContext(connection) as captured:
                        more = writer.write_run(big)
                    if tracemalloc.is_tracing():
                        chunk_peak = tracemalloc.get_traced_memory()[1]
                        tracemalloc.stop()
                    chunks.append(
                        (bool(ready), len(captured), captured.captured_queries)
                    )
                    if (
                        ready
                        and not AnalysisRow.objects.filter(
                            run=big, state="ready"
                        ).exists()
                    ):
                        rows_ms = (time.perf_counter() - start) * 1000
                    if not more:
                        break
        write_ms = (time.perf_counter() - start) * 1000
        big.refresh_from_db()
        self.assertEqual(big.state, "written")
        states = collections.Counter(
            AnalysisRow.objects.filter(run=big).values_list("state", flat=True)
        )
        self.assertEqual(states, {"written": ROWS})
        self.assertEqual(
            MeasurementItem.objects.filter(run=big, state="written").count(), ROWS
        )

        by_kind = collections.defaultdict(list)
        firsts = {}
        for row in AnalysisRow.objects.filter(run=big).order_by("position"):
            label = self.kind_of(row)
            queries, breakdown, repeated = row_log[str(row.pk)]
            by_kind[label].append(queries)
            firsts.setdefault(label, (breakdown, repeated))
        for label, counts in by_kind.items():
            found[label] = max(counts)
            half = len(counts) // 2
            if half:
                self.assertLessEqual(
                    statistics.mean(counts[half:]),
                    statistics.mean(counts[:half]) * 1.05,
                    f"{label}: the count grows along the campaign {counts}",
                )
        row_chunks = [q for is_rows, q, _ in chunks if is_rows]
        file_chunks = [q for is_rows, q, _ in chunks if not is_rows]
        found["write_run, one chunk of 5 rows"] = max(row_chunks)

        undo_log = {}
        MeasurementRun.objects.filter(pk=big.pk).update(state="undoing")
        big.refresh_from_db()
        start = time.perf_counter()
        with self.spied(undo, "_undo_row", undo_log), self.commit_at_once():
            while undo.undo_run(big):
                pass
        undo_ms = (time.perf_counter() - start) * 1000
        big.refresh_from_db()
        self.assertEqual(big.state, "undone")
        undone = collections.defaultdict(list)
        for row in AnalysisRow.objects.filter(run=big):
            label = (
                "undo, one completed row"
                if row.written["action"] == "complete"
                else "undo, one created row"
            )
            undone[label].append(undo_log[str(row.pk)][0])
        for label in undone:
            found[label] = max(undone[label])

        self.campaign()
        _, found["publish, 5 created resources"], _, _ = self.count(
            lambda: publish.publish(self.run, self.user)
        )

        self.report(
            found=found,
            by_kind=by_kind,
            undone=undone,
            firsts=firsts,
            row_chunks=row_chunks,
            file_chunks=file_chunks,
            timings={
                "plan_run (GET plan, 142 rows)": plan_ms * 1000,
                "write, rows only": rows_ms,
                "write, rows then files": write_ms,
                "undo, whole campaign": undo_ms,
            },
            peaks={"plan_run": plan_peak, "one chunk of 5 rows": chunk_peak},
            cold=cold,
            facts={
                "rows": ROWS,
                "component groups": GROUPS,
                "sampled rows": sum("sample" in r.cells for r, _ in built),
                "rows that complete a stored analysis": COMPLETED,
                "stored analyses on the Document": STORED,
                "rows with a position": sum("position" in r.cells for r, _ in built),
                "files": ROWS,
                "plan counts": counts,
            },
        )
        for name, bound in self.BOUNDS.items():
            self.assertLessEqual(found[name], bound, name)
        self.assertEqual(found["plan (GET, 20 rows)"], found["plan (GET, 142 rows)"])

    def test_the_second_and_the_last_row_of_a_chunk_cost_the_same(self):
        run = self.writing(components=self.create_component())
        self.run = run
        rows = [
            self.new_row(run, code=f"Y{n}", word="lettrine", position=self.where(n))
            for n in range(5)
        ]
        log = {}
        with self.spied(writer, "write_row", log), self.commit_at_once():
            self.assertTrue(writer.write_run(run, chunk=5))
        counts = [log[str(row.pk)][0] for row in rows]
        self.assertEqual(counts[1], counts[4], counts)
        self.assertLess(counts[1], counts[0])
        self.assertTrue(counts[0] > 0 and run.state == "writing")

    def report(self, **data):
        """Write this mode's measures next to ``ANALYSIS_SCALE_REPORT`` (``<name>.bulk.json`` or ``<name>.tile-save.json``); once both exist, render the Markdown report."""
        path = os.environ.get("ANALYSIS_SCALE_REPORT")
        if not path:
            return
        series = {**data["by_kind"], **data["undone"]}
        record = {
            "bounds": self.BOUNDS,
            "found": data["found"],
            "series": {k: list(v) for k, v in series.items()},
            "timings": data["timings"],
            "peaks": data["peaks"],
            "facts": data["facts"],
            "row_chunks": data["row_chunks"],
            "file_chunks": data["file_chunks"],
            "breakdowns": {
                label: [[n, c] for n, c in breakdown.most_common(15)]
                for label, (breakdown, _) in data["firsts"].items()
            },
            "repeated": {
                label: [[n[:300], c] for n, c in repeated.most_common(8)]
                for label, (_, repeated) in data["firsts"].items()
            },
            "plan_cold": data["cold"],
        }
        stem = path[: -len(".md")] if path.endswith(".md") else path
        mode = "bulk" if self.BULK else "tile-save"
        with open(f"{stem}.{mode}.json", "w", encoding="utf-8") as handle:
            json.dump(record, handle, indent=1)
        if all(os.path.exists(f"{stem}.{m}.json") for m in ("bulk", "tile-save")):
            render_report(path, stem)


def render_report(path, stem):
    """The Markdown report from the two JSON records (``tile-save`` is the reference, ``bulk`` the new path)."""
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    ).stdout.strip()
    ref, new = (
        json.load(open(f"{stem}.{mode}.json", encoding="utf-8"))
        for mode in ("tile-save", "bulk")
    )

    def cells(record, name):
        counts = record["series"].get(name)
        if counts:
            return f"{min(counts)} / {statistics.median(counts):.0f} / {max(counts)}"
        return str(record["found"][name])

    out = [
        "# Writing an analyses campaign, tiles in bulk or by Tile.save",
        "",
        f"Commit: {commit} plus the working tree. Images not read, index mocked "
        "(`Resource.index`); queries are those of the database. `Tile.save` is "
        "`ANALYSIS_BATCH_BULK_WRITE` off, bulk is on. Same campaign, same fixtures.",
        "",
        "## The campaign",
        "",
        *[f"- {key}: {value}" for key, value in new["facts"].items()],
        "",
        "## Wall time and memory",
        "",
        "| step | Tile.save, ms | bulk, ms |",
        "|---|---|---|",
        *[
            f"| {k} | {ref['timings'].get(k) or 0:.0f} | {new['timings'].get(k) or 0:.0f} |"
            for k in new["timings"]
        ],
        "",
        "| step | Tile.save, tracemalloc peak (MiB) | bulk (MiB) |",
        "|---|---|---|",
        *[
            f"| {k} | {(ref['peaks'].get(k) or 0) / 2**20:.1f} | {(v or 0) / 2**20:.1f} |"
            for k, v in new["peaks"].items()
        ],
        "",
        "## Queries (min / median / max over the campaign's calls of that kind)",
        "",
        "| call | Tile.save | bulk | pinned bound, Tile.save | pinned bound, bulk |",
        "|---|---|---|---|---|",
        *[
            f"| {name} | {cells(ref, name)} | {cells(new, name)} | "
            f"{ref['bounds'][name]} | {new['bounds'][name]} |"
            for name in new["bounds"]
        ],
        "",
        f"Row chunks, bulk: {len(new['row_chunks'])} calls of `write_run`, queries each: {new['row_chunks']}.",
        f"Row chunks, Tile.save: {ref['row_chunks']}.",
        f"File-phase calls, bulk: {new['file_chunks']}.",
        "",
    ]
    for label in (
        "write_row, new row, no zone",
        "write_row, new row with a zone",
    ):
        if label not in new["breakdowns"]:
            continue
        rows = new["breakdowns"][label]
        out += [
            f"## Queries of one row, bulk: {label[len('write_row, '):]} (top 15 by statement)",
            "",
            "| count | statement |",
            "|---|---|",
            *[f"| {c} | {n} |" for n, c in rows],
            "",
            f"Top 15 total: {sum(c for _, c in rows)}; the row's total is its maximum above.",
            "",
        ]
    label = "write_row, new row, no zone"
    out += [
        "## The statements the bulk row repeats most (parameters folded)",
        "",
        *[f"- {c} x `{n}`" for n, c in new["repeated"].get(label, [])],
        "",
        f"Plan, first call then warm: bulk {new['plan_cold']}, Tile.save {ref['plan_cold']}.",
    ]
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(out) + "\n")


class CampaignScaleTileSave(CampaignScale):
    """The same campaign with ``ANALYSIS_BATCH_BULK_WRITE`` off: the reference."""

    BULK = False
    BOUNDS = TILE_SAVE_BOUNDS
