import hashlib
import uuid
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext

from arches.app.models.models import File, Node, NodeGroup, ResourceInstance, TileModel
from arches.app.utils.permission_backend import (
    assign_perm,
    user_can_edit_resource,
    user_can_read_resource,
)

from manuspectrum.constants.xy_presets import TECHNIQUE_PRESETS
from manuspectrum.measurement_files import catalogue
from manuspectrum.permissions.memo import resource_permission_memo
from tests.explorer_fixtures import ExplorerCase

RETIRED = "d95d9c0e-0e2c-4450-93a3-d788b91abcc8"
XRF_ITEM = next(i for i, preset in TECHNIQUE_PRESETS.items() if preset == "xrf")
FORS_ITEM = next(i for i, preset in TECHNIQUE_PRESETS.items() if preset != "xrf")

EXTRA_NODES = [
    ("analysis", "note_about_location", "string", "an_location"),
    ("analysis", "label_of_annotation_location", "string", "an_location"),
    ("analysis", "filename", "non-localized-string", "an_data"),
    ("project", "studied_object", "resource-instance-list", "proj_studied"),
    ("analysis", "value_of_identifier", "string", "an_identifier"),
]


class CatalogueCase(ExplorerCase):
    """One Document, two Components, two Projects, four Analyses.

    ``a_link`` (component 1, project P1, XRF) has raw + CSV paired by
    ``msSourceFileId``; ``a_name`` (component 2, P2) raw + CSV paired by name;
    ``a_raw`` (the Document itself, P1) a raw file alone; ``a_retired``
    (component 1, P2) is Retired, no file.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        groups = {}
        for slug, alias, datatype, key in EXTRA_NODES:
            groups.setdefault(
                key,
                NodeGroup.objects.create(
                    nodegroupid=uuid.uuid4(),
                    cardinality="1" if key == "an_data" else "n",
                ),
            )
            cls.nodes[(slug, alias)] = Node.objects.create(
                nodeid=uuid.uuid4(),
                graph=cls.graphs[slug],
                nodegroup=groups[key],
                name=alias,
                alias=alias,
                datatype=datatype,
                istopnode=False,
            )
        files_group = cls.nodes[("analysis", "measurement_point_data")].nodegroup
        files_group.parentnodegroup = groups["an_data"]
        files_group.save()
        cls.data_group = groups["an_data"]

        new = cls.new_resource
        cls.document = new("document", "Catalogue manuscript")
        cls.comp1 = new("component", "f. 1r")
        cls.comp2 = new("component", "f. 2v")
        cls.p1 = new("project", "Project one")
        cls.p2 = new("project", "Project two")
        cls.a_link = new("analysis", "A link")
        cls.a_name = new("analysis", "B name")
        cls.a_raw = new("analysis", "C raw")
        cls.a_retired = new("analysis", "D retired", state=RETIRED)
        for comp in (cls.comp1, cls.comp2):
            cls.tile(comp, "item_visual_is_part_of_document", cls.refs(cls.document))
        for analysis, target, project in (
            (cls.a_link, cls.comp1, cls.p1),
            (cls.a_name, cls.comp2, cls.p2),
            (cls.a_raw, cls.document, cls.p1),
            (cls.a_retired, cls.comp1, cls.p2),
        ):
            cls.tile(analysis, "component_observed", cls.refs(target))
            cls.tile(analysis, "analysis_by_project", cls.refs(project))
        for project in (cls.p1, cls.p2):
            cls.tile(project, "studied_object", cls.refs(cls.document))
        cls.tile(
            cls.a_link,
            "analysis_technique_used",
            [
                {
                    "uri": "https://example.org/xrf",
                    "list_id": str(uuid.uuid4()),
                    "labels": [
                        {
                            "id": str(uuid.uuid4()),
                            "value": "X-ray fluorescence",
                            "language_id": "en",
                            "list_item_id": XRF_ITEM,
                            "valuetype_id": "prefLabel",
                        },
                        {
                            "id": str(uuid.uuid4()),
                            "value": "Fluorescence X",
                            "language_id": "fr",
                            "list_item_id": XRF_ITEM,
                            "valuetype_id": "prefLabel",
                        },
                    ],
                }
            ],
        )
        cls.tile_values(
            cls.a_link,
            "analysis",
            note_about_location="Upper margin",
            label_of_annotation_location="Zone 7",
        )
        cls.tile(cls.a_link, "filename", "a-point-01", slug="analysis")
        for order, identifier in enumerate(("ID-1", "ID-2")):
            tile = cls.tile(
                cls.a_link,
                "value_of_identifier",
                cls.string_value(identifier),
                slug="analysis",
            )
            TileModel.objects.filter(pk=tile.pk).update(sortorder=order)
        cls.parent_tile = TileModel.objects.get(
            resourceinstance=cls.a_link, nodegroup=cls.data_group
        )

    def setUp(self):
        super().setUp()
        raw = self.stored_file(self.a_link, "a.mca", b"raw")
        csv = self.stored_file(self.a_link, "converted.csv", b"x,y\n")
        self.link_source(self.a_link, csv, raw)
        self.stored_file(self.a_name, "b.0", b"raw")
        self.stored_file(self.a_name, "b.0.csv", b"x,y\n")
        self.stored_file(self.a_raw, "c.mca", b"raw")

    def link_source(self, analysis, csv_id, raw_id):
        node = self.nodes[("analysis", "measurement_point_data")]
        tile = TileModel.objects.get(
            resourceinstance=analysis, nodegroup_id=node.nodegroup_id
        )
        entries = tile.data[str(node.nodeid)]
        for entry in entries:
            if entry["file_id"] == csv_id:
                entry["msSourceFileId"] = raw_id
                entry["msSourceSha256"] = "ab" * 32
        TileModel.objects.filter(pk=tile.pk).update(data=tile.data)

    def add_analyses(self, count):
        for i in range(count):
            analysis = self.new_resource("analysis", f"Extra {self.extra_count}")
            self.extra_count += 1
            self.tile(analysis, "component_observed", self.refs(self.comp1))
            self.tile(analysis, "analysis_by_project", self.refs(self.p1))

    extra_count = 0

    def cards(self, user=None, project=None):
        found = catalogue.document_analyses(
            self.document.pk, user or self.editor, project and project.pk
        )
        return {card.name: card for card in found}


class DocumentAnalysesTests(CatalogueCase):
    def test_lists_the_analyses_of_the_document_and_its_components(self):
        self.assertEqual(list(self.cards()), ["A link", "B name", "C raw", "D retired"])

    def test_under_a_memo_the_query_count_does_not_grow_with_the_analyses(self):
        def measured():
            with resource_permission_memo(self.editor):
                with CaptureQueriesContext(connection) as queries:
                    self.cards()
            return len(queries)

        self.add_analyses(2)
        measured()
        self.add_analyses(4)
        few = measured()
        self.add_analyses(6)
        self.assertEqual(measured(), few)

    def test_project_keeps_only_its_analyses(self):
        self.assertEqual(list(self.cards(project=self.p1)), ["A link", "C raw"])
        self.assertEqual(list(self.cards(project=self.p2)), ["B name", "D retired"])

    def test_projects_of_each_analysis(self):
        card = self.cards()["A link"]
        self.assertEqual(card.projects, (str(self.p1.pk),))

    def test_retired_analysis_is_not_editable(self):
        cards = self.cards()
        self.assertFalse(cards["D retired"].editable)
        self.assertTrue(cards["A link"].editable)

    def test_technique_label_ids_and_preset(self):
        card = self.cards()["A link"]
        self.assertEqual(card.technique_ids, (XRF_ITEM,))
        self.assertEqual(
            card.technique_label, {"en": "X-ray fluorescence", "fr": "Fluorescence X"}
        )
        self.assertEqual(card.technique_preset, "xrf")
        none = self.cards()["B name"]
        self.assertEqual((none.technique_ids, none.technique_preset), ((), None))

    def test_several_techniques_give_no_preset(self):
        self.assertIsNone(catalogue._preset((XRF_ITEM, FORS_ITEM)))
        self.assertIsNone(catalogue._preset((XRF_ITEM, "unknown")))
        self.assertEqual(catalogue._preset((XRF_ITEM,)), "xrf")

    def test_folio_sources(self):
        self.assertEqual(
            self.cards()["A link"].folio_sources,
            ("A link", "f. 1r", "Upper margin", "Zone 7", "a-point-01"),
        )
        self.assertEqual(self.cards()["C raw"].folio_sources, ("C raw",))

    def test_a_card_lists_the_identifiers_of_its_analysis(self):
        self.assertEqual(self.cards()["A link"].identifiers, ("ID-1", "ID-2"))
        self.assertEqual(self.cards()["B name"].identifiers, ())

    def test_parent_tile(self):
        self.assertEqual(
            self.cards()["A link"].parent_tile_id, str(self.parent_tile.pk)
        )
        self.assertIsNone(self.cards()["B name"].parent_tile_id)

    def test_csv_twin_by_source_link_and_by_name(self):
        by_name = {f.name: f for f in self.cards()["A link"].files}
        self.assertTrue(by_name["a.mca"].has_csv_twin)
        self.assertTrue(by_name["a.mca"].is_raw)
        self.assertFalse(by_name["converted.csv"].is_raw)
        self.assertEqual(by_name["converted.csv"].sha256, "ab" * 32)
        self.assertEqual(by_name["converted.csv"].extension, "csv")
        named = {f.name: f for f in self.cards()["B name"].files}
        self.assertTrue(named["b.0"].has_csv_twin)
        self.assertIsNone(named["b.0"].sha256)

    def test_raw_alone_has_no_twin(self):
        (stored,) = self.cards()["C raw"].files
        self.assertTrue(stored.is_raw)
        self.assertFalse(stored.has_csv_twin)

    def test_stored_sha256_reads_the_bytes_once_asked(self):
        card = self.cards()["C raw"]
        file_id = card.files[0].file_id
        self.assertEqual(
            catalogue.stored_sha256(file_id, card.id),
            hashlib.sha256(b"raw").hexdigest(),
        )
        self.assertIsNone(catalogue.stored_sha256(uuid.uuid4(), card.id))

    def test_a_file_of_another_analysis_is_not_read(self):
        cards = self.cards()
        file_id = cards["C raw"].files[0].file_id
        self.assertIsNone(catalogue.stored_file(file_id, cards["A link"].id))
        self.assertIsNone(catalogue.stored_sha256(file_id, cards["A link"].id))
        File.objects.filter(pk=file_id).update(tile=None)
        self.assertIsNone(catalogue.stored_file(file_id, cards["C raw"].id))

    def test_unreadable_document_is_refused(self):
        outsider = User.objects.create_user("catalogue_outsider", password="pw")
        outsider.groups.add(Group.objects.get(name="Resource Editor"))
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", outsider, self.document)
        with self.assertRaises(PermissionDenied):
            catalogue.document_analyses(self.document.pk, outsider)

    def test_unknown_document_is_refused(self):
        with self.assertRaises(PermissionDenied):
            catalogue.document_analyses(uuid.uuid4(), self.editor)

    def test_unreadable_analysis_is_left_out(self):
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, self.a_raw)
        self.assertNotIn("C raw", self.cards())

    def test_query_count_does_not_grow_with_the_analyses(self):
        with CaptureQueriesContext(connection) as small:
            self.cards()
        for index in range(6):
            analysis = self.new_resource("analysis", f"E extra {index}")
            self.tile(analysis, "component_observed", self.refs(self.comp2))
            self.stored_file(analysis, f"e{index}.mca", b"raw")
        with CaptureQueriesContext(connection) as large:
            self.cards()
        # permission checks (read, edit) cost a bounded number each; the rest is per role
        self.assertLessEqual(len(large) - len(small), 6 * 6, (len(small), len(large)))


class UnresolvedRoleTests(CatalogueCase):
    """A model that lacks a role node answers as if the role held no link."""

    def unresolve(self, slug, alias):
        Node.objects.filter(pk=self.nodes[(slug, alias)].pk).update(
            alias=f"{alias}_gone"
        )
        cache.clear()

    def test_document_components_without_the_part_of_role_are_none(self):
        self.assertEqual(
            sorted(catalogue.document_components(self.document.pk)),
            sorted([str(self.comp1.pk), str(self.comp2.pk)]),
        )
        self.unresolve("component", "item_visual_is_part_of_document")
        self.assertEqual(catalogue.document_components(self.document.pk), [])

    def test_observes_document_reads_the_components_itself_when_not_given_them(self):
        self.assertTrue(catalogue.observes_document(self.a_link.pk, self.document.pk))
        self.assertTrue(
            catalogue.observes_document(
                self.a_link.pk, self.document.pk, self.p1.pk, [str(self.comp1.pk)]
            )
        )
        self.assertFalse(
            catalogue.observes_document(self.a_link.pk, self.document.pk, self.p2.pk)
        )

    def test_an_analysis_that_observes_nothing_of_the_document_does_not_observe_it(
        self,
    ):
        stranger = self.new_resource("analysis", "Observes nothing")
        self.assertFalse(catalogue.observes_document(stranger.pk, self.document.pk))

    def test_observes_document_fails_closed_without_the_observed_role(self):
        self.unresolve("analysis", "component_observed")
        self.assertFalse(catalogue.observes_document(self.a_raw.pk, self.document.pk))

    def test_observes_document_fails_closed_without_the_project_role(self):
        self.assertTrue(
            catalogue.observes_document(self.a_raw.pk, self.document.pk, self.p1.pk)
        )
        self.unresolve("analysis", "analysis_by_project")
        self.assertFalse(
            catalogue.observes_document(self.a_raw.pk, self.document.pk, self.p1.pk)
        )

    def test_the_status_lists_no_other_project_without_the_studied_role(self):
        self.unresolve("project", "studied_object")
        status = catalogue.document_status(self.document.pk, self.editor)
        self.assertEqual(status["other_projects"], [])
        self.assertEqual(status["analyses"], 4)


class FileEdgeTests(CatalogueCase):
    def test_a_stored_file_whose_bytes_are_gone_has_no_hash(self):
        card = self.cards()["C raw"]
        file_id = card.files[0].file_id
        row = File.objects.get(pk=file_id)
        row.path.storage.delete(row.path.name)
        self.assertIsNone(catalogue.stored_sha256(file_id, card.id))

    def test_a_name_in_a_language_other_than_english_is_still_shown(self):
        self.assertEqual(catalogue._plain({"fr": ["Seul"], "de": ["Allein"]}), "Seul")
        self.assertEqual(catalogue._plain({"en": [], "fr": []}), "")
        self.assertEqual(catalogue._plain({"en": ["One"], "fr": ["Un"]}), "One")


class DocumentStatusTests(CatalogueCase):
    def test_counts(self):
        status = catalogue.document_status(self.document.pk, self.editor)
        self.assertEqual(status["analyses"], 4)
        self.assertEqual(status["complete"], 2)
        self.assertEqual(status["raw_without_csv"], 1)
        self.assertEqual(status["without_file"], 1)
        self.assertEqual(
            {tuple(e["technique_ids"]): e["analyses"] for e in status["by_technique"]},
            {(XRF_ITEM,): 1, (): 3},
        )

    def test_each_technique_carries_the_state_counts(self):
        status = catalogue.document_status(self.document.pk, self.editor)
        states = ("complete", "raw_without_csv", "without_file", "csv_only")
        for entry in status["by_technique"]:
            self.assertEqual(sum(entry[k] for k in states), entry["analyses"])
        for key in states:
            self.assertEqual(sum(e[key] for e in status["by_technique"]), status[key])

    def test_other_projects_lists_the_second_project(self):
        status = catalogue.document_status(
            self.document.pk, self.editor, project_id=self.p1.pk
        )
        self.assertEqual(status["analyses"], 2)
        self.assertEqual(
            status["other_projects"],
            [{"project_id": str(self.p2.pk), "name": "Project two", "analyses": 2}],
        )

    def test_an_unreadable_analysis_of_another_project_is_not_counted(self):
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, self.a_name)
        status = catalogue.document_status(
            self.document.pk, self.editor, project_id=self.p1.pk
        )
        self.assertEqual(status["other_projects"][0]["analyses"], 1)

    def test_without_project_both_studying_projects_are_listed(self):
        status = catalogue.document_status(self.document.pk, self.editor)
        self.assertEqual(
            [p["name"] for p in status["other_projects"]],
            ["Project one", "Project two"],
        )

    def test_an_analysis_with_only_a_csv_counts_as_csv_only(self):
        analysis = self.new_resource("analysis", "F csv only")
        self.tile(analysis, "component_observed", self.refs(self.comp2))
        self.stored_file(analysis, "only.csv", b"x,y\n")
        status = catalogue.document_status(self.document.pk, self.editor)
        self.assertEqual(status["csv_only"], 1)
        self.assertEqual(status["analyses"], 5)

    def test_an_unreadable_other_project_is_not_listed(self):
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, self.p2)
        status = catalogue.document_status(
            self.document.pk, self.editor, project_id=self.p1.pk
        )
        self.assertEqual(status["other_projects"], [])

    def test_single_studying_project_lists_nothing(self):
        TileModel.objects.filter(resourceinstance=self.p2).exclude(
            nodegroup_id=self.nodes[("project", "label_of_name")].nodegroup_id
        ).delete()
        status = catalogue.document_status(self.document.pk, self.editor)
        self.assertEqual(status["other_projects"], [])


class EditableDocumentsTests(CatalogueCase):
    def names(self, *args, **kwargs):
        return [d["name"] for d in catalogue.editable_documents(*args, **kwargs)]

    def test_lists_documents_with_an_editable_analysis(self):
        self.assertIn("Catalogue manuscript", self.names(self.editor))

    def test_an_analysis_observing_two_components_lists_its_document_once(self):
        document = self.new_resource("document", "Twin manuscript")
        first = self.new_resource("component", "f. 3r")
        second = self.new_resource("component", "f. 3v")
        for component in (first, second):
            self.tile(component, "item_visual_is_part_of_document", self.refs(document))
        analysis = self.new_resource("analysis", "Twin analysis")
        self.tile(analysis, "component_observed", self.refs(first, second))
        self.assertEqual(self.names(self.editor, query="twin"), ["Twin manuscript"])
        cards = catalogue.document_analyses(document.pk, self.editor)
        self.assertEqual([card.name for card in cards], ["Twin analysis"])

    def test_project_restricts_to_its_studied_documents(self):
        self.assertEqual(
            self.names(self.editor, project_id=self.p1.pk), ["Catalogue manuscript"]
        )
        other = self.new_resource("project", "Empty project")
        self.assertEqual(self.names(self.editor, project_id=other.pk), [])

    def test_document_with_only_retired_analyses_is_left_out(self):
        for analysis in (self.a_link, self.a_name, self.a_raw):
            ResourceInstance.objects.filter(pk=analysis.pk).update(
                resource_instance_lifecycle_state_id=RETIRED
            )
        self.assertNotIn("Catalogue manuscript", self.names(self.editor))

    def test_query_filters_names_and_cap(self):
        self.assertEqual(
            self.names(self.editor, query="catalogue"), ["Catalogue manuscript"]
        )
        self.assertEqual(self.names(self.editor, query="zzz"), [])
        for index in range(55):
            document = self.new_resource("document", f"Doc {index:02d}")
            analysis = self.new_resource("analysis", f"Z {index}")
            self.tile(analysis, "component_observed", self.refs(document))
        listed = catalogue.editable_documents(self.editor, query="doc ")
        self.assertEqual(len(listed), 50)
        self.assertEqual(listed[0]["name"], "Doc 00")

    def test_an_explicit_limit_and_the_module_default(self):
        for index in range(3):
            document = self.new_resource("document", f"Lim {index}")
            analysis = self.new_resource("analysis", f"Lim analysis {index}")
            self.tile(analysis, "component_observed", self.refs(document))
        self.assertEqual(len(self.names(self.editor, query="lim ", limit=2)), 2)
        with mock.patch.object(catalogue, "EDITABLE_DOCUMENTS_LIMIT", 1):
            self.assertEqual(len(self.names(self.editor, query="lim ")), 1)

    def test_the_query_ignores_accents_and_case(self):
        document = self.new_resource("document", "Évêque")
        analysis = self.new_resource("analysis", "Evêque analysis")
        self.tile(analysis, "component_observed", self.refs(document))
        self.assertEqual(self.names(self.editor, query="EVEQUE"), ["Évêque"])

    def test_unreadable_document_is_left_out(self):
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, self.document)
        self.assertNotIn("Catalogue manuscript", self.names(self.editor))


class PermissionRowsTests(CatalogueCase):
    def test_the_rows_keep_the_name_deferred_and_the_answers_unchanged(self):
        ids = [self.a_link.pk, self.a_raw.pk, self.document.pk]
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", self.editor, self.a_raw)
        rows = catalogue._permission_rows(ids)
        self.assertEqual(set(rows), {str(i) for i in ids})
        full = {r.pk: r for r in ResourceInstance.objects.filter(pk__in=ids)}
        for row in rows.values():
            self.assertIn("name", row.get_deferred_fields())
            self.assertIn("descriptors", row.get_deferred_fields())
        outsider = User.objects.create_user("catalogue_outsider", password="pw")
        for user in (self.editor, outsider):
            for key, row in rows.items():
                other = full[row.pk]
                self.assertEqual(
                    user_can_read_resource(user, resource=row),
                    user_can_read_resource(user, resource=other),
                )
                self.assertEqual(
                    user_can_edit_resource(user, resource=row),
                    user_can_edit_resource(user, resource=other),
                )
        self.assertFalse(
            user_can_read_resource(self.editor, resource=rows[str(self.a_raw.pk)])
        )

    def test_the_checks_of_the_catalogue_load_no_deferred_field(self):
        seen = []

        def spy(check):
            def wrapped(user, resource=None, **kwargs):
                seen.append(resource.get_deferred_fields())
                with CaptureQueriesContext(connection) as queries:
                    answer = check(user, resource=resource, **kwargs)
                reloads = [
                    q["sql"]
                    for q in queries.captured_queries
                    if '"resource_instances"' in q["sql"]
                ]
                self.assertEqual(reloads, [])
                return answer

            return wrapped

        with resource_permission_memo(self.editor):
            with (
                mock.patch.object(
                    catalogue, "user_can_read_resource", spy(user_can_read_resource)
                ),
                mock.patch.object(
                    catalogue, "user_can_edit_resource", spy(user_can_edit_resource)
                ),
            ):
                catalogue.editable_documents(self.editor)
        self.assertTrue(seen)
        self.assertTrue(all("name" in deferred for deferred in seen))

    def test_editable_documents_query_count_does_not_grow_with_the_documents(self):
        def measured():
            with resource_permission_memo(self.editor):
                with CaptureQueriesContext(connection) as queries:
                    catalogue.editable_documents(self.editor)
            return len(queries)

        def add(count, tag):
            for index in range(count):
                document = self.new_resource("document", f"Grow {tag} {index}")
                analysis = self.new_resource("analysis", f"Grow a {tag} {index}")
                self.tile(analysis, "component_observed", self.refs(document))

        add(2, "a")
        measured()
        add(6, "b")
        few = measured()
        add(12, "c")
        self.assertEqual(measured(), few)


class DocumentNameTests(CatalogueCase):
    def test_names_a_readable_document(self):
        self.assertEqual(
            catalogue.document_name(self.document.pk, self.editor),
            "Catalogue manuscript",
        )

    def test_an_unknown_or_unreadable_document_is_refused(self):
        with self.assertRaises(PermissionDenied):
            catalogue.document_name(uuid.uuid4(), self.editor)

    def test_fold_drops_accents_and_case(self):
        self.assertEqual(catalogue.fold("Évêque ǅ"), catalogue.fold("eveque ǆ"))
        self.assertEqual(catalogue.fold(None), "")


def stored(name, *, raw, twin=False, file_id=None):
    return catalogue.StoredFile(
        file_id=file_id or name,
        name=name,
        extension=name.rsplit(".", 1)[-1],
        is_raw=raw,
        has_csv_twin=twin,
        sha256=None,
    )


def entry(*roles, source=None):
    return {"roles": roles, "source_file_id": source}


class AnalysisStateTests(SimpleTestCase):
    def test_the_table(self):
        raw, twinned = stored("a.0", raw=True), stored("b.0", raw=True, twin=True)
        cases = [
            ([], [], "without_file"),
            ([], [entry("csv")], "csv_only"),
            ([raw], [entry("raw", "csv")], "raw_without_csv"),
            (
                [raw, stored("c.0", raw=True)],
                [entry("csv", source="c.0")],
                "raw_without_csv",
            ),
            ([raw, stored("c.0", raw=True)], [], "raw_without_csv"),
            ([twinned], [], "complete"),
            ([raw], [], "raw_without_csv"),
            ([raw], [entry("csv", source="a.0")], "complete"),
            ([], [entry("raw", "csv")], "complete"),
            ([], [entry("raw")], "raw_without_csv"),
            ([stored("d.csv", raw=False)], [], "csv_only"),
            ([], [entry()], "without_file"),
        ]
        for files, incoming, expected in cases:
            with self.subTest(files=files, incoming=incoming):
                self.assertEqual(catalogue.analysis_state(files, incoming), expected)

    def test_incoming_defaults_to_nothing(self):
        self.assertEqual(catalogue.analysis_state([]), "without_file")


class TwoComponentAnalysisTests(CatalogueCase):
    def setUp(self):
        super().setUp()
        self.both = self.new_resource("analysis", "E both")
        self.tile(self.both, "component_observed", self.refs(self.comp1, self.comp2))
        self.tile(self.both, "analysis_by_project", self.refs(self.p1))

    def test_an_analysis_observing_two_components_is_listed_once(self):
        self.assertEqual(
            list(self.cards()), ["A link", "B name", "C raw", "D retired", "E both"]
        )

    def test_it_is_counted_once_in_the_status(self):
        status = catalogue.document_status(self.document.pk, self.editor)

        self.assertEqual(status["analyses"], 5)
        self.assertEqual(status["without_file"], 2)

    def test_its_document_is_listed_once(self):
        found = catalogue.editable_documents(self.editor)

        self.assertEqual([d["name"] for d in found].count("Catalogue manuscript"), 1)
