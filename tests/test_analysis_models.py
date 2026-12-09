import uuid

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import TestCase

from manuspectrum.models import (
    AnalysisRow,
    AnalysisSetting,
    MeasurementItem,
    MeasurementRun,
)


class AnalysisModelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("camp", password="x")
        self.run = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.user,
            document_id=uuid.uuid4(),
            language="en",
            kind="analyses",
        )

    def _row(self, key="r1", **kw):
        values = dict(run=self.run, position=1, key=key, kind="point", origin="typed")
        values.update(kw)
        return AnalysisRow.objects.create(**values)

    def _item(self, **kw):
        values = dict(
            run=self.run, origin="upload", source_name="a.0", sha256="a" * 64, size=3
        )
        values.update(kw)
        return MeasurementItem.objects.create(**values)

    def test_two_rows_of_a_run_cannot_share_a_key(self):
        self._row("same")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._row("same", position=2)

    def test_the_same_key_is_allowed_in_another_run(self):
        other = MeasurementRun.objects.create(
            id=uuid.uuid4(),
            user=self.user,
            document_id=uuid.uuid4(),
            language="en",
            kind="analyses",
        )
        self._row("same")
        AnalysisRow.objects.create(
            run=other, position=1, key="same", kind="point", origin="typed"
        )

    def test_a_row_has_draft_defaults(self):
        row = AnalysisRow.objects.get(pk=self._row().pk)
        self.assertEqual(row.state, "draft")
        self.assertEqual(row.cells, {})
        self.assertEqual(row.written, {})
        self.assertEqual(row.anchors, [])
        self.assertIsNone(row.analysis_id)
        self.assertEqual(row.error, "")

    def test_a_setting_is_unique_per_user_kind_and_key(self):
        AnalysisSetting.objects.create(user=self.user, kind="word", key="k", value=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            AnalysisSetting.objects.create(
                user=self.user, kind="word", key="k", value=2
            )
        AnalysisSetting.objects.create(user=self.user, kind="column", key="k", value=1)
        other = User.objects.create_user("camp2", password="x")
        AnalysisSetting.objects.create(user=other, kind="word", key="k", value=1)

    def test_an_item_defaults_to_measure_without_row(self):
        item = MeasurementItem.objects.get(pk=self._item().pk)
        self.assertEqual(item.nature, "measure")
        self.assertIsNone(item.row_id)

    def test_deleting_a_row_keeps_its_items(self):
        row = self._row()
        item = self._item(row=row)
        row.delete()
        item.refresh_from_db()
        self.assertIsNone(item.row_id)

    def test_deleting_a_run_deletes_its_rows(self):
        self._row()
        self.run.delete()
        self.assertFalse(AnalysisRow.objects.exists())

    def test_a_row_may_be_kept_and_a_setting_may_name_a_technique(self):
        row = self._row(state="kept")
        row.full_clean(exclude=["run", "origin"])
        setting = AnalysisSetting(
            user=self.user, kind="technique", key="xrf", value="id"
        )
        setting.full_clean(exclude=["user"])
