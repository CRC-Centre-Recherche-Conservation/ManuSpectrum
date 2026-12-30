from unittest import mock

from django.test import SimpleTestCase

from manuspectrum.analysis_batches import merge
from manuspectrum.analysis_batches.sources.base import Claim, Partial


def claim(field, value, source, rule="", raw=None):
    return Claim(field, value, str(value) if raw is None else raw, source, "loc", rule)


def partial(family="xrf", number="3", folio="12v", claims=(), **kw):
    return Partial(
        code=kw.pop("code", None),
        family=family,
        number=number,
        folio=folio,
        claims=tuple(claims),
        **kw,
    )


def full(**kw):
    return [
        claim("code", "X3", "name"),
        claim("technique", "xrf", "name"),
        claim("date", "2026-02-12", "header"),
    ]


class MergeTests(SimpleTestCase):
    def merged(self, partials, campaign=None, **kw):
        return merge.merge(partials, campaign or {}, **kw)

    def test_a_file_a_table_line_and_an_export_line_make_one_row(self):
        rows, decide = self.merged(
            [
                partial(claims=full(), item_ids=("i1",), stem="x3_f12v"),
                partial(claims=[claim("note", "n", "table")]),
                partial(claims=[claim("position", {"x": 1}, "annotations")]),
            ]
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].key, "file:x3_f12v")
        self.assertEqual(rows[0].item_ids, ("i1",))
        self.assertEqual(rows[0].cells["position"]["source"], "annotations")
        self.assertEqual(decide, [])

    def test_the_same_code_on_two_pages_stays_two_rows(self):
        rows, _ = self.merged([partial(folio="1v"), partial(folio="2r")])
        self.assertEqual([r.key for r in rows], ["xrf:3@1v", "xrf:3@2r"])

    def test_a_claim_without_page_joins_the_only_row_with_its_code(self):
        rows, decide = self.merged(
            [
                partial(claims=full()),
                partial(folio=None, claims=[claim("note", "n", "table")]),
            ]
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].cells["note"]["value"], "n")
        self.assertEqual(decide, [])

    def test_a_claim_without_page_and_two_candidate_rows_is_to_decide(self):
        rows, decide = self.merged(
            [partial(folio="1v"), partial(folio="2r"), partial(folio=None)]
        )
        self.assertEqual(len(rows), 3)
        pairs = [d for d in decide if d.kind == "ambiguous_pair"]
        self.assertEqual(len(pairs), 1)
        self.assertEqual(set(pairs[0].rows), {"xrf:3@1v", "xrf:3@2r", "xrf:3@?"})

    def test_the_header_date_wins_over_the_table_month_without_conflict(self):
        rows, decide = self.merged(
            [
                partial(
                    claims=[
                        claim(
                            "date",
                            {"start": "2026-02-01", "end": "2026-02-28"},
                            "table",
                        ),
                        claim("date", "2026-02-12", "header"),
                    ]
                )
            ]
        )
        cell = rows[0].cells["date"]
        self.assertEqual(cell["value"], "2026-02-12")
        self.assertIs(cell["conflict"], False)
        self.assertEqual(len(cell["claims"]), 2)
        self.assertEqual(decide, [])

    def test_a_file_dated_in_march_against_a_february_table_is_a_conflict(self):
        month = {"start": "2026-02-01", "end": "2026-02-28"}
        rows, decide = self.merged(
            [
                partial(
                    number=n,
                    claims=[
                        claim("date", "2026-03-05", "header"),
                        claim("date", month, "table"),
                    ],
                )
                for n in ("1", "2")
            ]
        )
        for row in rows:
            self.assertEqual(row.cells["date"]["value"], "2026-03-05")
            self.assertIs(row.cells["date"]["conflict"], True)
        conflicts = [d for d in decide if d.kind == "conflict"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0].key, "date")
        self.assertEqual(conflicts[0].rows, ("xrf:1@12v", "xrf:2@12v"))

    def test_a_decided_source_order_settles_a_conflict_between_sources(self):
        month = {"start": "2026-02-01", "end": "2026-02-28"}
        partials = [
            partial(
                claims=[
                    claim("date", "2026-03-05", "header"),
                    claim("date", month, "table"),
                    claim("note", "a", "table"),
                    claim("note", "b", "name"),
                ]
            )
        ]
        order = ["existing", "typed", "table", "header", "name", "campaign"]
        rows, decide = self.merged(partials, priority={"date": order, "note": order})
        self.assertEqual(rows[0].cells["date"]["source"], "table")
        self.assertIs(rows[0].cells["date"]["conflict"], False)
        self.assertIs(rows[0].cells["note"]["conflict"], False)
        self.assertEqual(decide, [])

    def test_a_decided_source_order_settles_two_values_of_the_winning_source(self):
        rows, decide = self.merged(
            [
                partial(
                    claims=[
                        claim("note", "first", "table"),
                        claim("note", "second", "table"),
                        claim("note", "third", "name"),
                    ]
                )
            ],
            priority={"note": ["existing", "typed", "table", "name"]},
        )
        self.assertEqual(rows[0].cells["note"]["value"], "first")
        self.assertIs(rows[0].cells["note"]["conflict"], False)
        self.assertEqual(decide, [])

    def test_a_choice_counts_the_value_the_row_takes_from_that_source(self):
        _, decide = self.merged(
            [
                partial(
                    claims=[
                        claim("note", "first", "table"),
                        claim("note", "second", "table"),
                        claim("note", "other", "name"),
                    ]
                )
            ]
        )
        (conflict,) = decide
        table = next(c for c in conflict.detail["choices"] if c["source"] == "table")
        self.assertEqual((table["value"], table["rows"]), ("first", 1))

    def test_two_different_values_of_one_source_are_a_conflict_that_names_both(self):
        rows, decide = self.merged(
            [
                partial(
                    claims=[
                        claim("note", "first note", "typed"),
                        claim("note", "second note", "typed"),
                    ],
                )
            ]
        )
        self.assertIs(rows[0].cells["note"]["conflict"], True)
        (conflict,) = [d for d in decide if d.kind == "conflict"]
        self.assertEqual(conflict.rows, ("xrf:3@12v",))
        self.assertEqual(conflict.detail["values"], [["first note", "second note"]])

    def test_a_conflict_lists_one_choice_per_source_with_its_row_count(self):
        month = {"start": "2026-02-01", "end": "2026-02-28"}
        _, decide = self.merged(
            [
                partial(
                    number=n,
                    claims=[
                        claim("date", "2026-03-05", "header"),
                        claim("date", month, "table"),
                    ],
                )
                for n in ("1", "2")
            ]
        )
        (conflict,) = [d for d in decide if d.kind == "conflict"]
        self.assertEqual(
            conflict.detail["choices"],
            [
                {"source": "header", "value": "2026-03-05", "rows": 2},
                {"source": "table", "value": month, "rows": 2},
            ],
        )
        self.assertEqual(conflict.detail["values"], [["2026-03-05", month]])

    def test_the_value_shown_for_a_source_is_its_most_frequent_one(self):
        _, decide = self.merged(
            [
                partial(
                    number=n,
                    claims=[claim("note", "from name", "name")]
                    + [claim("note", text, "table")],
                )
                for n, text in (("1", "a"), ("2", "b"), ("3", "b"))
            ]
        )
        (conflict,) = [d for d in decide if d.kind == "conflict"]
        by_source = {c["source"]: c for c in conflict.detail["choices"]}
        self.assertEqual(by_source["table"]["value"], "b")
        self.assertEqual(by_source["table"]["rows"], 3)
        self.assertEqual(by_source["name"]["rows"], 3)

    def test_an_existing_value_wins_and_a_different_source_value_is_a_conflict(self):
        rows, _ = self.merged(
            [
                partial(
                    analysis_id="a1",
                    claims=[
                        claim("sample", "Blue", "existing"),
                        claim("sample", "Red", "table"),
                    ],
                )
            ]
        )
        self.assertEqual(rows[0].origin, "existing")
        self.assertEqual(rows[0].analysis_id, "a1")
        self.assertEqual(rows[0].cells["sample"]["value"], "Blue")
        self.assertIs(rows[0].cells["sample"]["conflict"], True)

    def test_a_missing_date_takes_the_campaign_date_as_assumed(self):
        rows, _ = self.merged([partial()], {"date_start": "2026-02-12"})
        cell = rows[0].cells["date"]
        self.assertEqual(cell["value"], "2026-02-12")
        self.assertEqual(cell["degree"], "assumed")
        self.assertEqual(cell["source"], "campaign")
        self.assertEqual(cell["claims"][0]["locator"], "campaign")

    def test_a_campaign_with_two_dates_gives_a_range(self):
        rows, _ = self.merged(
            [partial()], {"date_start": "2026-02-11", "date_end": "2026-02-12"}
        )
        self.assertEqual(
            rows[0].cells["date"]["value"],
            {"start": "2026-02-11", "end": "2026-02-12"},
        )

    def test_degrees(self):
        self.assertEqual(merge.degree_of(claim("code", "a", "typed")), "typed")
        self.assertEqual(merge.degree_of(claim("code", "a", "name")), "read")
        self.assertEqual(merge.degree_of(claim("code", "a", "name", "rule")), "deduced")
        self.assertEqual(merge.degree_of(claim("date", "a", "campaign")), "assumed")

    def test_a_row_without_technique_is_not_ready(self):
        rows, _ = self.merged(
            [
                partial(
                    claims=[
                        claim("code", "X", "name"),
                        claim("date", "2026-02-12", "header"),
                    ]
                )
            ]
        )
        self.assertFalse(merge.is_ready(rows[0].cells))
        self.assertTrue(merge.is_ready(rows[0].cells, existing=True))
        rows, _ = self.merged([partial(claims=full())])
        self.assertTrue(merge.is_ready(rows[0].cells))

    def test_an_existing_row_with_a_conflict_is_not_ready(self):
        rows, _ = self.merged(
            [
                partial(
                    claims=[
                        claim("sample", "Blue", "existing"),
                        claim("sample", "Red", "table"),
                    ]
                )
            ]
        )
        self.assertFalse(merge.is_ready(rows[0].cells, existing=True))

    def test_rows_are_in_page_order(self):
        rows, _ = self.merged([partial(folio=f) for f in ("31v", "12r", "2r", "1v")])
        self.assertEqual(
            [r.key.split("@")[1] for r in rows], ["1v", "2r", "12r", "31v"]
        )

    def test_an_ambiguous_instrument_date_is_resolved_by_the_campaign_interval(self):
        cands = {"candidates": ["2026-02-12", "2026-12-02"]}
        rows, decide = self.merged(
            [partial(claims=[claim("date", cands, "header", "unknown")])],
            {"date_start": "2026-02-11", "date_end": "2026-02-12"},
        )
        cell = rows[0].cells["date"]
        self.assertEqual(cell["value"], "2026-02-12")
        self.assertEqual(cell["degree"], "deduced")
        self.assertIs(cell["conflict"], False)
        self.assertEqual(decide, [])

    def test_an_ambiguous_instrument_date_without_campaign_stays_unresolved(self):
        cands = {"candidates": ["2026-02-12", "2026-12-02"]}
        rows, _ = self.merged(
            [
                partial(
                    claims=[
                        claim("code", "X", "name"),
                        claim("technique", "xrf", "name"),
                        claim("date", cands, "header", "unknown"),
                    ]
                )
            ]
        )
        cell = rows[0].cells["date"]
        self.assertIsNone(cell["value"])
        self.assertEqual(len(cell["claims"]), 1)
        self.assertFalse(merge.is_ready(rows[0].cells))

    def test_an_unresolved_date_lets_the_next_source_win(self):
        cands = {"candidates": ["2026-02-12", "2026-12-02"]}
        rows, _ = self.merged(
            [
                partial(
                    claims=[
                        claim("date", cands, "header", "unknown"),
                        claim("date", "2026-02-20", "table"),
                    ]
                )
            ]
        )
        cell = rows[0].cells["date"]
        self.assertEqual(cell["value"], "2026-02-20")
        self.assertIs(cell["conflict"], False)

    def test_words_from_several_sources_are_all_kept(self):
        rows, decide = self.merged(
            [
                partial(
                    claims=[
                        claim("word", "Blue", "table"),
                        claim("word", "blue", "annotations"),
                        claim("word", "Gold", "annotations"),
                    ]
                )
            ]
        )
        cell = rows[0].cells["word"]
        self.assertEqual(cell["value"], ["Blue", "Gold"])
        self.assertIs(cell["conflict"], False)
        self.assertEqual(decide, [])

    def test_a_partial_without_number_never_joins_another(self):
        rows, _ = self.merged(
            [
                partial(claims=full()),
                partial(number=None, item_ids=("i9",), anchors=("item:i9",)),
                partial(family=None, number=None, folio=None),
            ]
        )
        self.assertEqual(len(rows), 3)
        self.assertEqual(len({r.key for r in rows}), 3)
        self.assertIn("?:item:i9@12v", [r.key for r in rows])

    def test_an_ambiguous_instrument_date_falls_back_to_the_campaign_range(self):
        cands = {"candidates": ["2026-02-12", "2026-12-02"]}
        rows, decide = self.merged(
            [partial(claims=[claim("date", cands, "header", "unknown")])],
            {"date_start": "2026-01-01", "date_end": "2026-12-31"},
        )
        cell = rows[0].cells["date"]
        self.assertEqual(cell["value"], {"start": "2026-01-01", "end": "2026-12-31"})
        self.assertEqual(cell["source"], "campaign")
        self.assertEqual(cell["degree"], "assumed")
        self.assertIs(cell["conflict"], False)
        self.assertEqual(cell["claims"][0]["value"], cands)
        self.assertEqual(len(cell["claims"]), 2)
        self.assertEqual(decide, [])

    def test_two_ways_of_naming_an_instrument_are_not_a_conflict(self):
        rows, decide = self.merged(
            [
                partial(
                    claims=[
                        claim("instrument", {"name": "Elio", "serial": None}, "table"),
                        claim(
                            "instrument", {"name": "ELIO", "serial": "SN123"}, "header"
                        ),
                    ]
                )
            ]
        )
        cell = rows[0].cells["instrument"]
        self.assertEqual(cell["value"], {"name": "Elio", "serial": None})
        self.assertEqual(cell["source"], "table")
        self.assertIs(cell["conflict"], False)
        self.assertEqual(len(cell["claims"]), 2)
        self.assertEqual(decide, [])


