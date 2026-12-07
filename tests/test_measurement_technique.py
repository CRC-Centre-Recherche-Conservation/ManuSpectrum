import json
import uuid
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.cache import cache, caches
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from arches.app.models.models import (
    CardModel,
    EditLog,
    Node,
    NodeGroup,
    ResourceInstance,
    TileModel,
)
from arches.app.utils.permission_backend import assign_perm
from arches.extensions.controlled_lists.models import List, ListItem, ListItemValue

from manuspectrum.constants.xy_presets import TECHNIQUE_PRESETS
from manuspectrum.measurement_files import (
    catalogue,
    decisions,
    prepare,
    staging,
    technique,
    writer,
)
from manuspectrum.models import MeasurementDecision, MeasurementItem, MeasurementRun
from tests import test_measurement_api_review as review
from tests.measurement_invariants import assert_nothing_unasked, unasked
from tests.test_measurement_writer import publish_graph
from tests.test_measurement_catalogue import RETIRED
from tests.test_measurement_prepare import counts, technique_item

OTHER_XRF = [i for i, preset in TECHNIQUE_PRESETS.items() if preset == "xrf"][1]
PLAIN = str(uuid.uuid4())
ITEMS = {
    "xrf": technique_item("xrf"),
    "xrf2": OTHER_XRF,
    "ftir": technique_item("ftir"),
    "fors": technique_item("fors"),
    "raman": technique_item("raman"),
    "plain": PLAIN,
}


