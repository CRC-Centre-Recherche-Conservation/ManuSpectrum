import uuid
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from manuspectrum.constants.licenses import default_license
from manuspectrum.utils.file_entries import (
    METADATA_FIELDS,
    build_file_entry,
    normalize_metadata,
)
from manuspectrum.constants.xy_presets import (
    ALREADY_COMPUTED_TWIN,
    ANALYST_ONLY_TRANSFORMS,
    CORRECTIVE_TRANSFORMS,
    DATA_FILE_NODE_ID,
    DATA_FILE_NODEGROUP_ID,
    ROLE_DARK,
    ROLE_REFERENCE,
    ROLE_X,
    ROLE_Y_LEFT,
    MULTI_Y_CHOICES,
    MULTI_Y_MEAN,
    MULTI_Y_REFERENCE,
    MULTI_Y_SEPARATE,
    TRANSFORM_REFERENCE_NORMALIZE,
    AUTO_SAFE_TRANSFORMS,
    SEED_OWNED_CONFIG_KEYS,
    TECHNIQUE_CONFIG_IDS,
    TECHNIQUE_PRESETS,
    XY_PRESETS,
    XY_RENDERER_ID,
    merge_seed_owned_keys,
)
from manuspectrum.functions.xy_technique_config import XYTechniqueConfig

# Real controlled-list item ids, from the TAPAC thesaurus.
PXRF = "a2e4b31a-53fa-3d8c-8aa6-f5b8b2564629"  # 61216 Fluorescence X portable
MICRO_XRF = "9b85c40c-132d-3664-a869-e62fae06aa10"  # 61217 Microfluorescence x
FTIR = "3e8fbf96-68f4-3dc5-9e41-5d270940cddf"  # 61308 IRTF
FORS = "65ea330e-e7ef-3cee-8266-35dc71321421"  # 61296 FORS
MALDI = "5f9bfd47-9b4c-3b0c-a59c-7012504a06ed"  # 61292 désorption laser
UNMAPPED = "716618c3-fdff-36b2-bbc5-663dc3c2d439"  # 61020 Chromatographie


def reference_columns(config):
    """Column indices a preset tags as the white reference."""
    return [
        assignment["columnIndex"]
        for assignment in config["display"].get("columnAssignments", [])
        if assignment["role"] == ROLE_REFERENCE
    ]


