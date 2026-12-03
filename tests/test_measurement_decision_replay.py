import os
import random
from collections import Counter, defaultdict

from django.db import transaction

from manuspectrum.measurement_files import decisions, prepare
from manuspectrum.models import MeasurementItem, MeasurementNameCode
from tests import test_measurement_api_review as review
from tests.measurement_fixtures import elio_mca

counts = review.counts


class RandomSequenceTests(review.FileMakers, review.ChoicesCase):
    """Seeded random sequences of actions, removals and undos over pairs, a stored file, a kept file and codes.

    ``N`` (environment) raises the number of sequences.
    """

    def setUp(self):
        super().setUp()
        self.its = [
            self.upload("X7_f1r.mca", elio_mca(counts(1))),
            self.upload("X7_f1r_bis.mca", elio_mca(counts(2))),
            self.upload("X8_f1r.mca", elio_mca(counts(3))),
            self.upload("Zz_f1r.mca", elio_mca(counts(4))),
            self.upload("Zz2_f1r.mca", elio_mca(counts(5))),
            self.upload("f1r_Xq8.mca", elio_mca(counts(6))),
            self.upload("notes.spa", review.UNREAD),
            self.upload("f1r_XRF_07_000x.mca", elio_mca(counts(7))),
            self.upload("f1r_XRF_07_000y.mca", elio_mca(counts(8))),
            self.upload("X9_f1r.mca", elio_mca([1])),
            self.upload("X9_f1r_bis.mca", elio_mca([2])),
            self.upload("X10_f1r.mca", elio_mca([3])),
            self.upload("X10_f1r.csv", (review.base.CONTRACT / "xrf.csv").read_bytes()),
        ]
        self.its.append(self.stored("xrf11"))
        self.reviewed()

    def state(self):
        return {
            i.source_name: {f: str(getattr(i, f)) for f in decisions.FIELDS}
            for i in MeasurementItem.objects.filter(run=self.run)
        }

    def diff(self, one, other):
        return {
            k: {f: (one[k][f], other[k][f]) for f in one[k] if one[k][f] != other[k][f]}
            for k in other
            if one[k] != other[k]
        }

    def operation(self, rnd):
        kind = rnd.random()
        rows = list(self.run.decisions.all())
        if kind < 0.25 and rows:
            return ("remove", rnd.choice(rows).pk)
        if kind < 0.38 and rows:
            return ("undo", None)
        action = rnd.choice(
            ["assign"] * 4
            + ["set_aside"] * 3
            + ["validate", "restore_proposal", "apply_display", "add_anyway"]
            + ["keep_replicas"] * 2
            + ["raw_only", "validate_codes"]
        )
        if action == "validate_codes":
            return (
                "act",
                (action, None, {"Xq": rnd.choice(["xrf", "fors", "ignore"])}),
            )
        ids = [str(i.pk) for i in rnd.sample(self.its, rnd.choice([1, 1, 1, 2, 3]))]
        params = {}
        if action == "assign":
            key = rnd.choice(["xrf7", "xrf8", "xrf9", "blank", "f2", None])
            params = {"analysis_id": self.target(key) if key else None}
        if action == "apply_display":
            params = rnd.choice(
                [
                    {"none": True},
                    {"technique": True},
                    {"config_id": str(self.config("xrf"))},
                ]
            )
        return ("act", (action, ids, params))

    def perform(self, operation):
        kind, arg = operation
        if kind == "remove":
            _, _, dropped, asked = decisions.remove_decision(self.run.pk, arg)
            self.performed["dropped"] += dropped
            self.performed["asked_again"] += asked
        elif kind == "undo":
            decisions.undo_decisions(self.run.pk)
        else:
            decisions.apply_action(self.run.pk, *arg)

    def asked_the_same(self, action, current, held):
        """Independent form of the replay rule: *current* (a dict of fields) is still the question *held* answered."""
        target = (
            current["chosen_analysis_id"] not in ("None", "")
            and current["chosen_analysis_id"]
            or current["proposed_analysis_id"]
        )
        answered = held["chosen_analysis_id"] or held["proposed_analysis_id"]
        same = current["cause"] == held["cause"] and str(target or "None") == str(
            answered or "None"
        )
        return same and (action != "raw_only" or current["outcome"] == held["outcome"])

    def removal_oracle(self, rows, removed, problems):
        """After ``remove_decision``: the state equals undoing all and applying the others afresh, answers kept to their question."""
        log = [
            (d.action, d.before.get("selected"), d.before["params"], d.before["items"])
            for d in reversed(rows)
            if d.pk != removed
        ]
        state = self.state()
        codes = dict(MeasurementNameCode.objects.values_list("code", "family"))
        left = [d.action for d in reversed(list(self.run.decisions.all()))]
        inner = transaction.savepoint()
        if self.run.decisions.exists():
            decisions.undo_decisions(self.run.pk, everything=True)
        kept = []
        for action, selected, params, held in log:
            ids = selected
            if action in decisions.ANSWERS:
                ids = []
                for item in MeasurementItem.objects.filter(
                    run=self.run, pk__in=selected
                ):
                    old = held.get(str(item.pk))
                    now = {f: str(getattr(item, f)) for f in decisions.FIELDS}
                    if old is not None and self.asked_the_same(action, now, old):
                        ids.append(str(item.pk))
            try:
                with transaction.atomic():
                    decisions.apply_action(
                        self.run.pk,
                        action,
                        ids or selected if action not in decisions.ANSWERS else ids,
                        params,
                    )
                kept.append(action)
            except decisions.ActionError:
                pass
        if (
            self.state() != state
            or kept != left
            or dict(MeasurementNameCode.objects.values_list("code", "family")) != codes
        ):
            problems.append(
                (
                    "remove is not undo all then the others afresh",
                    self.diff(state, self.state()),
                )
            )
        transaction.savepoint_rollback(inner)

    def answers_kept_to_their_question(self, olds, problems):
        for decision in self.run.decisions.all():
            if decision.action not in decisions.ANSWERS or decision.pk not in olds:
                continue
            for item_id, now in decision.before["items"].items():
                held = olds[decision.pk].get(item_id)
                if held is None or not self.asked_the_same(decision.action, now, held):
                    problems.append(
                        ("a replayed answer went to another question", decision.action)
                    )

    def invariants(self):
        problems = []
        items = list(MeasurementItem.objects.filter(run=self.run, state="prepared"))
        groups = defaultdict(list)
        for item in items:
            target = decisions.effective_analysis(item)
            if (
                target
                and item.decision != "aside"
                and item.origin == "upload"
                and not item.paired_item_id
            ):
                groups[str(target)].append(item)
        for members in groups.values():
            quiet = [m for m in members if m.decision == "ready" and m.cause == ""]
            if len(quiet) > 1:
                problems.append(
                    ("two ready files on one analysis", [m.source_name for m in quiet])
                )
        for item in items:
            if item.decision == "pending" and item.cause == "":
                problems.append(("pending without a cause", item.source_name))
        return problems

    def fuzz(self, runs, steps, first_seed):
        tally, examples = Counter(), {}
        self.performed = Counter()
        for seed in range(first_seed, first_seed + runs):
            rnd = random.Random(seed)
            savepoint = transaction.savepoint()
            read, trail, problems = self.state(), [], []
            try:
                for _ in range(rnd.randint(2, steps)):
                    operation = self.operation(rnd)
                    before = self.state()
                    rows = list(self.run.decisions.all())
                    olds = {d.pk: d.before.get("items", {}) for d in rows}
                    try:
                        self.perform(operation)
                    except decisions.ActionError:
                        continue
                    if operation[0] == "remove":
                        self.answers_kept_to_their_question(olds, problems)
                        self.removal_oracle(rows, operation[1], problems)
                    trail.append(operation)
                    self.performed[operation[0]] += 1
                    problems += self.invariants()
                    if (
                        operation[0] == "act"
                        and operation[1][0] != "validate_codes"
                        and rnd.random() < 0.5
                    ):
                        inner = transaction.savepoint()
                        decisions.remove_decision(
                            self.run.pk, self.run.decisions.first().pk
                        )
                        if self.state() != before:
                            problems.append(
                                (
                                    "do then remove is not the identity",
                                    self.diff(before, self.state()),
                                )
                            )
                        transaction.savepoint_rollback(inner)
                stamps = [(d.pk, d.created_at) for d in self.run.decisions.all()]
                if self.run.decisions.exists():
                    decisions.undo_decisions(self.run.pk, everything=True)
                if self.state() != read:
                    problems.append(
                        (
                            "all is not the state after the read",
                            self.diff(read, self.state()),
                        )
                    )
                if stamps != sorted(stamps, key=lambda s: (s[1], s[0]), reverse=True):
                    problems.append(("journal order", stamps))
            finally:
                transaction.savepoint_rollback(savepoint)
                MeasurementNameCode.objects.filter(user=self.run.user).delete()
            for problem in problems:
                tally[problem[0]] += 1
                if problem[0] not in examples or len(trail) < len(
                    examples[problem[0]][1]
                ):
                    examples[problem[0]] = (problem[1], trail, seed)
        return tally, examples

    def test_a_short_seeded_run_breaks_no_rule(self):
        tally, examples = self.fuzz(int(os.environ.get("N", "12")), 7, 1)
        self.assertEqual(dict(tally), {}, examples)
        self.assertTrue(all(self.performed[k] for k in ("act", "remove", "undo")))
        if os.environ.get("N"):
            print("PERFORMED", dict(self.performed))
