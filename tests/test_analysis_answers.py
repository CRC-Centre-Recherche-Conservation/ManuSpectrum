"""The server side of the final fix wave of the analyses campaign: matching, rows, decisions, merge."""

import uuid
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from manuspectrum.analysis_batches import merge, rows, settings_store, targets
from manuspectrum.analysis_batches.sources import files
from manuspectrum.analysis_batches.sources.base import Claim, Partial
from manuspectrum.measurement_files import matching
from manuspectrum.models import AnalysisRow, AnalysisSetting, MeasurementItem
from tests import test_analysis_api as api
from tests import test_analysis_rows as rows_tests
from tests.test_analysis_targets import OTHER_ITEM, XRF_ITEMS, make_lists


def version_reads(captured):
    return [q for q in captured if "ms_data_change" in q["sql"]]


class NoFixtureCase(rows_tests.RowsCase):
    """A rows case that reads the real controlled lists and the real data version."""

    def setUp(self):
        super(rows_tests.RowsCase, self).setUp()


class OneVersionPerPassTests(NoFixtureCase):
    def test_a_build_reads_the_data_version_a_bounded_number_of_times(self):
        run = self.make_run(state="review")
        for n in range(40):
            self.measure(run, f"XRF_f{n + 1}v_01.csv")
        with CaptureQueriesContext(connection) as captured:
            rows.build_rows(run)
        self.assertEqual(len(self.rows_of(run)), 40)
        self.assertLessEqual(len(version_reads(captured.captured_queries)), 3)


class PassScopeTests(SimpleTestCase):
    def test_the_tables_of_one_dictionary_are_built_once_in_a_pass(self):
        with mock.patch.object(matching, "data_version", return_value="9") as read:
            with mock.patch.object(matching, "_list_codes", return_value={}):
                with mock.patch.object(
                    matching, "_list_colours", return_value=frozenset()
                ):
                    with matching.one_version():
                        first = matching._build_table({"zz": "xrf"})
                        second = matching._build_table({"zz": "xrf"})
                        other = matching._build_table({"yy": "xrf"})
        self.assertIs(first, second)
        self.assertIsNot(first, other)
        self.assertEqual(read.call_count, 1)


