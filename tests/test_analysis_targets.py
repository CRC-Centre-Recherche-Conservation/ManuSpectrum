import uuid
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache

from arches.app.models.models import GraphModel, Node, NodeGroup, ResourceInstance
from arches.app.utils.permission_backend import assign_perm
from arches.extensions.controlled_lists.models import List, ListItem, ListItemValue

from manuspectrum.analysis_batches import targets
from manuspectrum.constants.xy_presets import TECHNIQUE_PRESETS, XY_PRESETS
from manuspectrum.measurement_files import decisions
from manuspectrum.models import AnalysisSetting, MeasurementRun
from tests.explorer_fixtures import ACTIVE, LIFECYCLE
from tests.test_measurement_catalogue import CatalogueCase

INSTRUMENT_GRAPH = "5c0e7a1b-2d43-4f68-9a15-8b3e6f0c4d27"
XRF_ITEMS = [i for i, preset in TECHNIQUE_PRESETS.items() if preset == "xrf"]
OTHER_ITEM = next(
    i for i, preset in TECHNIQUE_PRESETS.items() if preset not in ("xrf", "libs")
)


def cell(value):
    return {"value": value}


def make_list(cls, role, items):
    """A controlled list of ``(id, en, fr)`` set as the ``controlledList`` of a role's node."""
    vocab = List.objects.create(name=f"campaign.{role[1]}")
    for order, (item_id, en, fr) in enumerate(items):
        item = ListItem.objects.create(
            id=item_id,
            list=vocab,
            uri=f"https://example.org/{item_id}",
            sortorder=order,
        )
        for language, text in (("en", en), ("fr", fr)):
            ListItemValue.objects.create(
                list_item=item,
                valuetype_id="prefLabel",
                language_id=language,
                value=text,
            )
    Node.objects.filter(pk=cls.nodes[role].pk).update(
        config={"controlledList": str(vocab.pk)}
    )
    return vocab


def offer(case, role, *slugs):
    """Make the node of *role* (``(model slug, alias)``) point at the models *slugs*, as the designer's node form does, and drop the memoised graph indexes."""
    slug, alias = role
    node = Node.objects.filter(graph=case.graphs[slug], alias=alias).first()
    node = node or Node.objects.create(
        nodeid=uuid.uuid4(),
        graph=case.graphs[slug],
        nodegroup=NodeGroup.objects.create(nodegroupid=uuid.uuid4()),
        name=alias,
        alias=alias,
        datatype="resource-instance-list",
        istopnode=False,
    )
    node.config = {"graphs": [{"graphid": str(case.graphs[s].pk)} for s in slugs]}
    node.save()
    cache.clear()


def make_lists(cls):
    """The technique, component type and colour lists, and an Instrument model with one Instrument."""
    cls.technique_ids = [XRF_ITEMS[0], XRF_ITEMS[1], OTHER_ITEM]
    make_list(
        cls,
        ("analysis", "analysis_technique_used"),
        [
            (XRF_ITEMS[0], "Handheld XRF", "Fluorescence X de poche"),
            (XRF_ITEMS[1], "Portable XRF", "Fluorescence X portable"),
            (OTHER_ITEM, "Other technique", "Autre technique"),
        ],
    )
    cls.type_item, cls.colour_item = str(uuid.uuid4()), str(uuid.uuid4())
    make_list(cls, ("component", "type"), [(cls.type_item, "Initial", "Lettrine")])
    make_list(cls, ("component", "color_features"), [(cls.colour_item, "Blue", "Bleu")])
    cls.graphs["instrument"] = GraphModel.objects.create(
        graphid=INSTRUMENT_GRAPH,
        name="instrument",
        slug="instrument",
        isresource=True,
        is_active=True,
        resource_instance_lifecycle_id=LIFECYCLE,
    )
    group = NodeGroup.objects.create(nodegroupid=uuid.uuid4(), cardinality="n")
    Node.objects.create(
        nodeid=uuid.uuid4(),
        graph=cls.graphs["instrument"],
        nodegroup=group,
        name="label_of_name",
        alias="label_of_name",
        datatype="string",
        istopnode=False,
    )
    cls.instrument = ResourceInstance.objects.create(
        graph=cls.graphs["instrument"], resource_instance_lifecycle_state_id=ACTIVE
    )
    offer(cls, ("analysis", "performed_by_actor"), "person", "group")
    offer(cls, ("analysis", "instrument"), "instrument")