class CodeAndStoredTests(SimpleTestCase):
    def test_a_file_matched_to_a_stored_analysis_gives_a_ready_row(self):
        file = partial(
            number="7",
            folio="1r",
            code="X7",
            claims=[
                claim("code", "X7", "name"),
                claim("technique", "xrf", "name"),
                claim("date", "2026-02-12", "header"),
            ],
            item_ids=("i1",),
        )
        stored = partial(
            number="7",
            folio="1r",
            code="X 7",
            analysis_id="a1",
            claims=[
                claim("code", "X 7", "existing"),
                claim("code", "X07", "existing"),
                claim("technique", "xrf", "existing"),
            ],
        )
        rows, decide = merge.merge([file, stored], {})
        self.assertEqual(len(rows), 1)
        self.assertIs(rows[0].cells["code"]["conflict"], False)
        self.assertTrue(merge.is_ready(rows[0].cells, existing=True))
        self.assertEqual(decide, [])

    def test_a_claim_matching_two_stored_analyses_keeps_both_as_candidates(self):
        stored = [
            partial(
                folio="31v", analysis_id="a1", claims=[claim("code", "X 3", "existing")]
            ),
            partial(
                folio="1v", analysis_id="a2", claims=[claim("code", "X 3", "existing")]
            ),
        ]
        line = partial(folio=None, claims=[claim("note", "n", "table")])
        rows, decide = merge.merge([*stored, line], {}, keep_unreferenced=False)
        self.assertEqual(
            sorted(r.key for r in rows), ["xrf:3@1v", "xrf:3@31v", "xrf:3@?"]
        )
        pairs = [d for d in decide if d.kind == "ambiguous_pair"]
        self.assertEqual(len(pairs), 1)
        self.assertEqual(set(pairs[0].rows), {"xrf:3@1v", "xrf:3@31v", "xrf:3@?"})

    def test_an_unreferenced_stored_analysis_is_dropped(self):
        stored = partial(analysis_id="a1", claims=[claim("code", "X 3", "existing")])
        rows, decide = merge.merge([stored], {})
        self.assertEqual(rows, [])
        self.assertEqual(decide, [])

    def test_keep_unreferenced_keeps_it(self):
        stored = partial(analysis_id="a1", claims=[claim("code", "X 3", "existing")])
        rows, _ = merge.merge([stored], {}, keep_unreferenced=True)
        self.assertEqual([r.origin for r in rows], ["existing"])

    def test_a_stored_analysis_a_file_refers_to_is_kept(self):
        stored = partial(analysis_id="a1", claims=[claim("code", "X 3", "existing")])
        file = partial(claims=full(), item_ids=("i1",))
        rows, _ = merge.merge([stored, file], {})
        self.assertEqual([r.origin for r in rows], ["existing"])