class PresetTableTests(SimpleTestCase):
    def test_every_mapped_preset_key_exists(self):
        for item_id, key in TECHNIQUE_PRESETS.items():
            self.assertIn(
                key,
                XY_PRESETS,
                msg=f"{item_id} maps to unknown preset {key!r}",
            )

    def test_config_ids_are_unique_uuids(self):
        seen = set()
        for key, preset in XY_PRESETS.items():
            config_id = preset["config_id"]
            uuid.UUID(config_id)  # raises if malformed
            self.assertNotIn(config_id, seen, msg=f"{key} reuses a config id")
            seen.add(config_id)

    def test_technique_ids_are_wellformed_and_unique(self):
        for item_id in TECHNIQUE_PRESETS:
            uuid.UUID(item_id)
        self.assertEqual(len(TECHNIQUE_PRESETS), len(set(TECHNIQUE_PRESETS)))

    def test_presets_carry_a_name_a_description_and_axis_labels(self):
        for key, preset in XY_PRESETS.items():
            self.assertTrue(preset["name"], msg=f"{key} has no name")
            self.assertTrue(preset["description"], msg=f"{key} has no description")
            display = preset["config"]["display"]
            self.assertTrue(display["xAxisLabel"], msg=f"{key} has no X label")
            self.assertTrue(display["yAxisLabel"], msg=f"{key} has no Y label")

    def test_every_description_states_the_column_layout(self):
        # The description is what a curator reads in the list before picking a
        # configuration. Saying which column holds what is the fastest way to
        # tell whether a file matches — faster than opening the file.
        for key, preset in XY_PRESETS.items():
            self.assertIn(
                "Columns:",
                preset["description"],
                msg=f"{key} does not say what its columns are",
            )
            self.assertIn(
                "1 =",
                preset["description"],
                msg=f"{key} does not name its first column",
            )

    def test_the_description_describes_rather_than_translating(self):
        # RendererConfig has no i18n, and the list renders the description as a
        # tooltip beside the name — a translated name there reads as the same
        # label twice, which is what the seeded presets used to do.
        for key, preset in XY_PRESETS.items():
            self.assertNotEqual(
                preset["description"],
                preset["name"],
                msg=f"{key} describes itself with its own name",
            )

    def test_only_infrared_reverses_its_axis(self):
        # The descending wavenumber axis is an infrared convention, and the
        # only one among the mapped families. Raman is also in cm-1 and is
        # plotted ascending; NMR and XPS are reversed too but are deliberately
        # absent from the map. Both infrared presets share the convention —
        # they split on the quantity plotted, not on the abscissa.
        reversed_keys = {
            key
            for key, preset in XY_PRESETS.items()
            if preset["config"]["display"]["xReversed"]
        }
        self.assertEqual(reversed_keys, {"ftir", "ftir_reflection"})

    def test_every_preset_declares_a_valid_multi_y_choice(self):
        for key, preset in XY_PRESETS.items():
            self.assertIn(
                preset["config"]["multiYHandling"],
                MULTI_Y_CHOICES,
                msg=f"{key} declares a choice the engine cannot honour",
            )

    def test_a_preset_can_only_ever_apply_a_corrective_transform(self):
        # The three answers are the whole vocabulary: two apply nothing, and the
        # third applies reference normalisation, which is corrective. So a
        # preset *cannot* freeze a way of looking at the data into a shared
        # configuration — not by policy, but because there is no way to say it.
        applied = {
            MULTI_Y_SEPARATE: None,
            MULTI_Y_MEAN: None,
            MULTI_Y_REFERENCE: TRANSFORM_REFERENCE_NORMALIZE,
        }
        self.assertEqual(set(applied), MULTI_Y_CHOICES)
        for transform in applied.values():
            if transform is not None:
                self.assertIn(transform, CORRECTIVE_TRANSFORMS)

    def test_a_preset_that_normalises_ships_the_column_it_divides_by(self):
        # referenceNormalize looks the reference column up by role and returns
        # the data untouched when it finds none. So the setting alone reaches
        # nothing: declaring the correction and declaring the column are one
        # claim, and a preset that makes half of it is a no-op wearing the
        # label of a computed quantity.
        for key, preset in XY_PRESETS.items():
            config = preset["config"]
            if config["multiYHandling"] != MULTI_Y_REFERENCE:
                continue
            self.assertTrue(
                reference_columns(config),
                msg=(
                    f"{key} declares {MULTI_Y_REFERENCE} but tags no column "
                    f"{ROLE_REFERENCE!r} — the normalisation cannot run"
                ),
            )

    def test_a_presets_axis_label_cannot_lie(self):
        # Reflectance IS the ratio of measurement to white reference, so a
        # preset naming it must either compute the ratio — which takes the
        # column, not just the setting — or receive a file where the instrument
        # already did.
        for key, preset in XY_PRESETS.items():
            config = preset["config"]
            label = config["display"]["yAxisLabel"]
            if "reflectance" not in label.lower():
                continue
            computes = config["multiYHandling"] == MULTI_Y_REFERENCE and bool(
                reference_columns(config)
            )
            precorrected = config.get("yPrecorrected", False)
            self.assertTrue(
                computes or precorrected,
                msg=(
                    f"{key} labels its Y axis {label!r} but neither computes "
                    f"{MULTI_Y_REFERENCE} nor declares y_precorrected — so the "
                    f"label claims a quantity nothing reaches"
                ),
            )

    def test_reflectance_is_a_fraction_everywhere_it_is_named(self):
        # referenceNormalize returns (S-D)/(W-D) — a fraction in [0, 1]. Both
        # reader-side lenses that consume R assume the same: at R = 50 %,
        # log10(1/R) yields -1.70 instead of +0.30 (sign-flipped) and
        # Kubelka-Munk yields 24.0 instead of 0.25. A label reading "(%)"
        # invites exactly the export that breaks them, so no preset may say it.
        for key, preset in XY_PRESETS.items():
            label = preset["config"]["display"]["yAxisLabel"]
            if "reflectance" not in label.lower():
                continue
            self.assertNotIn(
                "%",
                label,
                msg=f"{key} names reflectance as a percentage; the engine produces a fraction",
            )

    def test_saving_keeps_the_keys_the_panel_cannot_send(self):
        # The editing panel builds its payload from its own form fields, so a
        # seeded key it has never heard of is absent from every request. A
        # wholesale replace dropped presetKey on the first superuser save and
        # silently emptied that technique's reader-side view palette.
        stored = {"presetKey": "ftir", "delimiterCharacter": ",", "display": {}}
        incoming = {"delimiterCharacter": ";", "display": {"xReversed": True}}

        merged = merge_seed_owned_keys(stored, incoming)

        self.assertEqual(merged["presetKey"], "ftir")
        self.assertEqual(merged["delimiterCharacter"], ";")
        self.assertEqual(merged["display"], {"xReversed": True})

    def test_saving_can_still_clear_a_field_the_panel_owns(self):
        # The panel serialises a cleared field as `undefined` and JSON omits
        # it. A blanket merge would resurrect the old value, so an axis could
        # never be un-reversed — worse than the bug being fixed.
        stored = {"presetKey": "ftir", "display": {"xReversed": True}}
        incoming = {"display": {}}

        merged = merge_seed_owned_keys(stored, incoming)

        self.assertEqual(merged["display"], {})
        self.assertEqual(merged["presetKey"], "ftir")

    def test_saving_invents_no_key_a_configuration_never_had(self):
        # A curator's own configuration carries none of the seeded keys, and
        # saving one must not grow them.
        merged = merge_seed_owned_keys({}, {"delimiterCharacter": ","})

        self.assertEqual(merged, {"delimiterCharacter": ","})
        self.assertEqual(merge_seed_owned_keys(None, {}), {})

    def test_every_seed_owned_key_is_actually_written_by_a_preset(self):
        # The list is the contract between _preset() and the save path. An
        # entry nothing writes is dead weight that reads like a guarantee.
        written = {key for p in XY_PRESETS.values() for key in p["config"]}
        for key in SEED_OWNED_CONFIG_KEYS:
            self.assertIn(
                key,
                written,
                msg=f"{key} is preserved on save but no preset ever writes it",
            )

    def test_fors_normalises_against_its_reference_channel(self):
        config = XY_PRESETS["fors"]["config"]

        self.assertEqual(config["multiYHandling"], MULTI_Y_REFERENCE)
        # wavelength / tgt_count / ref_count — the ASD text export's own layout,
        # and the shape utils/xy-transforms.spec.js resolves roles against.
        self.assertEqual(
            config["display"]["columnAssignments"],
            [
                {"columnIndex": 0, "role": ROLE_X},
                {"columnIndex": 1, "role": ROLE_Y_LEFT},
                {"columnIndex": 2, "role": ROLE_REFERENCE},
            ],
        )

    def test_the_already_computed_twin_names_the_same_axes_and_divides_nothing(self):
        twin = XY_PRESETS["fors_reflectance"]
        config = twin["config"]

        self.assertEqual(twin["config_id"], "8e309ea0-605c-4425-97db-2f85bb825b40")
        self.assertEqual(config["display"]["xAxisLabel"], "Wavelength (nm)")
        self.assertEqual(
            config["display"]["yAxisLabel"],
            XY_PRESETS["fors"]["config"]["display"]["yAxisLabel"],
        )
        self.assertTrue(config["yPrecorrected"])
        self.assertEqual(config["multiYHandling"], MULTI_Y_SEPARATE)
        self.assertNotIn("columnAssignments", config["display"])
        self.assertEqual(config["presetKey"], "fors_reflectance")

    def test_a_twin_is_never_a_technique_default(self):
        # The trigger resolves one configuration per technique; the twin is
        # reached only by the refinement after the file is read.
        self.assertNotIn("fors_reflectance", set(TECHNIQUE_PRESETS.values()))
        for key, twin_key in ALREADY_COMPUTED_TWIN.items():
            self.assertIn(key, set(TECHNIQUE_PRESETS.values()))
            self.assertIn(twin_key, XY_PRESETS)
            self.assertNotEqual(
                XY_PRESETS[key]["config_id"], XY_PRESETS[twin_key]["config_id"]
            )

    def test_the_dark_column_is_left_for_the_curator_to_tag(self):
        # The export carries it only sometimes. Tagging it here would subtract
        # whatever column 4 happens to be on a file that has no dark current.
        roles = [
            assignment["role"]
            for assignment in XY_PRESETS["fors"]["config"]["display"][
                "columnAssignments"
            ]
        ]
        self.assertNotIn(ROLE_DARK, roles)

    def test_the_two_classifications_answer_different_questions(self):
        # log10(1/R) is parameter-free, so a preset *could* apply it by itself —
        # and still must not be frozen into a shared configuration. If these
        # ever coincide, one of them has lost its meaning.
        self.assertTrue(CORRECTIVE_TRANSFORMS < AUTO_SAFE_TRANSFORMS)
        self.assertFalse(CORRECTIVE_TRANSFORMS & ANALYST_ONLY_TRANSFORMS)

    def test_the_four_techniques_in_use_all_resolve(self):
        for item_id in (PXRF, MICRO_XRF, FTIR, FORS, MALDI):
            self.assertIn(TECHNIQUE_PRESETS[item_id], XY_PRESETS)


