import itertools
import os
import random
from unittest import mock
from collections import Counter, defaultdict

from django.db import transaction

from arches.app.models.models import TileModel
from arches.extensions.controlled_lists.models import ListItem

from manuspectrum.measurement_files import decisions, prepare, technique
from manuspectrum.models import MeasurementItem, MeasurementNameCode
from tests import test_measurement_api_review as review
from tests import test_measurement_technique as technique_tests
from tests.measurement_fixtures import elio_mca
from tests.measurement_invariants import unasked

counts = review.counts


class RandomSequenceTests(technique_tests.TechniqueCase):
    """Seeded random sequences of actions, removals and undos over pairs, a stored file, a kept file and codes.

    ``N`` (environment) raises the number of sequences.
    """

    def setUp(self):
        super().setUp()
        self.as_reviewer()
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
        self.its.append(self.upload("IR3_f1r.0", review.base.OPUS + bytes([1])))
        self.its.append(self.upload("IR3_f1r.1", review.base.OPUS + bytes([2])))
        self.its.append(self.upload("X11_f1r.mca", elio_mca([4])))
        self.its.append(
            self.upload(
                "X11_f1r.csv", (review.base.CONTRACT / "raman.csv").read_bytes()
            )
        )
        self.its.append(self.stored("xrf11"))
        self.stored_file(self.targets["xrf9"], "old.MCA", elio_mca(counts(20)))
        every_fourth = itertools.count()
        with mock.patch.object(
            prepare, "fits_viewer", lambda data: next(every_fourth) % 4 != 1
        ):
            self.reviewed()

    TECHNIQUE_KEYS = ["xrf7", "xrf8", "xrf9", "xrf11", "ir3", "blank", "f2"]

    def techniques(self):
        return {key: str(self.held(key)) for key in self.TECHNIQUE_KEYS}

    def state(self):
        found = {
            i.source_name: {f: str(getattr(i, f)) for f in decisions.FIELDS}
            for i in MeasurementItem.objects.filter(run=self.run)
        }
        found["techniques"] = self.techniques()
        return found

    def rollback(self, savepoint):
        """Roll the database back and forget the snapshot read inside the savepoint."""
        transaction.savepoint_rollback(savepoint)
        technique.drop_snapshot(self.run)

    def diff(self, one, other):
        return {
            k: {f: (one[k][f], other[k][f]) for f in one[k] if one[k][f] != other[k][f]}
            for k in other
            if one[k] != other[k]
        }

    def operation(self, rnd):
        if self.followup and rnd.random() < 0.5:
            return self.followup.pop()
        kind = rnd.random()
        rows = list(self.run.decisions.all())
        if kind < 0.05:
            return rnd.choice(
                [
                    ("elsewhere", "set"),
                    ("elsewhere", "delete"),
                ]
            )
        if kind < 0.12:
            return self.rival_case(rnd)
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
        pool = self.its[:6] if rnd.random() < 0.6 else self.its
        ids = [str(i.pk) for i in rnd.sample(pool, rnd.choice([1, 1, 1, 2, 3]))]
        if action == "set_aside" and rnd.random() < 0.8:
            self.followup = [
                (
                    "act",
                    rnd.choice(
                        [
                            ("validate", ids, {}),
                            ("apply_display", ids, {"none": True}),
                            ("restore_proposal", ids, {}),
                        ]
                    ),
                )
            ]
        params = {}
        if action == "assign":
            key = rnd.choice(
                ["xrf7"] * 4
                + ["xrf8"] * 2
                + ["xrf9", "xrf11", "ir3", "blank", "f2", None]
            )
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

    def rival_case(self, rnd):
        """Set a file aside, give its Analysis to another one, bring the first back: the rival must be asked."""
        ready = list(
            MeasurementItem.objects.filter(
                run=self.run,
                state="prepared",
                decision="ready",
                cause="",
                origin="upload",
                paired_item_id=None,
            )
        )
        others = [i for i in self.its if i.origin == "upload" and not i.paired_item_id]
        if not ready:
            return ("act", ("set_aside", [str(rnd.choice(self.its).pk)], {}))
        first = rnd.choice(ready)
        second = rnd.choice([i for i in others if i.pk != first.pk])
        target = first.chosen_analysis_id or first.proposed_analysis_id
        self.followup = [
            (
                "act",
                rnd.choice(
                    [
                        ("validate", [str(first.pk)], {}),
                        ("apply_display", [str(first.pk)], {"none": True}),
                        ("restore_proposal", [str(first.pk)], {}),
                    ]
                ),
            ),
            ("act", ("assign", [str(second.pk)], {"analysis_id": str(target)})),
        ]
        return ("act", ("set_aside", [str(first.pk)], {}))

    def perform(self, operation):
        kind, arg = operation
        if kind == "elsewhere_technique":
            node = self.technique_node
            value = [
                ListItem.objects.get(
                    pk=technique_tests.ITEMS["raman"]
                ).build_tile_value()
            ]
            tile = TileModel.objects.filter(
                resourceinstance=self.targets[arg], nodegroup_id=node.nodegroup_id
            ).first()
            if tile is None:
                TileModel.objects.create(
                    resourceinstance=self.targets[arg],
                    nodegroup_id=node.nodegroup_id,
                    data={str(node.nodeid): value},
                )
            else:
                TileModel.objects.filter(pk=tile.pk).update(
                    data={str(node.nodeid): value}
                )
        elif kind == "elsewhere":
            rows = MeasurementNameCode.objects.filter(
                user=self.run.user, code__iexact="Xq"
            )
            if arg == "delete":
                rows.delete()
            else:
                MeasurementNameCode.objects.update_or_create(
                    user=self.run.user, code="Xq", defaults={"family": "raman"}
                )
        elif kind == "remove":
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
        """After ``remove_decision``: the state equals undoing all and applying the others afresh, answers kept to their question.

        Not used once the dictionary was changed elsewhere in the sequence: the
        oracle knows nothing of what the removal then leaves alone.
        """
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
        self.rollback(inner)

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

    SCREEN = {
        "same_target": ("keep_replicas", {}),
        "already_provided": ("add_anyway", {}),
        "content_vs_display": ("validate", {}),
        "no_display": ("apply_display", {"none": True}),
        "unreadable_raw": ("raw_only", {}),
        "too_large": ("raw_only", {}),
        "to_confirm": ("validate", {}),
    }

    def liveness(self, problems):
        """Answering each pending question the way the screen offers ends: nothing loops, nothing is refused."""
        inner = transaction.savepoint()
        bound = 3 * MeasurementItem.objects.filter(run=self.run).count()
        for _ in range(bound):
            pending = list(
                MeasurementItem.objects.filter(
                    run=self.run, state="prepared", decision="pending"
                )
            )
            if not pending:
                break
            cause = sorted({i.cause for i in pending})[0]
            ids = [str(i.pk) for i in pending if i.cause == cause]
            action, params = self.SCREEN.get(cause, ("set_aside", {}))
            try:
                with transaction.atomic():
                    decisions.apply_action(self.run.pk, action, ids, params)
            except decisions.ActionError as refused:
                problems.append(
                    ("an answer is refused", (cause, action, refused.reason))
                )
                break
        else:
            problems.append(("the questions never end", None))
        self.rollback(inner)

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
        self.followup = []
        real_gate = decisions._ask_unasked

        def counting_gate(ctx):
            before = {pk: decisions._snapshot(i) for pk, i in ctx.by_pk.items()}
            real_gate(ctx)
            if any(decisions._snapshot(i) != before[pk] for pk, i in ctx.by_pk.items()):
                self.performed["gate_hits"] += 1

        patcher = mock.patch.object(decisions, "_ask_unasked", counting_gate)
        patcher.start()
        for seed in range(first_seed, first_seed + runs):
            rnd = random.Random(seed)
            savepoint = transaction.savepoint()
            read, trail, problems = self.state(), [], []
            self.followup = []
            moved_elsewhere = False
            problems += [("unasked at the read", p) for p in unasked(self.run)]
            try:
                regular, taken = rnd.randint(2, steps), 0
                while taken < regular:
                    operation = self.operation(rnd)
                    extra = operation[0] == "act" and operation[1][0] == "technique"
                    taken += not extra
                    before = self.state()
                    rows = list(self.run.decisions.all())
                    olds = {d.pk: d.before.get("items", {}) for d in rows}
                    try:
                        self.perform(operation)
                    except decisions.ActionError:
                        continue
                    if operation[0].startswith("elsewhere"):
                        moved_elsewhere = True
                    if operation[0] == "remove":
                        self.answers_kept_to_their_question(olds, problems)
                        if not moved_elsewhere:
                            self.removal_oracle(rows, operation[1], problems)
                    trail.append(operation)
                    self.performed[operation[0]] += 1
                    if operation[0] == "act" and operation[1][0] == "technique":
                        self.performed["technique"] += 1
                    problems += self.invariants()
                    problems += [("unasked", p) for p in unasked(self.run)]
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
                        self.rollback(inner)
                self.liveness(problems)
                stamps = [(d.pk, d.created_at) for d in self.run.decisions.all()]
                if self.run.decisions.exists():
                    decisions.undo_decisions(self.run.pk, everything=True)
                problems += [("unasked after all", p) for p in unasked(self.run)]
                now = self.state()
                if moved_elsewhere:
                    now["techniques"] = read["techniques"]
                if now != read:
                    problems.append(
                        (
                            "all is not the state after the read",
                            self.diff(read, self.state()),
                        )
                    )
                if stamps != sorted(stamps, key=lambda s: (s[1], s[0]), reverse=True):
                    problems.append(("journal order", stamps))
            finally:
                self.rollback(savepoint)
                MeasurementNameCode.objects.filter(user=self.run.user).delete()
            for problem in problems:
                tally[problem[0]] += 1
                if problem[0] not in examples or len(trail) < len(
                    examples[problem[0]][1]
                ):
                    examples[problem[0]] = (problem[1], trail, seed)
        patcher.stop()
        return tally, examples

    def test_a_short_seeded_run_breaks_no_rule(self):
        tally, examples = self.fuzz(
            int(os.environ.get("N", "40")), int(os.environ.get("S", "10")), 1
        )
        self.assertEqual(dict(tally), {}, examples)
        self.assertTrue(all(self.performed[k] for k in ("act", "remove", "undo")))
        runs = int(os.environ.get("N", "40"))
        if runs >= 500:
            self.assertGreaterEqual(self.performed["gate_hits"], runs // 20)
            self.assertGreaterEqual(self.performed["asked_again"], runs // 125)
        if os.environ.get("N"):
            print("PERFORMED", dict(self.performed))