class UnexpectedValueTests(SimpleTestCase):
    def test_a_numeric_folio_claim_does_not_break_the_sort(self):
        rows, _ = merge.merge(
            [
                partial(
                    family=None,
                    number=None,
                    folio=None,
                    claims=[claim("folio", 12, "typed")],
                ),
                partial(folio="2r"),
            ],
            {},
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].key.split("@")[1], "2r")

    def test_a_date_that_is_not_a_day_counts_as_no_value(self):
        for value in (
            "12/02/2026",
            5,
            {"start": "2026-02-01", "end": 5},
            {"candidates": [3]},
        ):
            rows, _ = merge.merge(
                [
                    partial(
                        claims=[
                            claim("date", value, "table"),
                            claim("date", "2026-02-12", "header"),
                        ]
                    )
                ],
                {"date_start": "2026-02-10", "date_end": "2026-02-12"},
            )
            cell = rows[0].cells["date"]
            self.assertEqual(cell["value"], "2026-02-12", value)
            self.assertIs(cell["conflict"], False, value)


class CellOfTests(SimpleTestCase):
    def test_a_cell_of_claims_is_the_cell_merge_gives(self):
        claims = [claim("note", "a", "table"), claim("note", "b", "typed")]
        rows, _ = merge.merge([partial(claims=claims)], {})
        self.assertEqual(merge.cell_of("note", claims, {}), rows[0].cells["note"])

    def test_a_date_without_a_resolved_claim_takes_the_campaign(self):
        cell = merge.cell_of("date", [], {"date_start": "2026-02-10"})
        self.assertEqual(
            (cell["value"], cell["degree"], cell["source"]),
            ("2026-02-10", "assumed", "campaign"),
        )

    def test_words_keep_every_distinct_value(self):
        claims = [claim("word", "red", "table"), claim("word", "Red", "annotations")]
        self.assertEqual(merge.cell_of("word", claims, {})["value"], ["red"])