class ChannelPresetTests(TestCase):
    def test_the_channel_preset_is_seeded(self):
        from manuspectrum.models import RendererConfig

        row = RendererConfig.objects.get(
            configid=XY_PRESETS["xrf_channel"]["config_id"]
        )
        self.assertEqual(row.config["presetKey"], "xrf_channel")
        self.assertEqual(row.config["display"]["xAxisLabel"], "Channel")

    def test_the_migration_restores_a_missing_channel_row(self):
        from importlib import import_module

        from django.apps import apps
        from manuspectrum.models import RendererConfig

        config_id = XY_PRESETS["xrf_channel"]["config_id"]
        RendererConfig.objects.filter(configid=config_id).delete()
        import_module(
            "manuspectrum.migrations.0019_xrf_channel_preset"
        ).seed_channel_preset(apps, None)
        self.assertTrue(RendererConfig.objects.filter(configid=config_id).exists())

    def test_no_technique_resolves_to_the_channel_preset(self):
        self.assertNotIn("xrf_channel", TECHNIQUE_PRESETS.values())
        self.assertNotIn(
            XY_PRESETS["xrf_channel"]["config_id"], TECHNIQUE_CONFIG_IDS.values()
        )


class RendererRegistrationTests(SimpleTestCase):
    """The renderer is declared in settings but consumed from the constants.

    Keeping the settings entry a plain literal is what Arches expects, so the
    two hold the same values in two places. These tests are the seam that stops
    them drifting.
    """

    def xy_renderers(self):
        return [r for r in settings.RENDERERS if r["id"] == XY_RENDERER_ID]

    def test_the_renderer_is_registered(self):
        self.assertEqual(len(self.xy_renderers()), 1)

    def test_registered_extension_matches_the_constants(self):
        registered = {r["ext"].lower() for r in self.xy_renderers()}
        self.assertEqual(registered, set(settings.XY_TEXT_FILE_FORMATS))

    def test_registered_extensions_are_uploadable(self):
        for extension in settings.XY_TEXT_FILE_FORMATS:
            self.assertIn(extension, settings.FILE_TYPES)

    def test_no_wildcard_mime_type(self):
        # A "text/*" wildcard would claim .asd files, which browsers mis-sniff
        # as text/x-common-lisp but which the parser cannot read.
        for renderer in self.xy_renderers():
            self.assertFalse(renderer["type"].endswith("/*"))