class TargetsCase(CatalogueCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_lists(cls)

    def setUp(self):
        super().setUp()
        self.user = self.editor

    def run_with(self, **options):
        return MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.user,
            document_id=self.document.pk,
            language="en",
            kind="analyses",
            options=options,
        )


class ToDecideTests(TargetsCase):
    def test_a_family_without_choice_is_to_decide_once(self):
        decide = targets.to_decide(
            [{"technique": cell("xrf")}, {"technique": cell("xrf")}], {}, self.user
        )
        self.assertEqual([(d.kind, d.key) for d in decide], [("technique", "xrf")])

    def test_the_notice_lists_the_candidates_of_the_family(self):
        (found,) = targets.to_decide([{"technique": cell("xrf")}], {}, self.user)
        self.assertEqual([c["id"] for c in found.detail["candidates"]], XRF_ITEMS[:2])

    def test_the_candidates_follow_the_language_of_the_run_accents_folded(self):
        vocab = ListItem.objects.get(pk=OTHER_ITEM).list
        for order, (item_id, en, fr) in enumerate(
            (
                (uuid.uuid4(), "Alpha", "Zèbre"),
                (uuid.uuid4(), "Beta", "Écran"),
            ),
            start=10,
        ):
            item = ListItem.objects.create(
                id=item_id,
                list=vocab,
                uri=f"https://example.org/{item_id}",
                sortorder=order,
            )
            for language, text in (("en", en), ("fr", fr)):
                ListItemValue.objects.create(
                    list_item=item,
                    valuetype_id="prefLabel",
                    language_id=language,
                    value=text,
                )
        cache.clear()

        def shown(language):
            (found,) = targets.to_decide(
                [{"technique": cell("libs")}], {}, self.user, language=language
            )
            texts = [c["labels"][language] for c in found.detail["candidates"]]
            return [t for t in texts if t in {"Alpha", "Beta", "Écran", "Zèbre"}]

        self.assertEqual(shown("en"), ["Alpha", "Beta"])
        self.assertEqual(shown("fr"), ["Écran", "Zèbre"])

    def test_a_remembered_technique_is_proposed_not_applied(self):
        AnalysisSetting.objects.create(
            user=self.user, kind="technique", key="xrf", value=XRF_ITEMS[0]
        )
        (found,) = targets.to_decide([{"technique": cell("xrf")}], {}, self.user)
        self.assertEqual(found.detail["remembered"], XRF_ITEMS[0])

    def test_a_remembered_item_that_left_the_list_is_not_proposed(self):
        AnalysisSetting.objects.create(
            user=self.user, kind="technique", key="xrf", value=str(uuid.uuid4())
        )
        (found,) = targets.to_decide([{"technique": cell("xrf")}], {}, self.user)
        self.assertIsNone(found.detail["remembered"])

    def test_a_chosen_technique_asks_nothing(self):
        options = {"techniques": {"xrf": XRF_ITEMS[1]}}
        self.assertEqual(
            targets.to_decide([{"technique": cell("xrf")}], options, self.user), []
        )

    def test_a_choice_outside_the_list_asks_again(self):
        options = {"techniques": {"xrf": str(uuid.uuid4())}}
        decide = targets.to_decide([{"technique": cell("xrf")}], options, self.user)
        self.assertEqual([d.key for d in decide], ["xrf"])

    def test_rows_sharing_page_and_word_are_one_component_group(self):
        cells = [
            {"folio": cell("12v"), "word": cell("Lettrine")},
            {"folio": cell("12v"), "word": cell("lettrine ")},
        ]
        (found,) = [
            d
            for d in targets.to_decide(cells, {"techniques": {}}, self.user)
            if d.kind == "component"
        ]
        self.assertEqual(found.key, "12v|lettrine")

    def test_the_group_names_its_rows_when_their_keys_are_given(self):
        cells = [{"folio": cell("12v"), "word": cell("Lettrine")}] * 2
        (found,) = targets.to_decide(cells, {}, self.user, keys=["a", "b"])
        self.assertEqual(found.rows, ("a", "b"))
        self.assertEqual(found.detail["folio"], "12v")
        self.assertEqual(found.detail["word"], "Lettrine")

    def test_a_row_without_word_asks_nothing(self):
        decide = targets.to_decide([{"folio": cell("12v")}, {}], {}, self.user)
        self.assertEqual(decide, [])

    def test_a_chosen_component_asks_nothing(self):
        cells = [{"word": cell("Lettrine")}]
        for entry in (
            {"action": "document"},
            {"action": "existing", "component": str(self.comp1.pk)},
            {
                "action": "create",
                "name": {"en": "Initial", "fr": "Lettrine"},
                "type": self.type_item,
                "colour": None,
            },
        ):
            options = {"components": {"-|lettrine": entry}}
            self.assertEqual(targets.to_decide(cells, options, self.user), [], entry)

    def test_a_creation_without_both_languages_asks_again(self):
        entry = {"action": "create", "name": {"en": "Initial"}, "type": self.type_item}
        decide = targets.to_decide(
            [{"word": cell("Lettrine")}],
            {"components": {"-|lettrine": entry}},
            self.user,
        )
        self.assertEqual([d.key for d in decide], ["-|lettrine"])

    def test_a_component_of_the_document_with_that_name_is_proposed(self):
        (found,) = targets.to_decide(
            [{"word": cell("f. 1r")}],
            {},
            self.user,
            document_id=self.document.pk,
        )
        self.assertEqual(
            found.detail["proposals"],
            [
                {
                    "component": str(self.comp1.pk),
                    "reason": "name",
                    "name": "f. 1r",
                }
            ],
        )

    def test_an_export_zone_of_the_page_and_word_marks_the_proposal(self):
        options = {"component_zones": [{"label": "f. 1r", "folio": "1r"}]}
        (found,) = targets.to_decide(
            [{"folio": cell("1r"), "word": cell("f. 1r")}],
            options,
            self.user,
            document_id=self.document.pk,
        )
        self.assertEqual(found.detail["proposals"][0]["reason"], "zone")

    IMAGE = "https://h.example/iiif/3/f1r.tif"

    def at(self, x, y, image=None):
        return {
            "image": image or self.IMAGE,
            "width": 1000,
            "height": 1500,
            "shape": "point",
            "x": x,
            "y": y,
        }

    def zone(self, label, x, y, w, h, folio="1r", image=None):
        return {
            "label": label,
            "folio": folio,
            "position": {**self.at(x, y, image), "shape": "rect", "w": w, "h": h},
        }

    def proposed(self, zones, position, folio="1r", word="ring"):
        cells = {"folio": cell(folio), "word": cell(word)}
        if position is not None:
            cells["position"] = cell(position)
        (found,) = targets.to_decide(
            [cells],
            {"component_zones": zones},
            self.user,
            document_id=self.document.pk,
        )
        return found.detail["proposals"]

    def test_a_point_inside_a_component_zone_is_proposed_that_component(self):
        zones = [self.zone("f. 1r", 100, 100, 400, 400)]
        self.assertEqual(
            self.proposed(zones, self.at(200, 200)),
            [{"component": str(self.comp1.pk), "reason": "zone", "name": "f. 1r"}],
        )

    def test_a_frame_of_an_imaging_row_inside_a_component_zone_proposes_that_component(
        self,
    ):
        zones = [self.zone("f. 1r", 100, 100, 400, 400)]
        frames = {
            "frames": [
                {**self.at(200, 200), "shape": "rect", "w": 10, "h": 10},
                {**self.at(5, 5, "https://h.example/other"), "shape": "rect"},
            ]
        }
        self.assertEqual(
            self.proposed(zones, frames),
            [{"component": str(self.comp1.pk), "reason": "zone", "name": "f. 1r"}],
        )
        outside = {"frames": [{**self.at(900, 900), "shape": "rect", "w": 5, "h": 5}]}
        self.assertEqual(self.proposed(zones, outside), [])

    def test_a_point_outside_every_zone_is_proposed_nothing(self):
        zones = [self.zone("f. 1r", 100, 100, 400, 400)]
        self.assertEqual(self.proposed(zones, self.at(900, 900)), [])

    def test_a_row_without_position_is_proposed_nothing(self):
        zones = [self.zone("f. 1r", 100, 100, 400, 400)]
        self.assertEqual(self.proposed(zones, None), [])
        self.assertEqual(self.proposed(zones, {"shape": "none"}), [])

    def test_of_two_overlapping_zones_the_smallest_proposes(self):
        zones = [
            self.zone("f. 1r", 0, 0, 900, 900),
            self.zone("f. 2v", 100, 100, 300, 300, folio="2v"),
        ]
        (found,) = self.proposed(zones, self.at(200, 200))[:1]
        self.assertEqual(found["component"], str(self.comp2.pk))

    def test_a_zone_of_another_page_proposes_nothing(self):
        zones = [self.zone("f. 1r", 100, 100, 400, 400, image="https://h.example/x")]
        self.assertEqual(self.proposed(zones, self.at(200, 200)), [])

    def test_the_zone_comes_before_the_name_and_is_not_listed_twice(self):
        zones = [self.zone("f. 2v", 100, 100, 400, 400, folio="2v")]
        found = self.proposed(zones, self.at(200, 200), word="f. 1r")
        self.assertEqual(
            [(p["component"], p["reason"]) for p in found],
            [(str(self.comp2.pk), "zone"), (str(self.comp1.pk), "name")],
        )

    def test_a_zone_naming_no_component_proposes_nothing(self):
        zones = [self.zone("Marginal note", 100, 100, 400, 400)]
        self.assertEqual(self.proposed(zones, self.at(200, 200)), [])