class TechniqueCase(review.FileMakers, review.ChoicesCase):
    """A controlled list behind the technique node, and helpers to change and read a technique."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        vocab = List.objects.create(name="analysis.analysis_technique_used")
        for order, (key, item_id) in enumerate(ITEMS.items()):
            item = ListItem.objects.create(
                id=item_id,
                list=vocab,
                uri=f"https://example.org/{key}",
                sortorder=order if key != "xrf2" else 90,
                parent=None,
            )
            for language, text in (("en", f"{key} en"), ("fr", f"{key} fr")):
                ListItemValue.objects.create(
                    list_item=item,
                    valuetype_id="prefLabel",
                    language_id=language,
                    value=text,
                )
        cls.vocab = vocab
        Node.objects.filter(
            pk=cls.nodes[("analysis", "analysis_technique_used")].pk
        ).update(config={"controlledList": str(vocab.pk), "multiValue": True})
        cls.technique_node = cls.nodes[("analysis", "analysis_technique_used")]
        CardModel.objects.create(
            cardid=uuid.uuid4(),
            name="technique",
            graph=cls.graphs["analysis"],
            nodegroup_id=cls.technique_node.nodegroup_id,
            active=True,
            visible=True,
        )
        publish_graph(cls.graphs["analysis"])

    def setUp(self):
        super().setUp()
        self.reviewer = Group.objects.get(name="Resource Reviewer")

    def as_reviewer(self, on=True):
        (self.editor.groups.add if on else self.editor.groups.remove)(self.reviewer)
        caches["user_permission"].clear()

    def created_by(self, key, user=None):
        EditLog.objects.create(
            transactionid=uuid.uuid4(),
            resourceinstanceid=str(self.targets[key].pk),
            userid=str((user or self.editor).pk),
            edittype="create",
            timestamp=timezone.now(),
        )

    def empty_technique_tile(self, key):
        TileModel.objects.filter(
            resourceinstance=self.targets[key],
            nodegroup_id=self.technique_node.nodegroup_id,
        ).delete()

    def held(self, key):
        tile = TileModel.objects.filter(
            resourceinstance=self.targets[key],
            nodegroup_id=self.technique_node.nodegroup_id,
        ).first()
        value = tile.data.get(str(self.technique_node.nodeid)) if tile else None
        return catalogue._technique(value)[0] if value else ()

    def change(self, key, wanted, **extra):
        body = {
            "action": "technique",
            "params": {"analysis_id": self.target(key), "technique": ITEMS[wanted]},
            **extra,
        }
        return self.client.post(
            self.url("decisions"), json.dumps(body), content_type="application/json"
        )

    def done(self, key, wanted):
        response = self.change(key, wanted)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def answer(self):
        response = self.client.get(self.url("analyses"))
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def card(self, key):
        return next(c for c in self.answer()["analyses"] if c["id"] == self.target(key))

    def error(self, response, status, code):
        self.assertEqual(
            (response.status_code, response.json()["error"]), (status, code)
        )

    def elsewhere(self, key, wanted):
        tile = TileModel.objects.get(
            resourceinstance=self.targets[key],
            nodegroup_id=self.technique_node.nodegroup_id,
        )
        value = ListItem.objects.get(pk=ITEMS[wanted]).build_tile_value()
        TileModel.objects.filter(pk=tile.pk).update(
            data={str(self.technique_node.nodeid): [value]}
        )

    def snapshot_exists(self):
        return (staging.root() / str(self.run.id) / prepare.CATALOGUE_FILE).exists()


def elio_for(seed):
    return review.elio_mca(counts(seed))


class VisibilityTests(TechniqueCase):
    def test_a_reviewer_who_may_edit_sees_every_editable_analysis_and_the_list(self):
        self.as_reviewer()
        self.reviewed()
        answer = self.answer()
        editable = {c["name"]: c["technique_editable"] for c in answer["analyses"]}
        self.assertTrue(editable["X 7"])
        self.assertTrue(editable["R 6"])
        self.assertEqual(
            {t["id"] for t in answer["techniques"]}, {str(i) for i in ITEMS.values()}
        )
        labels = {t["id"]: t["label"] for t in answer["techniques"]}
        self.assertEqual(labels[str(ITEMS["ftir"])], "ftir en")
        self.assertEqual(self.card("xrf7")["technique"]["ids"], [ITEMS["xrf"]])
        self.assertEqual(self.card("blank")["technique"]["ids"], [])

    def test_the_list_is_in_the_language_of_the_run(self):
        self.as_reviewer()
        self.run.language = "fr"
        self.run.save()
        self.reviewed()
        labels = {t["id"]: t["label"] for t in self.answer()["techniques"]}
        self.assertEqual(labels[str(ITEMS["ftir"])], "ftir fr")

    def test_a_list_follows_the_tree_with_its_depth(self):
        parent = ListItem.objects.get(pk=ITEMS["xrf"])
        ListItem.objects.filter(pk=ITEMS["xrf2"]).update(parent=parent, sortorder=0)
        self.as_reviewer()
        self.reviewed()
        rows = self.answer()["techniques"]
        depths = {t["id"]: t["depth"] for t in rows}
        self.assertEqual(depths[str(ITEMS["xrf"])], 0)
        self.assertEqual(depths[str(ITEMS["xrf2"])], 1)
        ids = [t["id"] for t in rows]
        self.assertEqual(
            ids.index(str(ITEMS["xrf2"])), ids.index(str(ITEMS["xrf"])) + 1
        )

    def test_the_creator_of_an_analysis_who_is_not_a_reviewer_sees_only_it(self):
        self.created_by("xrf7")
        self.reviewed()
        editable = {
            c["name"] for c in self.answer()["analyses"] if c["technique_editable"]
        }
        self.assertEqual(editable, {"X 7"})

    def test_an_editor_who_neither_reviews_nor_created_it_sees_nothing(self):
        other = User.objects.create_user("other_creator", password="pw")
        self.created_by("xrf7", other)
        self.reviewed()
        answer = self.answer()
        self.assertFalse(any(c["technique_editable"] for c in answer["analyses"]))
        self.assertEqual(answer["techniques"], [])

    def test_an_analysis_the_user_may_not_edit_has_no_pencil(self):
        ResourceInstance.objects.filter(pk=self.targets["xrf7"].pk).update(
            resource_instance_lifecycle_state_id=RETIRED
        )
        self.as_reviewer()
        self.reviewed()
        self.assertFalse(self.card("xrf7")["technique_editable"])
        self.assertTrue(self.card("xrf8")["technique_editable"])

    def test_nothing_is_offered_outside_the_review(self):
        self.as_reviewer()
        self.reviewed()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="written")
        answer = self.answer()
        self.assertFalse(any(c["technique_editable"] for c in answer["analyses"]))
        self.assertEqual(answer["techniques"], [])

    def test_a_user_who_may_not_write_the_technique_nodegroup_sees_nothing(self):
        self.as_reviewer()
        self.reviewed()
        assign_perm(
            "read_nodegroup",
            self.editor,
            NodeGroup.objects.get(pk=self.technique_node.nodegroup_id),
        )
        caches["user_permission"].clear()
        self.assertFalse(
            any(c["technique_editable"] for c in self.answer()["analyses"])
        )

    def test_a_node_with_no_list_offers_nothing(self):
        self.as_reviewer()
        self.reviewed()
        Node.objects.filter(pk=self.technique_node.pk).update(config={})
        cache.clear()
        answer = self.answer()
        self.assertFalse(any(c["technique_editable"] for c in answer["analyses"]))
        self.assertEqual(answer["techniques"], [])

    def test_the_queries_do_not_grow_with_the_number_of_analyses(self):
        self.as_reviewer()
        self.reviewed()

        def measured():
            self.answer()
            with CaptureQueriesContext(connection) as queries:
                self.answer()
            return len(queries)

        self.add_analyses(2)
        few = measured()
        self.add_analyses(6)
        self.assertEqual(measured(), few)

    def test_the_creators_are_read_in_one_query_for_every_card(self):
        self.reviewed()
        run = MeasurementRun.objects.get(pk=self.run.pk)
        cards, _ = prepare.load_snapshot(run)
        with mock.patch.object(
            technique, "creators_of", wraps=technique.creators_of
        ) as creators:
            technique.editable_ids(run, cards)
        self.assertEqual(creators.call_count, 1)


class RuleTests(TechniqueCase):
    def test_the_rule_is_the_same_by_post(self):
        other = User.objects.create_user("other_creator", password="pw")
        self.created_by("xrf7", other)
        self.reviewed()
        response = self.change("xrf7", "ftir")
        self.error(response, 403, "not_editable")
        self.assertEqual(self.held("xrf7"), (ITEMS["xrf"],))
        self.assertEqual(MeasurementDecision.objects.count(), 0)
        self.assertTrue(response.json()["message"])

    def test_the_creator_who_is_not_a_reviewer_may_post_for_its_analysis_only(self):
        self.created_by("xrf7")
        self.reviewed()
        self.done("xrf7", "ftir")
        self.error(self.change("xrf8", "ftir"), 403, "not_editable")

    def test_an_analysis_that_cannot_be_edited_any_more_is_refused(self):
        self.as_reviewer()
        self.reviewed()
        ResourceInstance.objects.filter(pk=self.targets["xrf7"].pk).update(
            resource_instance_lifecycle_state_id=RETIRED
        )
        self.error(self.change("xrf7", "ftir"), 403, "not_editable")
        self.assertEqual(self.held("xrf7"), (ITEMS["xrf"],))

    def test_a_reviewer_who_lost_the_nodegroup_write_is_refused(self):
        self.as_reviewer()
        self.reviewed()
        assign_perm(
            "read_nodegroup",
            self.editor,
            NodeGroup.objects.get(pk=self.technique_node.nodegroup_id),
        )
        caches["user_permission"].clear()
        self.error(self.change("xrf7", "ftir"), 403, "not_editable")

    def test_an_analysis_hidden_since_is_refused(self):
        self.as_reviewer()
        self.reviewed()
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm(
                "no_access_to_resourceinstance", self.editor, self.targets["xrf7"]
            )
        response = self.change("xrf7", "ftir")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"], "unknown_analysis")

    def test_an_analysis_no_longer_in_the_document_is_refused(self):
        self.as_reviewer()
        self.reviewed()
        TileModel.objects.filter(
            resourceinstance=self.targets["xrf7"],
            nodegroup_id=self.nodes[("analysis", "component_observed")].nodegroup_id,
        ).delete()
        self.error(self.change("xrf7", "ftir"), 409, "not_in_document")

    def test_a_user_who_left_the_resource_editor_group_is_refused(self):
        self.as_reviewer()
        self.reviewed()
        with mock.patch.object(writer, "user_may_work", return_value=False):
            self.error(self.change("xrf7", "ftir"), 403, "not_editable")

    def test_an_unresolved_technique_node_refuses_and_leaves_alone(self):
        self.as_reviewer()
        self.reviewed()
        with mock.patch.object(technique, "_node", return_value=None):
            self.error(self.change("xrf7", "ftir"), 403, "not_editable")

    def test_a_technique_outside_the_list_is_refused(self):
        self.as_reviewer()
        self.reviewed()
        body = {
            "action": "technique",
            "params": {
                "analysis_id": self.target("xrf7"),
                "technique": str(uuid.uuid4()),
            },
        }
        response = self.client.post(
            self.url("decisions"), json.dumps(body), content_type="application/json"
        )
        self.error(response, 400, "bad_technique")
        other = ListItem.objects.create(
            list=List.objects.create(name="elsewhere"), uri="x", sortorder=0
        )
        body["params"]["technique"] = str(other.pk)
        response = self.client.post(
            self.url("decisions"), json.dumps(body), content_type="application/json"
        )
        self.error(response, 400, "bad_technique")
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def test_malformed_parameters_are_bad_requests(self):
        self.as_reviewer()
        self.reviewed()
        for params in (
            {},
            {"analysis_id": self.target("xrf7")},
            {"analysis_id": "nope", "technique": str(ITEMS["ftir"])},
            {"analysis_id": self.target("xrf7"), "technique": "nope"},
            {"analysis_id": self.target("xrf7"), "technique": None},
        ):
            response = self.client.post(
                self.url("decisions"),
                json.dumps({"action": "technique", "params": params}),
                content_type="application/json",
            )
            self.error(response, 400, "bad_request")

    def test_a_selection_is_a_bad_request(self):
        self.as_reviewer()
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        for extra in (
            {"item_ids": [str(item.pk)]},
            {"all_pending": True},
            {"cause": "x"},
        ):
            self.error(self.change("xrf7", "ftir", **extra), 400, "bad_request")
        with self.assertRaises(decisions.ActionError) as raised:
            decisions.apply_action(
                self.run.pk,
                "technique",
                [str(item.pk)],
                {"analysis_id": self.target("xrf7"), "technique": str(ITEMS["ftir"])},
            )
        self.assertEqual(raised.exception.reason, "bad_request")

    def test_an_analysis_outside_the_snapshot_is_refused(self):
        self.as_reviewer()
        self.reviewed()
        elsewhere = self.new_resource("analysis", "Elsewhere")
        body = {
            "action": "technique",
            "params": {
                "analysis_id": str(elsewhere.pk),
                "technique": str(ITEMS["ftir"]),
            },
        }
        response = self.client.post(
            self.url("decisions"), json.dumps(body), content_type="application/json"
        )
        self.error(response, 409, "unknown_analysis")

    def test_it_is_refused_outside_the_review(self):
        self.as_reviewer()
        self.reviewed()
        MeasurementRun.objects.filter(pk=self.run.pk).update(state="writing")
        self.error(self.change("xrf7", "ftir"), 409, "run_not_in_review")

    def test_the_technique_the_analysis_already_holds_changes_nothing(self):
        self.as_reviewer()
        self.reviewed()
        self.error(self.change("xrf7", "xrf"), 422, "nothing_changed")
        self.assertEqual(MeasurementDecision.objects.count(), 0)

    def test_the_label_of_the_refusal_is_translated(self):
        self.as_reviewer()
        self.run.language = "fr"
        self.run.save()
        self.reviewed()
        body = {
            "action": "technique",
            "params": {
                "analysis_id": self.target("xrf7"),
                "technique": str(uuid.uuid4()),
            },
        }
        response = self.client.post(
            self.url("decisions"), json.dumps(body), content_type="application/json"
        )
        self.assertEqual(response.json()["message"], "Technique inconnue.")


class WriteTests(TechniqueCase):
    def test_the_tile_changes_at_once_and_names_the_person(self):
        self.as_reviewer()
        self.reviewed()
        with mock.patch.object(writer, "_index_resource") as indexed:
            with self.captureOnCommitCallbacks(execute=True):
                self.done("xrf7", "ftir")
        self.assertEqual(self.held("xrf7"), (ITEMS["ftir"],))
        tile = TileModel.objects.get(
            resourceinstance=self.targets["xrf7"],
            nodegroup_id=self.technique_node.nodegroup_id,
        )
        self.assertIsNone(tile.provisionaledits)
        row = EditLog.objects.get(
            resourceinstanceid=str(self.targets["xrf7"].pk), edittype="tile edit"
        )
        self.assertEqual(row.userid, str(self.editor.pk))
        self.assertEqual(row.user_username, self.editor.username)
        self.assertNotEqual(row.transactionid, self.run.transaction_id)
        indexed.assert_called_once_with(str(self.targets["xrf7"].pk))

    def test_the_value_is_the_reference_of_the_list_item(self):
        self.as_reviewer()
        self.reviewed()
        self.done("xrf7", "ftir")
        tile = TileModel.objects.get(
            resourceinstance=self.targets["xrf7"],
            nodegroup_id=self.technique_node.nodegroup_id,
        )
        value = tile.data[str(self.technique_node.nodeid)]
        self.assertEqual(len(value), 1)
        self.assertEqual(value[0]["list_id"], str(self.vocab.pk))
        self.assertEqual(
            {label["language_id"] for label in value[0]["labels"]}, {"en", "fr"}
        )

    def test_an_analysis_without_technique_gets_a_tile(self):
        self.as_reviewer()
        self.reviewed()
        self.assertEqual(self.held("blank"), ())
        self.done("blank", "raman")
        self.assertEqual(self.held("blank"), (ITEMS["raman"],))
        row = EditLog.objects.get(
            resourceinstanceid=str(self.targets["blank"].pk), edittype="tile create"
        )
        self.assertEqual(row.userid, str(self.editor.pk))

    def test_a_tile_with_an_empty_value_is_filled(self):
        self.as_reviewer()
        self.empty_technique_tile("blank")
        TileModel.objects.create(
            resourceinstance=self.targets["blank"],
            nodegroup_id=self.technique_node.nodegroup_id,
            data={str(self.technique_node.nodeid): None},
        )
        self.reviewed()
        self.done("blank", "fors")
        self.assertEqual(self.held("blank"), (ITEMS["fors"],))

    def test_the_snapshot_is_read_again_and_the_screens_follow(self):
        self.as_reviewer()
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.assertEqual(self.card("xrf7")["technique"]["label"], "xrf")
        self.done("xrf7", "ftir")
        self.assertEqual(self.card("xrf7")["technique"]["label"], "ftir en")
        rows = self.client.get(self.url("items")).json()["items"]
        row = next(r for r in rows if r["id"] == str(item.pk))
        self.assertEqual(row["technique"]["label"], "ftir en")

    def test_the_journal_records_the_technique_before_and_after(self):
        self.as_reviewer()
        self.reviewed()
        self.done("xrf7", "ftir")
        record = MeasurementDecision.objects.get().before["technique"]
        self.assertEqual(record["analysis_id"], self.target("xrf7"))
        self.assertEqual(catalogue._technique(record["before"])[0], (ITEMS["xrf"],))
        self.assertEqual(catalogue._technique(record["after"])[0], (ITEMS["ftir"],))
        self.assertFalse(record["created"])
        self.assertEqual(record["labels"]["after"]["en"], "ftir en")

    def test_the_list_of_decisions_says_what_changed(self):
        self.as_reviewer()
        self.reviewed()
        self.done("xrf7", "ftir")
        row = self.listing()["decisions"][0]
        self.assertEqual(row["action"], "technique")
        self.assertEqual(
            row["technique"], {"analysis": "X 7", "before": "xrf", "after": "ftir en"}
        )
        self.assertIsNone(row["analysis"])
        self.run.language = "fr"
        self.run.save()
        self.assertEqual(
            self.listing()["decisions"][0]["technique"]["after"], "ftir fr"
        )

    def test_another_decision_has_no_technique_line(self):
        self.as_reviewer()
        item = self.upload("Zz_f1r.mca", elio_for(1))
        self.reviewed()
        self.assign([item], "xrf7")
        self.assertNotIn("technique", self.listing()["decisions"][0])

    def test_the_label_falls_back_to_another_language(self):
        line = decisions._technique_line(
            {"analysis_id": "a", "labels": {"before": {}, "after": {"de": "x"}}},
            {},
            "en",
        )
        self.assertEqual(line, {"analysis": "", "before": "", "after": "x"})

    def test_a_failure_after_the_write_leaves_no_trace_and_forgets_the_snapshot(self):
        self.as_reviewer()
        self.reviewed()
        before = self.held("xrf7")
        with mock.patch.object(decisions, "_ask_unasked", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                decisions.apply_action(
                    self.run.pk,
                    "technique",
                    None,
                    {
                        "analysis_id": self.target("xrf7"),
                        "technique": str(ITEMS["ftir"]),
                    },
                )
        self.assertEqual(self.held("xrf7"), before)
        self.assertFalse(self.snapshot_exists())
        self.assertEqual(self.card("xrf7")["technique"]["label"], "xrf")

    def test_a_failure_before_any_write_keeps_the_snapshot(self):
        self.as_reviewer()
        self.reviewed()
        self.assertTrue(self.snapshot_exists())
        self.error(self.change("xrf7", "xrf"), 422, "nothing_changed")
        self.assertTrue(self.snapshot_exists())

    def test_the_batch_removal_leaves_the_technique(self):
        self.as_reviewer()
        self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.done("xrf7", "ftir")
        response = self.client.post(self.url("undo"))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.held("xrf7"), (ITEMS["ftir"],))


class FilesTests(TechniqueCase):
    def setUp(self):
        super().setUp()
        self.as_reviewer()

    def fresh(self, item):
        return self.item(item)

    def test_a_display_that_follows_the_technique_follows_it(self):
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.assertEqual(self.item(item).display_config_id, self.config("xrf"))
        self.done("xrf7", "fors")
        item = self.item(item)
        self.assertEqual(item.display_config_id, self.config("fors"))
        self.assertEqual(item.display_source, "technique")

    def test_a_format_that_no_longer_fits_the_technique_is_asked(self):
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.assertEqual(
            (self.item(item).decision, self.item(item).cause), ("ready", "")
        )
        self.done("xrf7", "ftir")
        item = self.item(item)
        self.assertEqual(
            (item.decision, item.cause), ("pending", "format_vs_technique")
        )
        self.assertEqual(str(item.proposed_analysis_id), self.target("xrf7"))

    def test_the_question_goes_when_the_technique_comes_back(self):
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.done("xrf7", "ftir")
        self.done("xrf7", "xrf2")
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("ready", ""))
        self.assertEqual(item.display_config_id, self.config("xrf"))

    def test_an_answered_question_is_asked_again_when_the_mismatch_stays(self):
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.done("xrf7", "ftir")
        response = self.act("apply_display", [item], {"technique": True})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.item(item).decision, "ready")
        self.done("xrf7", "raman")
        item = self.item(item)
        self.assertEqual(
            (item.decision, item.cause), ("pending", "format_vs_technique")
        )

    def test_a_new_mismatch_comes_before_another_question(self):
        self.stored_file(self.targets["xrf7"], "old.MCA", elio_for(5))
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.assertEqual(self.item(item).cause, "already_provided")
        self.done("xrf7", "ftir")
        self.assertEqual(self.item(item).cause, "format_vs_technique")

    def test_no_display_is_asked_when_the_technique_gives_none_and_goes_with_it(self):
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.done("xrf7", "plain")
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("pending", "no_display"))
        self.assertEqual(item.display_source, "none")
        self.done("xrf7", "xrf")
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("ready", ""))
        self.assertEqual(item.display_config_id, self.config("xrf"))

    def test_a_display_the_person_chose_is_kept(self):
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.act("apply_display", [item], {"config_id": str(self.config("xrf"))})
        self.assertEqual(self.item(item).display_source, "chosen")
        self.done("xrf7", "xrf2")
        self.done("xrf7", "plain")
        item = self.item(item)
        self.assertEqual(item.display_source, "chosen")
        self.assertEqual(item.display_config_id, self.config("xrf"))
        self.assertEqual(item.decision, "ready")

    def test_a_display_cause_is_asked_again_with_the_new_technique(self):
        item = self.upload("IR3_f1r.0", review.base.OPUS)
        self.reviewed()
        self.assertEqual(self.item(item).cause, "content_vs_display")
        self.act("validate", [item])
        self.assertEqual(self.item(item).decision, "ready")
        self.done("ir3", "plain")
        item = self.item(item)
        self.assertEqual((item.decision, item.cause), ("pending", "no_display"))

    def test_files_sharing_an_analysis_keep_their_question_across_a_round_trip(self):
        first = self.upload("X7_f1r.mca", elio_for(1))
        second = self.upload("X7_f1r_bis.mca", elio_for(2))
        self.reviewed()
        self.done("xrf7", "ftir")
        self.done("xrf7", "xrf2")
        for item in (first, second):
            item = self.item(item)
            self.assertEqual(item.cause, "same_target")
            self.assertEqual(item.decision, "pending")
        assert_nothing_unasked(self, self.run)

    def test_a_cleared_question_on_an_analysis_that_holds_the_format_is_already_provided(
        self,
    ):
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.done("xrf7", "ftir")
        self.stored_file(self.targets["xrf7"], "old.MCA", elio_for(5))
        self.done("xrf7", "xrf")
        item = self.item(item)
        self.assertEqual((item.cause, item.decision), ("already_provided", "pending"))

    def pair_follows(self, order):
        raw, csv = self.pair()
        self.reviewed()
        before = self.fields(csv)
        with mock.patch.object(decisions, "sorted", order, create=True):
            self.done("xrf7", "raman")
        raw, csv = self.item(raw), self.item(csv)
        self.assertEqual(csv.display_config_id, self.config("raman"))
        self.assertNotEqual(self.fields(csv), before)
        self.assertEqual((raw.cause, raw.decision), (csv.cause, csv.decision))
        self.assertEqual(raw.chosen_analysis_id, csv.chosen_analysis_id)

    def test_a_pair_follows_its_csv_when_the_csv_comes_first(self):
        self.pair_follows(sorted)

    def test_a_pair_follows_its_csv_when_the_raw_comes_first(self):
        self.pair_follows(lambda items, key: sorted(items, key=key, reverse=True))

    def test_a_stored_file_is_asked_too(self):
        item = self.stored("xrf11")
        self.reviewed()
        self.assertEqual(self.item(item).cause, "")
        self.done("xrf11", "ftir")
        item = self.item(item)
        self.assertEqual(
            (item.decision, item.cause), ("pending", "format_vs_technique")
        )

    def test_files_of_other_analyses_and_set_aside_ones_are_left_alone(self):
        other = self.upload("X8_f1r.mca", elio_for(3))
        aside = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.act("set_aside", [aside])
        before = (self.fields(other), self.fields(aside))
        self.done("xrf7", "ftir")
        self.assertEqual((self.fields(other), self.fields(aside)), before)

    def test_a_written_file_is_left_alone(self):
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        MeasurementItem.objects.filter(pk=item.pk).update(state="written")
        before = self.fields(item)
        self.done("xrf7", "ftir")
        self.assertEqual(self.fields(item), before)

    def test_the_files_changed_are_in_the_journal(self):
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.done("xrf7", "ftir")
        held = MeasurementDecision.objects.get().before["items"][str(item.pk)]
        self.assertEqual((held["decision"], held["cause"]), ("ready", ""))

    def test_a_raw_file_kept_alone_has_no_display_to_follow(self):
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.act("raw_only", [item])
        self.done("xrf7", "xrf2")
        self.assertEqual(self.item(item).decision, "ready")


class BarrierTests(TechniqueCase):
    """A technique change is never undone: it and every decision before it stay."""

    def setUp(self):
        super().setUp()
        self.as_reviewer()
        self.first, self.second = self.files(2)

    def files(self, n):
        items = [self.upload(f"X7_f1r_{i}.mca", elio_for(i + 1)) for i in range(n)]
        self.reviewed()
        return items

    def test_the_newest_technique_cannot_be_undone(self):
        self.done("xrf7", "ftir")
        self.error(self.undo(), 409, "technique_kept")
        self.assertEqual(self.held("xrf7"), (ITEMS["ftir"],))

    def test_it_and_the_decisions_before_it_cannot_be_removed(self):
        self.act("set_aside", [self.first])
        self.done("xrf7", "ftir")
        older, technique = list(self.run.decisions.all())[::-1]
        for decision in (older, technique):
            with self.subTest(action=decision.action):
                self.error(self.remove(decision), 409, "technique_kept")
        self.assertEqual(self.run.decisions.count(), 2)
        self.assertEqual(self.held("xrf7"), (ITEMS["ftir"],))

    def test_a_later_decision_is_removed_and_the_technique_stays(self):
        self.done("xrf7", "ftir")
        self.act("set_aside", [self.second])
        later = self.run.decisions.first()
        response = self.remove(later)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.held("xrf7"), (ITEMS["ftir"],))
        self.assertEqual([d.action for d in self.run.decisions.all()], ["technique"])

    def test_all_removes_only_the_decisions_after_the_change(self):
        self.act("set_aside", [self.first])
        self.done("xrf7", "ftir")
        self.act("set_aside", [self.second])
        response = self.remove_all()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            [d.action for d in self.run.decisions.all()], ["technique", "set_aside"]
        )
        self.assertEqual(self.item(self.first).decision, "aside")
        self.assertNotEqual(self.item(self.second).decision, "aside")
        self.error(self.remove_all(), 409, "technique_kept")

    def test_the_list_says_which_decisions_can_be_removed(self):
        self.act("set_aside", [self.first])
        self.done("xrf7", "ftir")
        self.act("set_aside", [self.second])
        rows = self.client.get(self.url("decisions")).json()["decisions"]
        self.assertEqual(
            [(r["action"], r["removable"]) for r in rows],
            [("set_aside", True), ("technique", False), ("set_aside", False)],
        )


class AnsweredFilesTests(TechniqueCase):
    """A file already answered is asked again what the new technique changes."""

    def setUp(self):
        super().setUp()
        self.as_reviewer()

    def test_a_file_added_anyway_is_asked_about_the_new_format(self):
        self.stored_file(self.targets["xrf7"], "old.MCA", elio_for(5))
        item = self.upload("X7_f1r.mca", elio_for(1))
        self.reviewed()
        self.act("add_anyway", [item])
        self.assertEqual(self.item(item).decision, "ready")
        self.done("xrf7", "ftir")
        item = self.item(item)
        self.assertEqual(
            (item.decision, item.cause), ("pending", "format_vs_technique")
        )

    def test_replicas_kept_are_asked_for_a_display_the_technique_no_longer_gives(self):
        first = self.upload("X7_f1r.mca", elio_for(1))
        second = self.upload("X7_f1r_bis.mca", elio_for(2))
        self.reviewed()
        self.act("keep_replicas", [first, second])
        self.done("xrf7", "plain")
        for item in (first, second):
            item = self.item(item)
            self.assertEqual(item.decision, "pending")
            self.assertIn(item.cause, ("no_display", "format_vs_technique"))
        self.assertEqual(unasked(self.run), [])


class DirectTests(TechniqueCase):
    def test_a_snapshot_without_the_analysis_has_nothing_to_re_evaluate(self):
        ctx = mock.Mock(cards={})
        self.assertIsNone(decisions._retechnique(ctx, None, "gone"))
        ctx.items.assert_not_called()

    def test_a_node_with_no_list_has_no_items(self):
        Node.objects.filter(pk=self.technique_node.pk).update(config={})
        cache.clear()
        self.assertEqual(technique.list_items("en"), [])

    def test_a_malformed_item_id_is_a_bad_technique(self):
        self.as_reviewer()
        self.reviewed()
        run = MeasurementRun.objects.get(pk=self.run.pk)
        with self.assertRaises(decisions.ActionError) as raised:
            technique.change(run, self.target("xrf7"), "nope")
        self.assertEqual(raised.exception.reason, "bad_technique")


class SequenceTests(TechniqueCase):
    def test_nothing_becomes_ready_unasked_after_a_change(self):
        self.as_reviewer()
        self.upload("X7_f1r.mca", elio_for(1))
        self.upload("X8_f1r.mca", elio_for(2))
        self.upload("X7_f1r_bis.mca", elio_for(3))
        self.reviewed()
        for key, wanted in (("xrf7", "ftir"), ("xrf7", "xrf"), ("xrf8", "plain")):
            self.done(key, wanted)
            self.assertEqual(unasked(self.run), [])