class FileEntryBuilderTests(SimpleTestCase):
    """A file entry written outside the upload widget must still be indexable.

    ``FileListDataType.append_to_document`` walks ``f[field].keys()`` with no
    guard, so one entry whose localised metadata is ``None`` aborts the whole
    search reindex. The widget fills those fields on upload; server-side writers
    — importers, the conversion workflow, repair scripts — have to do it too.
    """

    def test_builds_an_entry_the_indexer_can_walk(self):
        entry = build_file_entry(
            file_id="8f14e45f-ceea-467a-9e4a-1b0c8e1a0001",
            name="XY12_g3_A04.csv",
            path="uploadedfiles/XY12_g3_A04.csv",
            size=93649,
            content_type="text/csv",
        )

        for field in METADATA_FIELDS:
            # The exact shape the indexer expects: {lang: {value, direction}}.
            self.assertIsInstance(entry[field], dict)
            self.assertTrue(entry[field])
            for localized in entry[field].values():
                self.assertIn("value", localized)
                self.assertIn("direction", localized)

        self.assertEqual(entry["url"], "/files/8f14e45f-ceea-467a-9e4a-1b0c8e1a0001")
        self.assertTrue(entry["accepted"])

    def test_carries_renderer_keys_when_the_caller_knows_them(self):
        entry = build_file_entry(
            file_id="8f14e45f-ceea-467a-9e4a-1b0c8e1a0002",
            name="spectrum.csv",
            path="uploadedfiles/spectrum.csv",
            size=10,
            content_type="text/csv",
            renderer=XY_RENDERER_ID,
        )
        self.assertEqual(entry["renderer"], XY_RENDERER_ID)

    def test_repairs_missing_metadata_without_touching_what_is_there(self):
        entry = {
            "name": "scan.asd",
            "altText": None,
            "title": {"en": {"value": "Recto", "direction": "ltr"}},
            # attribution and description absent entirely
        }
        filled = normalize_metadata(entry, "en")

        self.assertEqual(filled, (3, True))
        self.assertEqual(entry["title"]["en"]["value"], "Recto")
        self.assertEqual(entry["altText"]["en"]["value"], "")
        self.assertIn("attribution", entry)
        self.assertIn("description", entry)

    def test_repairing_twice_changes_nothing_the_second_time(self):
        entry = {"name": "scan.asd"}
        self.assertEqual(normalize_metadata(entry, "en"), (4, True))
        self.assertEqual(normalize_metadata(entry, "en"), (0, False))

    def test_adds_a_missing_language_beside_an_existing_one(self):
        entry = {"title": {"fr": {"value": "Verso", "direction": "ltr"}}}
        self.assertEqual(normalize_metadata(entry, "en"), (4, True))
        self.assertEqual(entry["title"]["fr"]["value"], "Verso")
        self.assertEqual(entry["title"]["en"]["value"], "")

    def test_tolerates_junk(self):
        self.assertEqual(normalize_metadata(None), (0, False))
        self.assertEqual(normalize_metadata("not-a-dict"), (0, False))

    def test_gives_a_bare_entry_the_default_licence(self):
        entry = {"name": "scan.asd"}
        normalize_metadata(entry, "en")
        self.assertEqual(entry["license"], default_license())

    def test_gives_a_bare_entry_the_licence_asked_for(self):
        entry = {"name": "scan.asd"}
        normalize_metadata(entry, "en", {"id": "CC0-1.0", "url": "https://x.org/"})
        self.assertEqual(entry["license"], {"id": "CC0-1.0", "url": "https://x.org/"})

    def test_never_replaces_a_stored_licence(self):
        entry = {"name": "scan.asd", "license": {"id": "GPL-3.0"}}
        self.assertEqual(normalize_metadata(entry, "en"), (4, False))
        self.assertEqual(entry["license"], {"id": "GPL-3.0"})

    def test_an_empty_or_malformed_licence_counts_as_missing(self):
        for value in (None, {}, "CC0-1.0", []):
            with self.subTest(value=value):
                entry = {"name": "scan.asd", "license": value}
                self.assertEqual(normalize_metadata(entry, "en"), (4, True))
                self.assertEqual(entry["license"], default_license())

    def test_a_built_entry_carries_the_default_licence(self):
        entry = build_file_entry(
            file_id="8f14e45f-ceea-467a-9e4a-1b0c8e1a0003",
            name="spectrum.csv",
            path="uploadedfiles/spectrum.csv",
            size=10,
            content_type="text/csv",
        )
        self.assertEqual(entry["license"], default_license())