class GroupedTests(SimpleTestCase):
    def test_partials_are_grouped_under_the_keys_merge_gives(self):
        a, b = partial(), partial(claims=[claim("note", "n", "table")])
        found, _ = merge.grouped([a, b, partial(number="4")])
        self.assertEqual(list(found), ["xrf:3@12v", "xrf:4@12v"])
        self.assertEqual(found["xrf:3@12v"], [a, b])

    def test_a_file_is_grouped_under_its_stem(self):
        a = partial(stem="blue_1", number="1", folio=None, family=None)
        self.assertEqual(list(merge.grouped([a])[0]), ["file:blue_1"])


class FileRowTests(SimpleTestCase):
    def file(self, stem, number="3", folio="12v", family="xrf", **kw):
        return partial(
            family=family,
            number=number,
            folio=folio,
            stem=stem,
            item_ids=(f"i-{stem}",),
            anchors=(f"item:i-{stem}",),
            claims=full(),
            **kw,
        )

    def line(self, folio="12v", **kw):
        return partial(folio=folio, claims=[claim("note", "n", "table")], **kw)

    def test_files_with_one_number_and_different_stems_are_different_rows(self):
        rows, decide = merge.merge(
            [
                self.file("blue_1", "1", None, None),
                self.file("green_1", "1", None, None),
                self.file("red_1", "1", None, None),
            ],
            {},
        )
        self.assertEqual(
            [r.key for r in rows], ["file:blue_1", "file:green_1", "file:red_1"]
        )
        self.assertEqual(decide, [])

    def test_files_of_the_same_family_number_and_page_stay_two_rows(self):
        rows, _ = merge.merge([self.file("s1_x03_rouge"), self.file("s1_x03_bleu")], {})
        self.assertEqual(len(rows), 2)

    def test_a_line_with_family_number_and_page_joins_the_only_file_row(self):
        rows, decide = merge.merge([self.file("s1_x03"), self.line()], {})
        self.assertEqual([r.key for r in rows], ["file:s1_x03"])
        self.assertEqual(rows[0].cells["note"]["value"], "n")
        self.assertEqual(decide, [])

    def test_a_line_with_a_page_joins_a_file_row_that_has_none(self):
        rows, _ = merge.merge([self.file("x03", folio=None), self.line()], {})
        self.assertEqual([r.key for r in rows], ["file:x03"])

    def test_a_line_without_a_page_joins_the_only_file_row(self):
        rows, decide = merge.merge([self.file("s1_x03"), self.line(folio=None)], {})
        self.assertEqual([r.key for r in rows], ["file:s1_x03"])
        self.assertEqual(decide, [])

    def test_a_line_of_another_page_does_not_join_a_file_row(self):
        rows, _ = merge.merge([self.file("s1_x03"), self.line(folio="5r")], {})
        self.assertEqual(sorted(r.key for r in rows), ["file:s1_x03", "xrf:3@5r"])

    def test_a_line_matching_several_file_rows_is_its_own_row_and_to_decide(self):
        rows, decide = merge.merge(
            [self.file("s1_x03_rouge"), self.file("s1_x03_bleu"), self.line()], {}
        )
        self.assertEqual(
            sorted(r.key for r in rows),
            ["file:s1_x03_bleu", "file:s1_x03_rouge", "xrf:3@12v"],
        )
        pairs = [d for d in decide if d.kind == "ambiguous_pair"]
        self.assertEqual(len(pairs), 1)
        self.assertEqual(
            set(pairs[0].rows),
            {"file:s1_x03_rouge", "file:s1_x03_bleu", "xrf:3@12v"},
        )

    def test_a_line_without_a_page_and_several_file_rows_is_to_decide(self):
        rows, decide = merge.merge(
            [
                self.file("a_x03", folio="1v"),
                self.file("b_x03", folio="2r"),
                self.line(folio=None),
            ],
            {},
        )
        self.assertEqual(len(rows), 3)
        pairs = [d for d in decide if d.kind == "ambiguous_pair"]
        self.assertEqual(set(pairs[0].rows), {"file:a_x03", "file:b_x03", "xrf:3@?"})

    def test_a_line_joins_by_stem_whatever_its_code_reads(self):
        line = partial(family=None, number=None, folio=None, stem="blue_1")
        for order in (1, -1):
            rows, decide = merge.merge(
                [self.file("blue_1", "1", None, None), line][::order], {}
            )
            self.assertEqual([r.key for r in rows], ["file:blue_1"])
            self.assertEqual(decide, [])

    def test_a_line_naming_a_file_not_yet_deposited_is_its_own_row(self):
        line = partial(family=None, number=None, folio=None, stem="blue_1")
        rows, _ = merge.merge([line], {})
        self.assertEqual([r.key for r in rows], ["file:blue_1"])

    def test_a_line_joins_a_repeat_by_any_of_its_stems(self):
        rows, _ = merge.merge(
            [
                self.file("s1_x03", stems=("s1_x03", "s1_x03b")),
                partial(family=None, number=None, folio=None, stem="s1_x03b"),
            ],
            {},
        )
        self.assertEqual([r.key for r in rows], ["file:s1_x03"])

    def test_a_stemless_line_joins_the_file_row_a_stem_line_made(self):
        named = partial(stem="blue_1", number="1", family="xrf", folio="12v")
        rows, _ = merge.merge([named, self.line(number="1")], {})
        self.assertEqual([r.key for r in rows], ["file:blue_1"])

    def test_two_stemless_lines_still_join_by_family_number_and_page(self):
        rows, _ = merge.merge([self.line(), self.line()], {})
        self.assertEqual([r.key for r in rows], ["xrf:3@12v"])

    def test_a_long_stem_is_bounded_and_stays_unique(self):
        first, second = "a" * 150 + "1", "a" * 150 + "2"
        rows, _ = merge.merge(
            [self.file(first, "1", None, None), self.file(second, "2", None, None)],
            {},
        )
        keys = [r.key for r in rows]
        self.assertEqual(len(set(keys)), 2)
        self.assertTrue(
            all(k.startswith("long:") and len(k) <= merge.KEY_MAX for k in keys)
        )