class ComponentKeyTests(TargetsCase):
    def test_the_key_folds_the_word_and_names_the_page(self):
        self.assertEqual(targets.component_key("12v", " Lettrine "), "12v|lettrine")
        self.assertEqual(targets.component_key(None, "Lettrine"), "-|lettrine")

    def test_a_list_of_words_uses_the_first(self):
        self.assertEqual(targets.component_key("1r", ["Rouge", "bleu"]), "1r|rouge")

    def test_no_word_is_no_key(self):
        for word in (None, "", "  ", []):
            self.assertIsNone(targets.component_key("12v", word))


class CandidateTests(TargetsCase):
    def test_a_family_gets_the_items_whose_preset_is_that_family(self):
        found = targets.technique_candidates("xrf")
        self.assertEqual([c["id"] for c in found], XRF_ITEMS[:2])
        self.assertEqual(
            found[0]["labels"],
            {"en": "Handheld XRF", "fr": "Fluorescence X de poche"},
        )

    def test_a_family_no_item_resolves_to_gets_every_item(self):
        found = targets.technique_candidates("libs")
        self.assertEqual({c["id"] for c in found}, set(self.technique_ids))


def first_item(preset):
    return next(i for i, p in TECHNIQUE_PRESETS.items() if p == preset)


class OrderedTechniqueTests(TargetsCase):
    def labels(self, **texts):
        return {item: {"en": en, "fr": fr} for item, (en, fr) in texts.items()}

    def test_the_main_techniques_come_first_by_family_then_by_label_then_the_rest(self):
        raman, fors, xrf = first_item("raman"), first_item("fors"), first_item("xrf")
        other_xrf = XRF_ITEMS[1]
        free_a, free_z = str(uuid.uuid4()), str(uuid.uuid4())
        items = self.labels(
            **{
                free_z: ("Zeta", "Zeta"),
                fors: ("A FORS", "A FORS"),
                xrf: ("Zed XRF", "Zed XRF"),
                other_xrf: ("Alpha XRF", "Alpha XRF"),
                free_a: ("Alpha", "Alpha"),
                raman: ("Raman", "Raman"),
            }
        )
        by_family = {"xrf": [other_xrf, xrf], "raman": [raman], "fors": [fors]}
        order = list(XY_PRESETS)
        families = sorted(by_family, key=order.index)
        expected = [i for family in families for i in by_family[family]]
        self.assertEqual(
            list(targets.ordered_techniques(items)), [*expected, free_a, free_z]
        )

    def test_the_label_language_orders_each_group(self):
        a, b = XRF_ITEMS[:2]
        items = self.labels(**{a: ("B", "Y"), b: ("A", "Z")})
        self.assertEqual(list(targets.ordered_techniques(items, "en")), [b, a])
        self.assertEqual(list(targets.ordered_techniques(items, "fr")), [a, b])

    def test_an_item_added_to_the_list_lands_in_its_place_with_no_code_change(self):
        new = ListItem.objects.create(
            list=ListItem.objects.get(pk=XRF_ITEMS[0]).list,
            uri="https://example.org/new-technique",
            sortorder=9,
        )
        ListItemValue.objects.create(
            list_item=new, valuetype_id="prefLabel", language_id="en", value="Aardvark"
        )
        order = list(targets.ordered_techniques(targets.items_of("technique")))
        self.assertEqual(order[:2], XRF_ITEMS[:2])
        self.assertLess(order.index(OTHER_ITEM), order.index(str(new.pk)))

    def test_the_candidates_of_a_family_follow_that_order(self):
        found = targets.technique_candidates("libs")
        self.assertEqual(
            [c["id"] for c in found],
            list(targets.ordered_techniques(targets.items_of("technique"))),
        )


