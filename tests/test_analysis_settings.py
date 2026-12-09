from django.contrib.auth.models import User
from django.test import TestCase

from manuspectrum.analysis_batches import settings_store
from manuspectrum.models import AnalysisSetting


class SettingsStoreTests(TestCase):
    def setUp(self):
        self.ana = User.objects.create_user("ana", password="x")
        self.ben = User.objects.create_user("ben", password="x")

    def test_settings_are_per_person(self):
        settings_store.remember(self.ana, "column", "Opérateur", "note")
        self.assertEqual(settings_store.load(self.ana, "column"), {"operateur": "note"})
        self.assertEqual(settings_store.load(self.ben, "column"), {})

    def test_remember_upserts_on_the_folded_key_and_stamps_use(self):
        settings_store.remember(self.ana, "column", " Opérateur ", "note")
        settings_store.remember(self.ana, "column", "OPERATEUR", "instrument")
        self.assertEqual(
            settings_store.load(self.ana, "column"), {"operateur": "instrument"}
        )
        row = AnalysisSetting.objects.get(user=self.ana)
        self.assertIsNotNone(row.last_used_at)

    def test_kinds_are_separate_and_forget_removes(self):
        settings_store.remember(self.ana, "column", "a", "note")
        settings_store.remember(self.ana, "word", "a", {"x": 1})
        settings_store.forget(self.ana, "column", "A")
        self.assertEqual(settings_store.load(self.ana, "column"), {})
        self.assertEqual(settings_store.load(self.ana, "word"), {"a": {"x": 1}})

    def test_an_unknown_kind_is_refused(self):
        with self.assertRaises(ValueError):
            settings_store.load(self.ana, "nope")