class TechniqueItemReadingTests(rows_tests.RowsCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_lists(cls)

    def test_a_table_item_and_a_file_name_of_its_family_do_not_conflict(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        self.table(
            run,
            ["X3;12v;rouge;Portable XRF"],
            headers="Code;Folio;Zone;Technique",
        )
        rows.build_rows(run)
        cell = self.rows_of(run)[0].cells["technique"]
        self.assertIs(cell["conflict"], False)

    def test_an_item_of_another_family_than_the_name_is_a_conflict(self):
        run = self.make_run(state="review")
        self.measure(run, "XRF_f12v_03.csv")
        self.table(
            run,
            ["XRF_f12v_03;12v;rouge;Other technique"],
            headers="Code;Folio;Zone;Technique",
        )
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertIs(row.cells["technique"]["conflict"], True)

    def test_a_table_folio_that_differs_from_the_file_name_is_a_conflict(self):
        run = self.make_run(state="review")
        self.measure(run, "XRF_f10r_02.csv")
        self.table(
            run,
            ["XRF_f10r_02;XRF_f10r_02.csv;f. 011r"],
            headers="Code;File;Folio",
        )
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertEqual(row.cells["folio"]["value"], "11r")
        self.assertIs(row.cells["folio"]["conflict"], True)

    def test_the_family_of_a_macro_micro_item_is_macro_micro(self):
        item = str(uuid.uuid4())
        with mock.patch.object(targets, "macro_micro_items", return_value={item}):
            self.assertEqual(targets.technique_family(item), "macro_micro")
        self.assertIsNone(targets.technique_family(item))


class MergeTechniqueTests(SimpleTestCase):
    def test_two_items_of_one_family_disagree_and_an_item_agrees_with_its_family(self):
        a, b = XRF_ITEMS[:2]
        self.assertTrue(merge._differ("technique", a, b))
        self.assertFalse(merge._differ("technique", a, "xrf"))
        self.assertTrue(merge._differ("technique", a, "raman"))


def claim(field, value, source):
    return Claim(field, value, str(value), source, "loc")


class PairDecisionTests(SimpleTestCase):
    def file(self, stem):
        return Partial(
            code=None,
            family="xrf",
            number="3",
            folio="12v",
            stem=stem,
            item_ids=(f"i-{stem}",),
            anchors=(f"item:i-{stem}",),
            claims=(claim("code", "X3", "name"),),
        )

    def line(self):
        return Partial(
            code=None,
            family="xrf",
            number="3",
            folio="12v",
            claims=(claim("note", "n", "table"),),
        )

    KEY = "file:s1_x03_rouge | file:s1_x03_bleu | xrf:3@12v"

    def merged(self, pairs):
        return merge.merge(
            [self.file("s1_x03_rouge"), self.file("s1_x03_bleu"), self.line()],
            {"pairs": pairs},
        )

    def test_a_join_makes_the_candidates_one_row(self):
        rows_, _ = self.merged({self.KEY: {"action": "join", "value": None}})
        (row,) = rows_
        self.assertEqual(row.key, "file:s1_x03_rouge")
        self.assertEqual(sorted(row.item_ids), ["i-s1_x03_bleu", "i-s1_x03_rouge"])
        self.assertEqual(row.cells["note"]["value"], "n")

    def test_a_join_may_name_the_row_that_stays(self):
        rows_, _ = self.merged({self.KEY: {"action": "join", "value": "xrf:3@12v"}})
        self.assertEqual([r.key for r in rows_], ["xrf:3@12v"])

    def test_a_separate_leaves_the_rows_as_they_are(self):
        rows_, _ = self.merged({self.KEY: {"action": "separate", "value": None}})
        self.assertEqual(len(rows_), 3)


class StemDuplicateCodeTests(SimpleTestCase):
    def group(self, family, plain):
        group = files._Group([plain], rank=0, plain=plain, folder="")
        group.family = family
        group.entries = [(0, [Claim("code", "A12", "A12", "name", plain)], plain)]
        return group

    def codes(self, *groups):
        files._stem_duplicate_codes(list(groups))
        return [g.entries[0][1][0].value for g in groups]

    def test_one_spot_measured_by_two_techniques_keeps_its_code(self):
        self.assertEqual(
            self.codes(self.group("xrf", "A12_XRF"), self.group("raman", "A12_Raman")),
            ["A12", "A12"],
        )

    def test_two_rows_of_one_code_and_one_technique_take_their_stems(self):
        self.assertEqual(
            self.codes(self.group("xrf", "A12_a"), self.group("xrf", "A12_b")),
            ["A12_a", "A12_b"],
        )


class AnswerCase(api.ApiCase):
    def decide(self, run, kind, key, action=None, value=None, **extra):
        body = {"kind": kind, "key": key, **extra}
        if action:
            body["action"] = action
        if value is not None:
            body["value"] = value
        return self.send("post", self.name("decisions", run), body)

    def tabled(self):
        run = self.make_batch(state="collecting", **api.CAMPAIGN)
        self.post_files(run, SimpleUploadedFile("S1_f12v_X03.mca", b"alpha"))
        self.table_upload(run)
        return self.prepared_from(run)

    def pending(self, response):
        return {(i["kind"], i["key"]) for i in response.json()["items"]}


class AnswerScopeTests(AnswerCase):
    COLUMN = ("unknown_column", "Opérateur")

    def test_a_remembered_answer_is_stored_in_the_settings_only(self):
        run = self.tabled()
        response = self.decide(
            run, "unknown_column", "Opérateur", "map", "note", remember=True
        )
        self.assertNotIn(self.COLUMN, self.pending(response))
        run.refresh_from_db()
        self.assertEqual((run.options.get("answers") or {}).get("column") or {}, {})
        self.assertEqual(
            settings_store.load(self.editor, "column"), {"operateur": "note"}
        )

    def test_removing_a_remembered_setting_reaches_the_campaign(self):
        run = self.tabled()
        self.decide(run, "unknown_column", "Opérateur", "map", "note", remember=True)
        AnalysisSetting.objects.filter(user=self.editor, kind="column").delete()
        response = self.decide(run, "naming_rule", "files", "confirm")
        self.assertIn(self.COLUMN, self.pending(response))

    def test_a_remembered_answer_replaces_the_campaign_answer_of_the_key(self):
        run = self.tabled()
        self.decide(run, "unknown_column", "Opérateur", "map", "note")
        self.decide(run, "unknown_column", "Opérateur", "ignore", remember=True)
        run.refresh_from_db()
        self.assertEqual(run.options["answers"]["column"], {})

    def test_a_campaign_answer_is_removed_with_forget(self):
        run = self.tabled()
        self.decide(run, "unknown_column", "Opérateur", "map", "note")
        run.refresh_from_db()
        self.assertEqual(run.options["answers"]["column"], {"operateur": "note"})
        response = self.decide(run, "unknown_column", "Opérateur", forget=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(self.COLUMN, self.pending(response))
        run.refresh_from_db()
        self.assertEqual(run.options["answers"]["column"], {})

    def test_forget_leaves_the_settings_alone(self):
        run = self.tabled()
        self.decide(run, "unknown_column", "Opérateur", "map", "note", remember=True)
        self.decide(run, "unknown_column", "Opérateur", forget=True)
        self.assertEqual(
            settings_store.load(self.editor, "column"), {"operateur": "note"}
        )

    def test_forget_names_the_setting_kind_too(self):
        run = self.tabled()
        self.decide(run, "unknown_column", "Opérateur", "map", "note")
        response = self.decide(run, "column", "operateur", forget=True)
        self.assertEqual(response.status_code, 200)
        run.refresh_from_db()
        self.assertEqual(run.options["answers"]["column"], {})

    def test_forget_of_a_kind_that_holds_no_answer_is_refused(self):
        run = self.tabled()
        self.assertEqual(
            self.decide(run, "component", "files", forget=True).status_code, 400
        )
        self.assertEqual(
            self.decide(run, "unknown_column", "x", forget="yes").status_code, 400
        )
        self.assertEqual(self.decide(run, "unknown_column", "x").status_code, 400)

    def test_a_pending_item_the_person_answered_carries_the_answer(self):
        run = self.make_batch(state="review")
        run.options = {
            "to_decide": [
                {
                    "kind": "conflict",
                    "key": "date",
                    "rows": [],
                    "detail": {"choices": []},
                },
                {"kind": "unknown_column", "key": "Zone", "rows": [], "detail": {}},
                {"kind": "unknown_column", "key": "Autre", "rows": [], "detail": {}},
            ],
            "answers": {"priority": {"date": ["table", "name"]}},
        }
        run.save()
        settings_store.remember(self.editor, "column", "Zone", "note")
        items = self.client.get(self.name("to-decide", run)).json()["items"]
        found = {i["key"]: i.get("answered") for i in items}
        self.assertEqual(
            found,
            {
                "date": {"value": ["table", "name"], "from": "campaign"},
                "Zone": {"value": "note", "from": "settings"},
                "Autre": None,
            },
        )

    def test_the_questions_are_worded_in_the_language_of_the_request(self):
        run = self.tabled()
        self.assertEqual(run.language, "en")
        response = self.client.get(
            self.name("to-decide", run), HTTP_ACCEPT_LANGUAGE="fr"
        )
        labels = {i["kind"]: i["label"] for i in response.json()["items"]}
        self.assertEqual(labels["naming_rule"], "Nomenclature des fichiers")

    def test_the_lang_parameter_words_the_questions_before_the_negotiated_language(
        self,
    ):
        run = self.make_batch(state="review")
        run.options = {
            "to_decide": [{"kind": "technique", "key": "xrf", "rows": [], "detail": {}}]
        }
        run.save()
        response = self.client.get(
            self.name("to-decide", run) + "?lang=fr", HTTP_ACCEPT_LANGUAGE="en"
        )
        self.assertEqual(
            response.json()["items"][0]["label"],
            "Correspondance d'un terme de technique avec la liste de référence",
        )

    def test_the_candidates_are_listed_in_the_language_of_the_reader(self):
        a, b = str(uuid.uuid4()), str(uuid.uuid4())
        run = self.make_batch(state="review")
        run.options = {
            "to_decide": [
                {
                    "kind": "technique",
                    "key": "xrf",
                    "rows": [],
                    "detail": {
                        "candidates": [
                            {"id": a, "labels": {"en": "Alpha", "fr": "Zeta"}},
                            {"id": b, "labels": {"en": "Beta", "fr": "Eta"}},
                        ]
                    },
                }
            ],
        }
        run.save()

        def order(lang):
            found = self.client.get(self.name("to-decide", run) + f"?lang={lang}")
            (item,) = found.json()["items"]
            return [c["id"] for c in item["detail"]["candidates"]]

        self.assertEqual(order("en"), [a, b])
        self.assertEqual(order("fr"), [b, a])


class AnswerWithdrawalTests(AnswerCase):
    def twins(self):
        run = self.make_batch(state="review", **api.CAMPAIGN)
        for folder in ("sample_1", "sample_2"):
            self.measure(run, "x.spx", relative_dir=folder)
        rows.build_rows(run)
        return run

    def test_the_same_name_choice_is_withdrawn_and_its_question_comes_back(self):
        run = self.twins()
        self.decide(run, "same_name", "files", "join")
        self.assertNotIn(("same_name", "files"), self.pending(self.read(run)))
        response = self.decide(run, "same_name", "files", forget=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(("same_name", "files"), self.pending(response))
        run.refresh_from_db()
        self.assertFalse(run.options.get("same_name"))

    def test_the_naming_rule_is_withdrawn_and_its_question_comes_back(self):
        run = self.twins()
        self.decide(run, "naming_rule", "files", "confirm")
        self.assertNotIn(("naming_rule", "files"), self.pending(self.read(run)))
        response = self.decide(run, "naming_rule", "files", forget=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(("naming_rule", "files"), self.pending(response))
        run.refresh_from_db()
        self.assertFalse(run.options.get("naming_rule_confirmed"))

    def test_a_same_measurement_answer_is_withdrawn(self):
        run = self.twins()
        rows.set_options(
            run, pairs={"a.txt | b.txt": {"action": "separate", "value": None}}
        )
        response = self.decide(run, "ambiguous_pair", "a.txt | b.txt", forget=True)
        self.assertEqual(response.status_code, 200)
        run.refresh_from_db()
        self.assertFalse(run.options.get("pairs"))

    def test_an_excluded_word_is_withdrawn_whatever_its_case(self):
        run = self.twins()
        rows.set_options(run, excluded_words=["Lettrine", "Autre"])
        response = self.decide(run, "unknown_word", "lettrine", forget=True)
        self.assertEqual(response.status_code, 200)
        run.refresh_from_db()
        self.assertEqual(run.options["excluded_words"], ["Autre"])

    def read(self, run):
        return self.client.get(self.name("to-decide", run))


class FileDecisionRebuildTests(AnswerCase):
    @staticmethod
    def set_aside(item, cause):
        item.decision, item.cause = "aside", cause
        item.save(update_fields=["decision", "cause"])

    def test_putting_a_set_aside_file_back_rebuilds_the_rows(self):
        run = self.make_batch(state="review", **api.CAMPAIGN)
        item = self.measure(run, "X3_f12v.mca")
        self.set_aside(item, "already_provided")
        rows.build_rows(run)
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 0)
        response = self.send(
            "post",
            self.name("file-decisions", run),
            {"action": "add", "items": [str(item.id)]},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(AnalysisRow.objects.filter(run=run).count(), 1)

    def test_a_file_already_in_the_database_makes_no_row(self):
        run = self.make_batch(state="review", **api.CAMPAIGN)
        self.set_aside(self.measure(run, "X3_f12v.mca"), "in_database")
        self.measure(run, "X4_f12v.mca")
        rows.build_rows(run)
        self.assertEqual(
            [r.key for r in AnalysisRow.objects.filter(run=run)], ["file:x4_f12v"]
        )


class BuiltPairTests(rows_tests.RowsCase):
    def build(self, **options):
        run = self.make_run(state="review", **options)
        self.measure(run, "S1_f12v_X03_rouge.mca")
        self.measure(run, "S1_f12v_X03_bleu.mca")
        self.table(run, ["X3;12v;pale"], headers="Code;Folio;Note")
        rows.build_rows(run)
        return run

    def pending(self, run):
        return [d for d in rows.to_decide(run) if d.kind == "ambiguous_pair"]

    def test_the_candidates_are_asked_until_the_person_answers(self):
        run = self.build()
        (pair,) = self.pending(run)
        self.assertEqual(len(self.rows_of(run)), 3)
        rows.set_options(run, pairs={pair.key: {"action": "separate", "value": None}})
        rows.build_rows(run)
        self.assertEqual(self.pending(run), [])
        run.refresh_from_db()
        self.assertIn(pair.key, run.options["pairs"])
        self.assertEqual(len(self.rows_of(run)), 3)

    def test_a_join_leaves_one_row_and_no_question(self):
        run = self.build()
        (pair,) = self.pending(run)
        rows.set_options(run, pairs={pair.key: {"action": "join", "value": None}})
        rows.build_rows(run)
        self.assertEqual(self.pending(run), [])
        (row,) = self.rows_of(run)
        self.assertEqual(MeasurementItem.objects.filter(row=row).count(), 2)
        self.assertEqual(row.cells["note"]["value"], "pale")


class MovedFolioTests(rows_tests.RowsCase):
    def test_a_table_that_moves_a_row_to_another_page_drops_its_placed_position(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        shape = {
            "image": "https://iiif.example/a/info.json",
            "width": 100,
            "height": 100,
            "shape": "point",
            "x": 10,
            "y": 10,
        }
        rows.set_cell(row, "position", shape)
        self.table(run, ["X3;X3_f12v.mca;13r"], headers="Code;File;Folio")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertEqual(row.cells["folio"]["value"], "13r")
        self.assertNotEqual((row.cells.get("position") or {}).get("degree"), "typed")

    def test_a_rebuild_that_keeps_the_page_keeps_the_position(self):
        run = self.make_run(state="review")
        self.measure(run, "X3_f12v.mca")
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        shape = {
            "image": "https://iiif.example/a/info.json",
            "width": 100,
            "height": 100,
            "shape": "point",
            "x": 10,
            "y": 10,
        }
        rows.set_cell(row, "position", shape)
        rows.build_rows(run)
        (row,) = self.rows_of(run)
        self.assertEqual(row.cells["position"]["degree"], "typed")