class SplitKeyTests(SimpleTestCase):
    def file(self, stem, family=None, number="1", folio=None, **kw):
        return partial(
            family=family,
            number=number,
            folio=folio,
            stem=stem,
            item_ids=(f"i-{stem}-{kw.get('part', '')}-{kw.get('folder', '')}",),
            anchors=(f"item:{stem}-{kw.get('part', '')}-{kw.get('folder', '')}",),
            claims=full(),
            **kw,
        )

    def test_a_split_stem_is_keyed_by_its_part(self):
        rows, decide = merge.merge(
            [
                self.file("blue_1", folio="12v", part="?@12v"),
                self.file("blue_1", folio="13r", part="?@13r"),
            ],
            {},
        )
        self.assertEqual(
            [r.key for r in rows], ["file:blue_1|?@12v", "file:blue_1|?@13r"]
        )
        self.assertEqual(decide, [])

    def test_a_folder_is_part_of_the_key(self):
        rows, _ = merge.merge(
            [
                self.file("x", number=None, folder="sample_1"),
                self.file("x", number=None, folder="sample_2"),
            ],
            {},
        )
        self.assertEqual([r.key for r in rows], ["file:sample_1/x", "file:sample_2/x"])

    def test_a_line_joins_the_part_its_page_agrees_with(self):
        parts = [
            self.file("blue_1", folio="12v", part="?@12v"),
            self.file("blue_1", folio="13r", part="?@13r"),
        ]
        line = partial(
            family=None,
            number=None,
            folio="13r",
            stem="blue_1",
            claims=[claim("note", "n", "table")],
        )
        rows, decide = merge.merge([*parts, line], {})
        by_key = {r.key: r for r in rows}
        self.assertEqual(sorted(by_key), ["file:blue_1|?@12v", "file:blue_1|?@13r"])
        self.assertIn("note", by_key["file:blue_1|?@13r"].cells)
        self.assertNotIn("note", by_key["file:blue_1|?@12v"].cells)
        self.assertEqual(decide, [])

    def test_a_line_that_agrees_with_no_single_part_stays_alone(self):
        parts = [
            self.file("blue_1", folio="12v", part="?@12v"),
            self.file("blue_1", folio="13r", part="?@13r"),
        ]
        line = partial(
            family=None,
            number=None,
            folio=None,
            stem="blue_1",
            claims=[claim("note", "n", "table")],
        )
        rows, _ = merge.merge([*parts, line], {})
        self.assertEqual(
            sorted(r.key for r in rows),
            ["file:blue_1", "file:blue_1|?@12v", "file:blue_1|?@13r"],
        )

    def test_a_line_never_takes_the_key_of_a_file_row(self):
        files = [
            self.file("x", number=None, folder=""),
            self.file("x", number=None, folder="sub"),
        ]
        line = partial(
            family=None,
            number=None,
            folio=None,
            stem="x",
            claims=[claim("note", "n", "table")],
        )
        rows, _ = merge.merge([*files, line], {})
        self.assertEqual(
            sorted(r.key for r in rows), ["file:sub/x", "file:x", "file:x|line"]
        )

    def folder_files(self):
        return [
            self.file("x", number=None, folder="run1"),
            self.file("x", number=None, folder="run2/sub"),
        ]

    def folder_line(self, folder, **kw):
        return partial(
            family=None,
            number=None,
            folio=None,
            stem="x",
            folder=folder,
            claims=[claim("note", "n", "table")],
            **kw,
        )

    def test_a_line_naming_a_folder_joins_the_file_row_of_that_folder(self):
        rows, _ = merge.merge([*self.folder_files(), self.folder_line("run2/sub")], {})
        by_key = {r.key: r for r in rows}
        self.assertEqual(sorted(by_key), ["file:run1/x", "file:run2/sub/x"])
        self.assertIn("note", by_key["file:run2/sub/x"].cells)
        self.assertNotIn("note", by_key["file:run1/x"].cells)

    def test_a_folder_written_as_the_end_of_the_path_joins_that_row(self):
        rows, _ = merge.merge([*self.folder_files(), self.folder_line("sub")], {})
        by_key = {r.key: r for r in rows}
        self.assertIn("note", by_key["file:run2/sub/x"].cells)

    def test_a_line_without_folder_keeps_the_rule_of_two_same_named_files(self):
        rows, _ = merge.merge([*self.folder_files(), self.folder_line("")], {})
        self.assertIn("file:x", [r.key for r in rows])

    def test_a_folder_no_file_has_falls_back_to_the_rule_without_folder(self):
        rows, _ = merge.merge([*self.folder_files(), self.folder_line("elsewhere")], {})
        self.assertIn("file:x", [r.key for r in rows])