class LabelTests(TargetsCase):
    def test_a_label_in_either_language_names_its_item(self):
        found = targets.technique_labels()
        self.assertEqual(found["handheld xrf"], XRF_ITEMS[0])
        self.assertEqual(found["fluorescence x portable"], XRF_ITEMS[1])

    def test_an_item_without_a_family_names_itself(self):
        found = targets.technique_labels()
        self.assertEqual(found["other technique"], OTHER_ITEM)
        self.assertEqual(found["autre technique"], OTHER_ITEM)

    def test_a_label_two_items_share_names_none(self):
        items = {
            XRF_ITEMS[0]: {"en": "XRF", "fr": "XRF"},
            XRF_ITEMS[1]: {"en": "xrf ", "fr": "Portable"},
        }
        with mock.patch.object(targets, "items_of", return_value=items):
            found = targets.technique_labels()
        self.assertEqual(set(found), {"portable"})

    def test_labels_are_compared_without_case_accent_or_extra_spaces(self):
        self.assertEqual(targets.label_key("  Fluorescence   Éx "), "fluorescence ex")


class ValidateTests(TargetsCase):
    def setUp(self):
        super().setUp()
        offer(self, ("analysis", "performed_by_actor"), "person", "group")
        offer(self, ("analysis", "analysis_took_place_at_place"), "place")
        offer(self, ("analysis", "instrument"), "instrument")

    def test_an_operator_of_a_model_the_node_gains_is_kept(self):
        run = self.run_with(operators=[str(self.operator.pk), str(self.comp1.pk)])
        self.assertEqual(targets.validate(run)["operators"], [str(self.operator.pk)])
        offer(self, ("analysis", "performed_by_actor"), "person", "component")
        self.assertEqual(
            targets.validate(run)["operators"],
            [str(self.operator.pk), str(self.comp1.pk)],
        )

    def test_a_place_of_a_model_the_node_no_longer_offers_is_dropped(self):
        run = self.run_with(place=str(self.places["paris"].pk))
        self.assertEqual(targets.validate(run)["place"], str(self.places["paris"].pk))
        offer(self, ("analysis", "analysis_took_place_at_place"), "component")
        self.assertIsNone(targets.validate(run)["place"])

    def test_validate_drops_a_component_of_another_document(self):
        run = self.run_with(
            components={
                "a": {"action": "existing", "component": str(self.comp1.pk)},
                "b": {
                    "action": "existing",
                    "component": str(self.components["open"].pk),
                },
                "c": {"action": "document"},
            }
        )
        self.assertEqual(sorted(targets.validate(run)["components"]), ["a", "c"])

    def test_validate_drops_an_operator_the_user_cannot_read(self):
        hidden = self.new_resource("person", "Hidden person")
        assign_perm("no_access_to_resourceinstance", self.user, hidden)
        run = self.run_with(
            operators=[str(self.operator.pk), str(self.group.pk), str(hidden.pk)]
        )
        self.assertEqual(
            targets.validate(run)["operators"],
            [str(self.operator.pk), str(self.group.pk)],
        )

    def test_an_operator_that_is_not_a_person_or_a_group_is_dropped(self):
        run = self.run_with(operators=[str(self.comp1.pk), str(uuid.uuid4())])
        self.assertEqual(targets.validate(run)["operators"], [])

    def test_a_place_must_be_a_readable_place(self):
        run = self.run_with(place=str(self.places["paris"].pk))
        self.assertEqual(targets.validate(run)["place"], str(self.places["paris"].pk))
        run = self.run_with(place=str(self.comp1.pk))
        self.assertIsNone(targets.validate(run)["place"])

    def test_an_instrument_must_be_a_readable_instrument(self):
        run = self.run_with(
            instruments={
                "xrf": str(self.instrument.pk),
                "fors": str(self.operator.pk),
            }
        )
        self.assertEqual(
            targets.validate(run)["instruments"], {"xrf": str(self.instrument.pk)}
        )

    def test_a_technique_must_be_an_item_of_the_technique_list(self):
        run = self.run_with(techniques={"xrf": XRF_ITEMS[0], "fors": str(uuid.uuid4())})
        self.assertEqual(targets.validate(run)["techniques"], {"xrf": XRF_ITEMS[0]})

    def test_a_pair_must_name_a_pending_or_past_pair(self):
        run = self.run_with(
            pairs={"now": {"action": "join"}, "before": {}, "never": {}},
            to_decide=[{"kind": "ambiguous_pair", "key": "before", "rows": []}],
        )
        self.assertEqual(
            sorted(targets.validate(run, pending_pairs=["now"])["pairs"]),
            ["before", "now"],
        )

    def test_options_without_these_keys_are_returned_as_they_are(self):
        run = self.run_with(embargo=True)
        self.assertEqual(targets.validate(run), {"embargo": True})
