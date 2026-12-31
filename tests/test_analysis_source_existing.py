import uuid

from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied

from arches.app.models.models import Node, NodeGroup
from arches.app.utils.permission_backend import assign_perm

from manuspectrum.analysis_batches.sources import existing
from manuspectrum.measurement_files.catalogue import AnalysisCard
from manuspectrum.models import MeasurementRun
from tests.explorer_fixtures import ExplorerCase

CODES = {"X": "xrf"}


class ExistingSourceCase(ExplorerCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.document = cls.new_resource("document", "Existing manuscript")
        cls.project_a = cls.new_resource("project", "Project A")
        cls.project_b = cls.new_resource("project", "Project B")
        cls.analyses = {}
        for key, project in (
            ("a", cls.project_a),
            ("b", cls.project_b),
            ("none", None),
        ):
            analysis = cls.new_resource("analysis", f"X3 {key}")
            cls.tile(analysis, "component_observed", cls.refs(cls.document))
            if project is not None:
                cls.tile(analysis, "analysis_by_project", cls.refs(project))
            cls.analyses[key] = analysis

    def run_of(self, project=None):
        return MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.editor,
            document_id=self.document.pk,
            project_id=project.pk if project else None,
            language="en",
            kind="analyses",
        )

    def names(self, run, user=None):
        return sorted(c.name for c in existing.candidates(run, user or self.editor))


class CandidatesTests(ExistingSourceCase):
    def test_candidates_are_the_project_s_and_the_projectless(self):
        self.assertEqual(self.names(self.run_of(self.project_a)), ["X3 a", "X3 none"])

    def test_without_a_project_only_projectless_analyses_are_candidates(self):
        self.assertEqual(self.names(self.run_of()), ["X3 none"])

    def test_an_analysis_the_user_cannot_edit_is_not_a_candidate(self):
        reader = User.objects.create_user("existing_reader", password="pw")
        reader.groups.add(Group.objects.get(name="Resource Editor"))
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", reader, self.analyses["none"])
        self.assertEqual(self.names(self.run_of(), reader), [])

    def test_an_unreadable_document_is_refused(self):
        outsider = User.objects.create_user("existing_outsider", password="pw")
        outsider.groups.add(Group.objects.get(name="Resource Editor"))
        with self.captureOnCommitCallbacks(execute=True):
            assign_perm("no_access_to_resourceinstance", outsider, self.document)
        with self.assertRaises(PermissionDenied):
            existing.candidates(self.run_of(), outsider)


def card(**kw):
    values = dict(
        id="a1",
        name="X3 f. 12v",
        technique_ids=(),
        technique_label={"fr": "Fluorescence X", "en": "X-ray fluorescence"},
        technique_preset="xrf",
        folio_sources=("X3 f. 12v",),
        files=(),
        parent_tile_id=None,
        projects=(),
        editable=True,
        identifiers=("ID-7", "ID-8"),
    )
    values.update(kw)
    return AnalysisCard(**values)


class PartialsTests(ExplorerCase):
    def test_a_card_becomes_one_partial_with_its_claims(self):
        (partial,) = existing.partials([card()], "", CODES)
        self.assertEqual(
            (partial.analysis_id, partial.family, partial.number, partial.folio),
            ("a1", "xrf", "3", "12v"),
        )
        claims = [(c.field, c.value) for c in partial.claims]
        self.assertEqual(
            claims,
            [
                ("code", "X3 f. 12v"),
                ("code", "ID-7"),
                ("code", "ID-8"),
                ("technique", "xrf"),
                ("folio", "12v"),
            ],
        )
        self.assertTrue(all(c.source == "existing" for c in partial.claims))
        self.assertTrue(all(c.locator == "analysis a1" for c in partial.claims))
        technique = next(c for c in partial.claims if c.field == "technique")
        self.assertEqual(technique.raw, "X-ray fluorescence")

    def test_a_card_is_anchored_by_its_analysis(self):
        (partial,) = existing.partials([card()], "", CODES)
        self.assertEqual(partial.anchors, ("analysis:a1",))

    def test_several_numbers_leave_the_number_empty(self):
        (partial,) = existing.partials(
            [card(folio_sources=("X3 f. 12v", "X4"))], "", CODES
        )
        self.assertIsNone(partial.number)


class SpotIdentifierTests(ExplorerCase):
    def test_a_stored_spot_identifier_is_not_read_as_a_lab_code(self):
        (partial,) = existing.partials(
            [card(identifiers=("X03", "f31v-P03"), name="X03 - f31v")], "", CODES
        )
        codes = [c.value for c in partial.claims if c.field == "code"]
        self.assertEqual(codes, ["X03 - f31v", "X03"])

    def test_a_lab_code_with_a_hyphen_and_a_number_stays_a_code(self):
        (partial,) = existing.partials([card(identifiers=("S1-P03",))], "", CODES)
        self.assertIn("S1-P03", [c.value for c in partial.claims if c.field == "code"])