class StoredAnalysisTests(SimpleTestCase):
    def file(self, stem, number, folio=None, family="xrf", analysis=None):
        return partial(
            family=family,
            number=number,
            folio=folio,
            stem=stem,
            item_ids=(f"i-{stem}",),
            anchors=(f"item:i-{stem}",),
            analysis_id=analysis,
            claims=full(),
        )

    def stored(self, number, folio, analysis):
        return partial(
            number=number,
            folio=folio,
            analysis_id=analysis,
            claims=[claim("code", f"XRF {number}", "existing")],
            anchors=(f"analysis:{analysis}",),
        )

    def test_a_stored_analysis_never_joins_a_page_less_file_row_on_number_alone(self):
        files = [
            self.file("blue_1", "1"),
            self.file("green_1", "1"),
            self.file("blue_2", "2"),
            self.file("green_2", "2"),
            self.file("red_3", "3"),
        ]
        stored = [
            self.stored("1", "12v", "A1"),
            self.stored("2", "40r", "A2"),
            self.stored("3", "41r", "A3"),
            self.stored("9", "50r", "A9"),
        ]
        rows, decide = merge.merge([*files, *stored], {})
        self.assertEqual(len(rows), 5)
        self.assertTrue(all(r.key.startswith("file:") for r in rows))
        self.assertEqual({r.analysis_id for r in rows}, {None})
        self.assertEqual(decide, [])

    def test_a_stored_analysis_joins_a_file_row_whose_family_number_and_page_equal_its_own(
        self,
    ):
        rows, decide = merge.merge(
            [self.file("s1_x03", "3", "12v"), self.stored("3", "12v", "A")], {}
        )
        self.assertEqual([(r.key, r.analysis_id) for r in rows], [("file:s1_x03", "A")])
        self.assertEqual(decide, [])

    def test_a_stored_analysis_does_not_join_across_an_unread_page(self):
        rows, _ = merge.merge(
            [self.file("s1_x03", "3"), self.stored("3", "12v", "A")], {}
        )
        self.assertEqual([r.key for r in rows], ["file:s1_x03"])
        self.assertIsNone(rows[0].analysis_id)

    def test_a_stored_analysis_joins_the_row_already_carrying_its_id(self):
        rows, decide = merge.merge(
            [self.file("s1_x03", "3", analysis="A"), self.stored("3", "12v", "A")], {}
        )
        self.assertEqual([(r.key, r.analysis_id) for r in rows], [("file:s1_x03", "A")])
        self.assertEqual(decide, [])

    def test_two_files_proposing_one_card_are_two_rows_and_one_question(self):
        rows, decide = merge.merge(
            [
                self.file("s1_f12v_x03_rouge", "3", "12v", analysis="P"),
                self.file("s1_f12v_x03_bleu", "3", "12v", analysis="P"),
                self.stored("3", "12v", "P"),
            ],
            {},
        )
        self.assertEqual(
            sorted(r.key for r in rows),
            ["file:s1_f12v_x03_bleu", "file:s1_f12v_x03_rouge"],
        )
        (pair,) = decide
        self.assertEqual(pair.kind, "ambiguous_pair")
        self.assertEqual(pair.detail, {"analysis": "P"})
        self.assertEqual(
            set(pair.rows), {"file:s1_f12v_x03_bleu", "file:s1_f12v_x03_rouge"}
        )

    def test_several_exact_file_rows_for_a_stored_analysis_are_to_decide(self):
        rows, decide = merge.merge(
            [
                self.file("a_rouge", "3", "12v"),
                self.file("a_bleu", "3", "12v"),
                self.stored("3", "12v", "A"),
            ],
            {},
        )
        self.assertEqual(len(rows), 3)
        (pair,) = decide
        self.assertEqual(pair.kind, "ambiguous_pair")


class LineFileCellTests(SimpleTestCase):
    def file(self, stem, number="3", folio="12v", family="xrf"):
        return partial(
            family=family,
            number=number,
            folio=folio,
            stem=stem,
            item_ids=(f"i-{stem}",),
            anchors=(f"item:i-{stem}",),
            claims=full(),
        )

    def line(self, stem, folio="12v", **kw):
        return partial(
            folio=folio, stem=stem, claims=[claim("note", "n", "table")], **kw
        )

    def test_a_line_naming_no_deposited_file_follows_its_code_to_the_only_file_row(
        self,
    ):
        rows, decide = merge.merge(
            [self.file("xrf3_f12v"), self.line("xrf3_f12v_bis")], {}
        )
        self.assertEqual([r.key for r in rows], ["file:xrf3_f12v"])
        self.assertEqual(rows[0].cells["note"]["value"], "n")
        self.assertEqual(decide, [])

    def test_a_line_naming_no_deposited_file_and_no_file_row_keeps_the_stem_key(self):
        rows, _ = merge.merge([self.line("xrf3_f12v_bis")], {})
        self.assertEqual([r.key for r in rows], ["file:xrf3_f12v_bis"])

    def test_the_stem_of_a_line_still_finds_a_file_deposited_later(self):
        line = self.line("blue_1", folio=None, family=None, number=None)
        alone, _ = merge.merge([line], {})
        joined, _ = merge.merge([line, self.file("blue_1", "1", None, None)], {})
        self.assertEqual(
            ([r.key for r in alone], [r.key for r in joined]),
            (["file:blue_1"], ["file:blue_1"]),
        )

    def test_two_lines_of_the_same_unknown_stem_share_a_row(self):
        rows, _ = merge.merge([self.line("blue_1_bis"), self.line("blue_1_bis")], {})
        self.assertEqual([r.key for r in rows], ["file:blue_1_bis"])


class AmbiguityKeyTests(SimpleTestCase):
    def test_the_key_of_an_ambiguity_is_bounded_and_the_names_are_kept(self):
        stems = [f"tsakali_{n}r_" + "blue" * 22 for n in range(5)]
        files = [
            partial(
                family="xrf",
                number="3",
                folio="12v",
                stem=stem,
                item_ids=(f"i{n}",),
                anchors=(f"item:i{n}",),
                claims=full(),
            )
            for n, stem in enumerate(stems)
        ]
        line = partial(folio="12v", claims=[claim("note", "n", "table")])
        rows, decide = merge.merge([*files, line], {})
        (pair,) = decide
        self.assertLessEqual(len(pair.key), merge.KEY_MAX)
        self.assertEqual(len(pair.detail["names"]), 6)
        self.assertEqual(pair.detail["names"][0], f"file:{stems[0]}")
        self.assertTrue(all(len(k) <= merge.KEY_MAX for k in pair.rows))
        self.assertEqual(len({r.key for r in rows}), 6)

    def test_two_different_file_values_in_one_row_are_no_conflict(self):
        file = partial(
            stem="blue_1",
            item_ids=("i1", "i2"),
            anchors=("item:i1", "item:i2"),
            claims=[
                claim("file", "blue_1.txt", "name"),
                claim("file", "Blue_1.spx", "name"),
            ],
        )
        rows, decide = merge.merge([file], {})
        self.assertFalse(rows[0].cells["file"]["conflict"])
        self.assertEqual([d for d in decide if d.kind == "conflict"], [])