class FileMetadataCompletenessTests(SimpleTestCase):
    """Every file entry must carry every language a reader can activate.

    The upload widget writes only the active language but hydrates the missing
    ones when it renders, mutating tile.data. `tile.dirty` compares that against
    a snapshot taken before the widgets mount, so an entry short of a language
    is dirty the moment the page loads: the card shows unsaved edits and the
    resource lifecycle button is disabled with nobody having touched anything.
    """

    def test_every_configured_language_is_filled_by_default(self):
        # A set, never a key order: tiledata is jsonb and Postgres normalises
        # object keys, so only which languages exist is ours to control.
        entry = {"name": "spectrum.csv"}
        normalize_metadata(entry)

        for field in METADATA_FIELDS:
            self.assertEqual(set(entry[field]), {"en", "fr"})

    def test_a_single_language_can_still_be_asked_for(self):
        entry = {"name": "spectrum.csv"}
        normalize_metadata(entry, "en")

        self.assertEqual(set(entry["title"]), {"en"})

    def test_the_language_a_curator_filled_is_never_replaced(self):
        entry = {"title": {"fr": {"value": "Verso", "direction": "ltr"}}}
        normalize_metadata(entry)

        self.assertEqual(entry["title"]["fr"]["value"], "Verso")
        self.assertEqual(entry["title"]["en"]["value"], "")

    def test_the_function_completes_every_entry_of_a_file_tile(self):
        tile = mock.Mock()
        tile.nodegroup_id = DATA_FILE_NODEGROUP_ID
        tile.data = {DATA_FILE_NODE_ID: [{"name": "spectrum.csv"}]}

        XYTechniqueConfig().save(tile, request=mock.Mock())

        self.assertEqual(set(tile.data[DATA_FILE_NODE_ID][0]["title"]), {"en", "fr"})