class TypedAnswerTests(SimpleTestCase):
    def cell(self, field, claims, campaign=None):
        return merge.cell_of(field, claims, campaign or {})

    def test_a_date_typed_over_a_header_date_is_no_conflict(self):
        cell = self.cell(
            "date",
            [
                claim("date", "2026-03-01", "typed"),
                claim("date", "2026-02-12", "header"),
            ],
        )
        self.assertEqual((cell["value"], cell["degree"]), ("2026-03-01", "typed"))
        self.assertFalse(cell["conflict"])
        self.assertEqual(len(cell["claims"]), 2)

    def test_a_value_typed_over_a_file_value_is_no_conflict(self):
        cell = self.cell(
            "folio", [claim("folio", "3r", "typed"), claim("folio", "1r", "name")]
        )
        self.assertEqual((cell["value"], cell["degree"]), ("3r", "typed"))
        self.assertFalse(cell["conflict"])
        self.assertEqual([c["value"] for c in cell["claims"]], ["3r", "1r"])

    def test_two_sources_that_differ_stay_in_conflict(self):
        cell = self.cell(
            "date",
            [
                claim("date", "2026-03-01", "table"),
                claim("date", "2026-02-12", "header"),
            ],
        )
        self.assertTrue(cell["conflict"])
        cell = self.cell(
            "folio", [claim("folio", "3r", "table"), claim("folio", "1r", "name")]
        )
        self.assertTrue(cell["conflict"])

    def test_a_stored_value_still_ranks_above_a_typed_one(self):
        cell = self.cell(
            "folio", [claim("folio", "3r", "typed"), claim("folio", "1r", "existing")]
        )
        self.assertEqual(cell["source"], "existing")


class HandGroupTests(SimpleTestCase):
    def two(self, **kw):
        first = partial(
            family=None,
            number=None,
            folio=None,
            claims=full(),
            item_ids=("a",),
            stem="a",
            anchors=("item:a",),
            **kw,
        )
        second = partial(
            family=None,
            number=None,
            folio=None,
            claims=full(),
            item_ids=("b",),
            stem="b",
            anchors=("item:b",),
        )
        return first, second

    def test_rows_of_a_group_are_one_row_with_every_item(self):
        first, second = self.two()
        rows, _ = merge.merge(
            [first, second], {"groups": [{"anchors": ["item:a", "item:b"]}]}
        )
        (row,) = rows
        self.assertEqual(row.key, "file:a")
        self.assertEqual(row.item_ids, ("a", "b"))
        self.assertEqual(row.anchors, ("item:a", "item:b"))
        self.assertEqual(row.grouped, "hand")

    def test_without_a_group_they_stay_two_rows(self):
        rows, _ = merge.merge(list(self.two()), {})
        self.assertEqual([r.key for r in rows], ["file:a", "file:b"])
        self.assertEqual({r.grouped for r in rows}, {""})

    def test_the_head_is_the_group_of_the_first_anchor(self):
        first, second = self.two()
        rows, _ = merge.merge(
            [first, second], {"groups": [{"anchors": ["item:b", "item:a"]}]}
        )
        self.assertEqual([r.key for r in rows], ["file:b"])
        self.assertEqual(rows[0].item_ids, ("b", "a"))

    def test_a_set_shrinks_when_an_anchor_is_gone_and_a_lone_anchor_is_ignored(self):
        first, second = self.two()
        gone = {"groups": [{"anchors": ["item:a", "item:b", "item:zz"]}]}
        (row,) = merge.merge([first, second], gone)[0]
        self.assertEqual(row.item_ids, ("a", "b"))
        lone = {"groups": [{"anchors": ["item:a", "item:zz"]}]}
        rows, _ = merge.merge([first, second], lone)
        self.assertEqual(len(rows), 2)

    def test_malformed_groups_are_ignored(self):
        first, second = self.two()
        for groups in ("x", [1], [{"anchors": "item:a"}], [{"anchors": [1, 2]}]):
            rows, _ = merge.merge([first, second], {"groups": groups})
            self.assertEqual(len(rows), 2)

    def test_a_folder_partial_is_marked_folder(self):
        first, _ = self.two(grouping="folder")
        (row,), _ = merge.merge([first], {})
        self.assertEqual(row.grouped, "folder")

    def test_the_head_of_a_group_keeps_its_row_in_grouped_keys(self):
        first, second = self.two()
        hand = {"groups": [{"anchors": ["item:a", "item:b"]}]}
        groups, joined = merge.grouped([first, second], hand)
        self.assertEqual(list(groups), ["file:a"])
        self.assertEqual(joined, {"file:a": {"item:a"}})

    def test_the_first_anchors_name_the_head_whatever_the_order_of_the_rows(self):
        first, second = self.two()
        hand = {"groups": [{"anchors": ["item:b", "item:a"], "head": ["item:b"]}]}
        groups, joined = merge.grouped([first, second], hand)
        self.assertEqual(list(groups), ["file:b"])
        self.assertEqual(joined, {"file:b": {"item:b"}})

    def test_a_pending_pair_names_no_row_a_hand_group_absorbed(self):
        kw = dict(family="xrf", number="3", folio="12v", claims=full())
        a = partial(item_ids=("a",), stem="a", anchors=("item:a",), **kw)
        b = partial(item_ids=("b",), stem="b", anchors=("item:b",), **kw)
        line = partial(family="xrf", number="3", folio="12v", anchors=("line:1",))
        hand = {"groups": [{"anchors": ["item:a", "item:b"]}]}
        rows, decide = merge.merge([a, b, line], hand)
        keys = {r.key for r in rows}
        for pending in decide:
            self.assertTrue(set(pending.rows) <= keys, pending.rows)

    def pages(self):
        return [
            partial(folio="1v", anchors=("item:a",)),
            partial(folio="2r", anchors=("item:b",)),
            partial(folio=None, anchors=("line:1",)),
        ]

    def test_a_hand_join_of_the_page_less_row_leaves_nothing_to_decide(self):
        hand = {"groups": [{"anchors": ["item:a", "line:1"], "head": ["item:a"]}]}
        rows, decide = merge.merge(self.pages(), hand)
        self.assertEqual(decide, [])
        self.assertEqual([r.key for r in rows], ["xrf:3@1v", "xrf:3@2r"])

    def test_an_ambiguity_names_the_row_now_holding_an_absorbed_candidate(self):
        hand = {"groups": [{"anchors": ["item:b", "item:a"], "head": ["item:b"]}]}
        _rows, decide = merge.merge(self.pages(), hand)
        (pending,) = decide
        self.assertEqual(pending.detail["names"], ["xrf:3@2r", "xrf:3@?"])
        self.assertEqual(pending.rows, ("xrf:3@2r", "xrf:3@?"))

    def test_a_pair_decision_moving_a_hand_head_keeps_the_hand_marking(self):
        other = partial(family="icp", number="9", folio="3r", anchors=("item:d",))
        hand = {"groups": [{"anchors": ["item:a", "item:d"], "head": ["item:a"]}]}
        decision = {
            "action": "join",
            "value": "xrf:3@2r",
        }
        pairs = {merge.stored_key("xrf:3@1v | xrf:3@2r | xrf:3@?"): decision}
        rows, _ = merge.merge([*self.pages(), other], {**hand, "pairs": pairs})
        held = [r for r in rows if "item:a" in r.anchors]
        self.assertEqual([(r.key, r.grouped) for r in held], [("xrf:3@2r", "hand")])

    def test_grouping_runs_the_reading_once(self):
        first, second = self.two()
        with mock.patch.object(merge, "_group", wraps=merge._group) as reading:
            merge.grouped([first, second], {})
        self.assertEqual(reading.call_count, 1)


class AnalysisTypeTests(SimpleTestCase):
    def photo(self, extra=()):
        from manuspectrum.analysis_batches.sources import images

        return partial(
            family=None,
            number=None,
            folio=None,
            kind="imaging",
            claims=(
                claim("code", "p1", "images"),
                claim("technique", "macro_micro", "images", images.ISOLATED_RULE),
                claim("date", "2026-02-12", "header"),
                *extra,
            ),
            item_ids=("p",),
            anchors=("item:p",),
        )

    def spectrum(self, extra=()):
        return partial(
            claims=(*full(), *extra), item_ids=("s",), stem="s", anchors=("item:s",)
        )

    def test_a_typed_point_makes_an_imaging_row_a_point_row(self):
        (row,), _ = merge.merge([self.photo([claim("type", "point", "typed")])], {})
        self.assertEqual(row.kind, "point")
        self.assertEqual(row.cells["type"]["value"], "point")
        self.assertEqual(row.cells["type"]["degree"], "typed")

    def test_a_typed_point_drops_the_technique_of_the_isolated_photo_rule(self):
        photo = self.photo([claim("type", "point", "typed")])
        (row,), _ = merge.merge([photo], {})
        self.assertEqual(row.kind, "point")
        self.assertNotIn("technique", row.cells)

    def test_chemical_imaging_drops_the_technique_of_the_isolated_photo_rule(self):
        photo = self.photo([claim("type", "chemical_imaging", "typed")])
        (row,), _ = merge.merge([photo], {})
        self.assertEqual(row.kind, "imaging")
        self.assertNotIn("technique", row.cells)

    def test_chemical_imaging_keeps_a_technique_nobody_derived(self):
        photo = self.photo(
            [
                claim("type", "chemical_imaging", "typed"),
                claim("technique", "xrf", "typed"),
            ]
        )
        (row,), _ = merge.merge([photo], {})
        self.assertEqual(row.cells["technique"]["value"], "xrf")

    def test_macro_micro_makes_a_spectrum_row_an_imaging_row_with_that_technique(self):
        spectrum = self.spectrum([claim("type", "macro_micro", "typed")])
        spectrum = merge.dataclasses.replace(
            spectrum,
            claims=tuple(c for c in spectrum.claims if c.field != "technique"),
        )
        (row,), _ = merge.merge([spectrum], {})
        self.assertEqual(row.kind, "imaging")
        self.assertEqual(row.cells["technique"]["value"], "macro_micro")

    def test_macro_micro_adds_no_technique_to_a_row_that_has_one_from_its_name(self):
        spectrum = self.spectrum([claim("type", "macro_micro", "typed")])
        (row,), _ = merge.merge([spectrum], {})
        self.assertEqual(row.kind, "imaging")
        self.assertEqual(row.cells["technique"]["value"], "xrf")
        self.assertFalse(row.cells["technique"]["conflict"])

    def test_macro_micro_does_not_override_a_typed_technique(self):
        spectrum = self.spectrum(
            [claim("type", "macro_micro", "typed"), claim("technique", "xrf", "typed")]
        )
        (row,), _ = merge.merge([spectrum], {})
        self.assertEqual(row.cells["technique"]["value"], "xrf")
        self.assertFalse(row.cells["technique"]["conflict"])

    def test_without_a_typed_type_the_row_has_no_type_cell_and_keeps_its_kind(self):
        (row,), _ = merge.merge([self.photo()], {})
        self.assertEqual(row.kind, "imaging")
        self.assertNotIn("type", row.cells)

    def test_an_unknown_typed_type_is_ignored(self):
        (row,), _ = merge.merge([self.photo([claim("type", "x", "typed")])], {})
        self.assertEqual(row.kind, "imaging")
