from fractions import Fraction
from statistics import linear_regression
from unittest import mock

from django.test import SimpleTestCase

from manuspectrum.measurement_files.converters import UnreadableFile, amptek_mca
from manuspectrum.measurement_files.converters.csv_writer import check_csv, write_csv
from tests.measurement_fixtures import FIXTURES
from tests.measurement_fixtures import amptek_mca as build

COUNTS = [(i * 7) % 50 for i in range(256)]
REAL = FIXTURES / "padre_meddea" / "asic3_center.mca"


def refused(data):
    try:
        amptek_mca.read(data)
    except UnreadableFile as error:
        return error.code
    raise AssertionError("the file was read")


def facts(data):
    return {f.key: f.value for f in amptek_mca.read(data).facts}


class AmptekCalibrationTests(SimpleTestCase):
    def test_two_points_give_the_exact_line(self):
        reading = amptek_mca.read(build(COUNTS))
        self.assertEqual(reading.series.columns, ("energy_keV", "counts"))
        self.assertEqual(reading.content_preset, "xrf")
        self.assertEqual(reading.format, "amptek_mca")
        gain = (11.0 - 6.0) / 90
        for channel in (0, 1, 120, 210, 63):
            x, y = reading.series.rows[channel]
            self.assertAlmostEqual(x, 6.0 + (channel - 120) * gain, delta=1e-9)
            self.assertEqual(y, COUNTS[channel])

    def test_three_collinear_points_give_that_line(self):
        data = build(COUNTS, points=((100, "5.0"), (200, "10.0"), (400, "20.0")))
        rows = amptek_mca.read(data).series.rows
        for channel in (0, 10, 63):
            self.assertAlmostEqual(rows[channel][0], 0.05 * channel, delta=1e-9)

    def test_three_non_collinear_points_give_the_least_squares_line(self):
        points = [(100, "5.0"), (200, "11.0"), (400, "19.0")]
        pairs = [(Fraction(c), Fraction(e)) for c, e in points]
        n = len(pairs)
        sc = sum(c for c, _ in pairs)
        se = sum(e for _, e in pairs)
        scc = sum(c * c for c, _ in pairs)
        sce = sum(c * e for c, e in pairs)
        gain = (n * sce - sc * se) / (n * scc - sc * sc)
        offset = (se - gain * sc) / n
        rows = amptek_mca.read(build(COUNTS, points=points)).series.rows
        for channel in (0, 1, 33, 63):
            self.assertAlmostEqual(
                rows[channel][0], float(offset + gain * channel), delta=1e-9
            )

    def test_the_label_is_matched_case_insensitively(self):
        for label in ("KEV", " keV ", "kev"):
            with self.subTest(label):
                reading = amptek_mca.read(build(COUNTS, label=label))
                self.assertEqual(reading.series.columns[0], "energy_keV")

    def test_a_label_that_is_not_kev_keeps_channels_and_says_so(self):
        for label in ("eV", "Energy", "", None):
            with self.subTest(label):
                reading = amptek_mca.read(build(COUNTS, label=label))
                self.assertEqual(reading.series.columns, ("channel", "counts"))
                self.assertEqual(reading.content_preset, "xrf_channel")
                self.assertEqual(
                    [w for w in reading.warnings if w != "date_order_unknown"],
                    ["calibration_unit_unknown"],
                )
                self.assertEqual(reading.series.rows[3], (3.0, COUNTS[3]))

    def test_the_default_label_is_taken_as_kev_and_says_so(self):
        stated = amptek_mca.read(build(COUNTS))
        for label in ("Channel", "CHANNEL", " channel "):
            with self.subTest(label):
                reading = amptek_mca.read(build(COUNTS, label=label))
                self.assertEqual(reading.series, stated.series)
                self.assertEqual(reading.content_preset, "xrf")
                self.assertEqual(
                    reading.warnings,
                    ("date_order_unknown", "calibration_unit_assumed"),
                )
                fact = next(f for f in reading.facts if f.key == "calibration")
                self.assertIsNone(fact.unit)

    def test_the_default_label_is_taken_as_kev_only_within_the_xrf_range(self):
        kept = ((0, "0"), (200, "100"))
        self.assertEqual(
            amptek_mca.read(build(COUNTS, label="Channel", points=kept)).series.columns[
                0
            ],
            "energy_keV",
        )
        cases = {
            "above 100": ((0, "0"), (200, "100.01")),
            "in eV": ((120, "6000"), (210, "11000")),
            "negative": ((1, "-0.1"), (210, "11.0")),
            "channels": ((10, "10"), (90, "90")),
            "falling": ((120, "11.0"), (210, "6.0")),
            "flat": ((120, "6.0"), (210, "6.0")),
            "overflowing": ((0, "0"), ("1e200", "5.0")),
        }
        for name, points in cases.items():
            with self.subTest(name):
                reading = amptek_mca.read(build(COUNTS, label="Channel", points=points))
                self.assertEqual(reading.series.columns, ("channel", "counts"))
                self.assertEqual(reading.content_preset, "xrf_channel")
                self.assertIn("calibration_unit_unknown", reading.warnings)
                self.assertNotIn("calibration_unit_assumed", reading.warnings)

    def test_fewer_than_two_usable_points_is_no_calibration(self):
        cases = {
            "one point": build(COUNTS, points=((120, "6.0"),)),
            "same channel": build(COUNTS, points=((120, "6.0"), (120, "7.0"))),
            "identical twice": build(COUNTS, points=((120, "6.0"), (120, "6.0"))),
            "no block": build(COUNTS, points=None),
            "empty block": build(COUNTS, points=()),
        }
        for name, data in cases.items():
            with self.subTest(name):
                reading = amptek_mca.read(data)
                self.assertEqual(reading.series.columns, ("channel", "counts"))
                self.assertIn("no_calibration", reading.warnings)
                self.assertNotIn("calibration_unit_unknown", reading.warnings)

    def test_a_repeated_identical_point_counts_once(self):
        once = amptek_mca.read(build(COUNTS, points=((120, "6.0"), (210, "11.0"))))
        twice = amptek_mca.read(
            build(COUNTS, points=((120, "6.0"), (210, "11.0"), (120, "6.0")))
        )
        self.assertEqual(once.series, twice.series)
        self.assertEqual(
            {f.key: f.value for f in twice.facts}["calibration"], "120 6.0; 210 11.0"
        )

    def test_a_decimal_comma_is_accepted(self):
        reading = amptek_mca.read(build(COUNTS, points=((120, "6,0"), (210, "11,0"))))
        self.assertAlmostEqual(reading.series.rows[120][0], 6.0, delta=1e-9)

    def test_decreasing_or_flat_energies_are_malformed(self):
        for points in (
            ((120, "11.0"), (210, "6.0")),
            ((120, "6.0"), (210, "6.0")),
        ):
            with self.subTest(points):
                self.assertEqual(refused(build(COUNTS, points=points)), "malformed")

    def test_a_bad_calibration_line_is_malformed(self):
        for line in ("120", "120 6.0 7.0", "120 six", "120 nan", "120 inf", "1_0 6.0"):
            with self.subTest(line):
                data = build(COUNTS).replace(b"120 6.0", line.encode())
                self.assertEqual(refused(data), "malformed")

    def test_a_number_beyond_the_float_range_is_malformed(self):
        data = build(COUNTS, points=((1, "1e999"), (2, "2")))
        self.assertEqual(refused(data), "malformed")

    def test_a_fit_that_overflows_is_malformed(self):
        data = build(COUNTS, points=((0, "0"), ("1e200", "5.0")))
        with mock.patch.object(amptek_mca, "_fit", wraps=amptek_mca._fit) as fit:
            self.assertEqual(refused(data), "malformed")
        fit.assert_called_once()

    def test_a_number_over_32_characters_is_malformed(self):
        data = build(COUNTS, points=((120, "6." + "0" * 40), (210, "11.0")))
        self.assertEqual(refused(data), "malformed")
        data = build(COUNTS, points=((120, "6." + "0" * 29), (210, "11.0")))
        self.assertEqual(len(amptek_mca.read(data).series.rows), len(COUNTS))

    def test_a_file_repeating_one_point_is_read_at_once(self):
        points = [(120, "6.0"), (210, "11.0")] + [(120, "6.0")] * 40000
        self.assertEqual(
            amptek_mca.read(build(COUNTS, points=points)),
            amptek_mca.read(build(COUNTS)),
        )


class AmptekEncodingTests(SimpleTestCase):
    def test_crlf_reads_like_lf(self):
        self.assertEqual(
            amptek_mca.read(build(COUNTS, crlf=True)), amptek_mca.read(build(COUNTS))
        )

    def test_non_ascii_bytes_outside_the_spectrum_are_fine(self):
        data = build(COUNTS)
        self.assertIn(b"\xb0", data)
        self.assertEqual(amptek_mca.read(data).series.rows[2][1], COUNTS[2])

    def test_a_utf8_bom_is_skipped(self):
        plain = build(COUNTS, status=False)
        self.assertEqual(
            amptek_mca.read(b"\xef\xbb\xbf" + plain), amptek_mca.read(plain)
        )
        mixed = b"\xef\xbb\xbf" + build(COUNTS)
        self.assertEqual(amptek_mca.read(mixed), amptek_mca.read(build(COUNTS)))

    def test_non_ascii_digits_are_refused_behind_a_bom_too(self):
        for text in ("٣", "３"):
            with self.subTest(text):
                data = build([1, 2, 3], status=False).replace(
                    b"\n2\n", f"\n{text}\n".encode("utf-8")
                )
                self.assertEqual(refused(b"\xef\xbb\xbf" + data), "malformed")

    def test_blank_lines_in_the_data_are_skipped(self):
        data = build([1, 2, 3]).replace(b"\n1\n2\n3\n", b"\n1\n\n  2  \n \n3\n\n")
        self.assertEqual(
            [r[1] for r in amptek_mca.read(data).series.rows], [1.0, 2.0, 3.0]
        )

    def test_sniff_needs_the_marker_first_in_the_head(self):
        self.assertTrue(amptek_mca.sniff(b"<<PMCA SPECTRUM>>\n"))
        self.assertTrue(amptek_mca.sniff(b"\xef\xbb\xbf\n  <<PMCA SPECTRUM>>\n"))
        self.assertFalse(amptek_mca.sniff(b"junk\n<<PMCA SPECTRUM>>\n"))
        self.assertFalse(amptek_mca.sniff(b"# <<PMCA SPECTRUM>>\n1\t2\n"))
        self.assertFalse(amptek_mca.sniff(b"<<PMCA>>\n1\n2\n"))
        self.assertFalse(amptek_mca.sniff(b""))


class AmptekRefusalTests(SimpleTestCase):
    def test_no_end_marker_is_truncated(self):
        self.assertEqual(refused(build(COUNTS, end=False)), "truncated")

    def test_no_data_marker_is_malformed(self):
        self.assertEqual(refused(build(COUNTS, data_marker=False)), "malformed")

    def test_the_marker_must_come_first(self):
        self.assertEqual(refused(b"TAG - x\n" + build(COUNTS)), "malformed")
        self.assertEqual(refused(b""), "malformed")
        self.assertEqual(refused(b"\n\n"), "malformed")

    def test_blank_lines_before_the_marker_are_fine(self):
        self.assertEqual(len(amptek_mca.read(b"\n\n" + build(COUNTS)).series.rows), 256)

    def test_a_count_that_is_not_a_non_negative_integer_is_malformed(self):
        for name, text in {
            "negative": "-3",
            "decimal": "2.5",
            "text": "abc",
            "exponent": "1e3",
            "plus": "+3",
            "underscore": "1_0",
            "arabic-indic": "٣",
            "fullwidth": "３",
            "two fields": "1 2",
        }.items():
            with self.subTest(name):
                data = build([1, 2, 3]).replace(b"\n2\n", f"\n{text}\n".encode("utf-8"))
                self.assertEqual(refused(data), "malformed")

    def test_empty_data_is_malformed(self):
        self.assertEqual(refused(build([])), "malformed")
        self.assertEqual(refused(build([], end=False)), "truncated")

    def test_more_values_than_the_channel_limit_are_too_large(self):
        with mock.patch.object(amptek_mca, "MAX_CHANNELS", 5):
            self.assertEqual(refused(build(list(range(20)))), "too_large")
            self.assertEqual(len(amptek_mca.read(build(range(5))).series.rows), 5)

    def test_a_zero_count_and_surrounding_blanks_are_fine(self):
        rows = amptek_mca.read(build([0, 5, 0])).series.rows
        self.assertEqual([r[1] for r in rows], [0.0, 5.0, 0.0])


class AmptekSectionTests(SimpleTestCase):
    def test_a_second_data_block_is_never_read(self):
        data = build([1, 2, 3]) + b"<<DATA>>\n7\n8\n9\n<<END>>\n"
        self.assertEqual(
            [r[1] for r in amptek_mca.read(data).series.rows], [1.0, 2.0, 3.0]
        )

    def test_a_calibration_block_after_the_data_is_never_read(self):
        data = build([1, 2, 3], points=None) + b"<<CALIBRATION>>\nLABEL - keV\n"
        data += b"1 1.0\n2 2.0\n"
        reading = amptek_mca.read(data)
        self.assertEqual(reading.series.columns, ("channel", "counts"))
        self.assertIn("no_calibration", reading.warnings)

    def test_nothing_is_read_after_the_status_block_ends(self):
        base = build([1, 2, 3], status=False)
        tail = b"<<DPP STATUS>>\nFirmware: 1\n<<DPP STATUS END>>\n"
        tail += b"Device Type: ZZ\nSerial Number: 123\n"
        tail += b"<<DPP STATUS>>\nDevice Type: YY\nSerial Number: 456\n"
        tail += b"<<DPP STATUS END>>\nSerial Number: 789\n"
        got = facts(base + tail)
        self.assertNotIn("instrument", got)
        self.assertNotIn("serial_number", got)

    def test_a_header_key_is_read_last_wins_and_a_status_key_first_wins(self):
        data = build(
            [1, 2, 3],
            description="x\nSERIAL_NUMBER - 11\nSTART_TIME - 01/01/2000 00:00:00",
            status=False,
            serial="22",
        )
        got = facts(data)
        self.assertEqual(got["serial_number"], "22")
        self.assertEqual(got["acquired_at"], "11/11/2031 11:11:11")
        data = build([1, 2, 3], status_extra="Device Type: ZZ")
        self.assertEqual(facts(data)["instrument"], "PX5")


class AmptekBoundsTests(SimpleTestCase):
    def test_the_number_of_calibration_points_is_bounded(self):
        points = [(i, f"{i / 10}") for i in range(amptek_mca.MAX_POINTS + 1)]
        self.assertEqual(
            len(amptek_mca.read(build(COUNTS, points=points[:-1])).series.rows),
            len(COUNTS),
        )
        self.assertEqual(refused(build(COUNTS, points=points)), "unsupported_variant")

    def test_a_count_with_too_many_digits_is_malformed(self):
        for digits in (16, 400, 5000):
            with self.subTest(digits=digits):
                self.assertEqual(refused(build([1, "9" * digits, 2])), "malformed")

    def test_calibration_numbers_that_overflow_are_malformed(self):
        for points in (
            ((0, "0"), ("1e200", "5.0")),
            ((0, "0"), ("1e-200", "5.0")),
            ((0, "1e308"), (10, "1e308"), (20, "1.7e308")),
        ):
            with self.subTest(points=points):
                self.assertEqual(refused(build(COUNTS, points=points)), "malformed")


class AmptekFactsTests(SimpleTestCase):
    def test_the_allow_list_is_exact_and_ordered(self):
        reading = amptek_mca.read(build(COUNTS))
        self.assertEqual(
            [f.key for f in reading.facts],
            [
                "acquired_at",
                "serial_number",
                "instrument",
                "live_time",
                "real_time",
                "channels",
                "calibration",
            ],
        )
        got = {f.key: f.value for f in reading.facts}
        self.assertEqual(got["acquired_at"], "11/11/2031 11:11:11")
        self.assertEqual(got["serial_number"], "4242")
        self.assertEqual(got["instrument"], "PX5")
        self.assertEqual(got["live_time"], "100.000000")
        self.assertEqual(got["real_time"], "102.250000")
        self.assertEqual(got["channels"], "256")
        self.assertEqual(got["calibration"], "120 6.0; 210 11.0")
        self.assertEqual(
            [(f.key, f.unit) for f in reading.facts if f.unit], [("calibration", "keV")]
        )
        self.assertEqual(reading.warnings, ("date_order_unknown",))

    def test_tag_and_description_are_never_read(self):
        data = build(
            COUNTS,
            tag="secret tag - SERIAL_NUMBER - ZZ99",
            description="Jane Doe START_TIME - 01/01/2000 00:00:00",
        )
        text = repr(amptek_mca.read(data))
        for word in ("secret", "Jane", "ZZ99", "2000"):
            self.assertNotIn(word, text)

    def test_a_multi_line_description_reaches_no_fact(self):
        data = build(
            COUNTS,
            description="Jane Doe\nSERIAL_NUMBER - Jane Doe\nSTART_TIME - 1/1/2000 0:0:0"
            "\nLIVE_TIME - 5\nREAL_TIME - 6",
            serial="",
            start="",
            live="",
            real="",
            status=False,
        )
        got = facts(data)
        self.assertEqual(set(got), {"channels", "calibration"})

    def test_a_textual_date_is_not_a_fact(self):
        reading = amptek_mca.read(build(COUNTS, start="seen by Jane Doe"))
        self.assertNotIn("acquired_at", {f.key for f in reading.facts})
        self.assertNotIn("date_order_unknown", reading.warnings)

    def test_a_serial_is_one_to_ten_ascii_digits(self):
        for serial, kept in (
            ("1", True),
            ("0123456789", True),
            ("01234567890", False),
            ("AB12", False),
            ("12 3", False),
            ("0", False),
        ):
            with self.subTest(serial):
                for kwargs in (
                    {"status_serial": serial, "serial": "0"},
                    {"status_serial": "0", "serial": serial},
                    {"status_serial": "", "serial": serial, "status": False},
                ):
                    got = facts(build(COUNTS, **kwargs))
                    self.assertEqual(got.get("serial_number") == serial, kept)

    def test_the_serial_of_the_status_comes_before_the_header(self):
        self.assertEqual(
            facts(build(COUNTS, serial="9", status_serial="5"))["serial_number"], "5"
        )
        self.assertEqual(
            facts(build(COUNTS, serial="9", status=False))["serial_number"], "9"
        )

    def test_a_zero_or_malformed_serial_is_skipped(self):
        self.assertNotIn(
            "serial_number", facts(build(COUNTS, serial="0", status_serial="0"))
        )
        self.assertEqual(
            facts(build(COUNTS, serial="8", status_serial="0"))["serial_number"], "8"
        )
        self.assertNotIn(
            "serial_number", facts(build(COUNTS, serial="a;b", status_serial="=1+1"))
        )

    def test_blank_or_malformed_values_are_skipped(self):
        got = facts(
            build(
                COUNTS,
                start="",
                live="",
                real="soon",
                status_real="soon",
                device="=CMD()",
                serial="",
                status_serial="",
            )
        )
        self.assertEqual(set(got), {"channels", "calibration"})
        self.assertNotIn(
            "date_order_unknown", amptek_mca.read(build(COUNTS, start="")).warnings
        )

    def test_the_real_time_is_the_status_one_when_there_is_a_status_block(self):
        got = facts(build(COUNTS, real="9", status_real="7.5"))
        self.assertEqual(got["real_time"], "7.5")
        self.assertNotIn("real_time", facts(build(COUNTS, real="9", status_real="")))
        self.assertNotIn("real_time", facts(build(COUNTS, real="9", status_real=None)))
        self.assertEqual(facts(build(COUNTS, real="9", status=False))["real_time"], "9")

    def test_the_live_time_is_left_out_when_zero_or_the_dead_time_is_blank(self):
        self.assertEqual(facts(build(COUNTS, live="80.5"))["live_time"], "80.5")
        for kwargs in (
            {"live": "0"},
            {"live": "0.000000"},
            {"live": "80.5", "status_dead": ""},
        ):
            with self.subTest(kwargs):
                self.assertNotIn("live_time", facts(build(COUNTS, **kwargs)))
        self.assertEqual(
            facts(build(COUNTS, live="80.5", status=False))["live_time"], "80.5"
        )

    def test_a_time_over_32_characters_is_left_out(self):
        got = facts(build(COUNTS, live="1." + "0" * 40, status_real="1." + "0" * 40))
        self.assertNotIn("live_time", got)
        self.assertNotIn("real_time", got)

    def test_the_calibration_unit_follows_the_axis(self):
        reading = amptek_mca.read(build(COUNTS))
        self.assertEqual(
            [f.unit for f in reading.facts if f.key == "calibration"], ["keV"]
        )
        reading = amptek_mca.read(build(COUNTS, label="Channel"))
        calibration = [f for f in reading.facts if f.key == "calibration"]
        self.assertEqual(
            [(f.value, f.unit) for f in calibration], [("120 6.0; 210 11.0", None)]
        )
        reading = amptek_mca.read(build(COUNTS, points=((120, "6.0"),)))
        self.assertNotIn("calibration", {f.key for f in reading.facts})

    def test_a_non_finite_time_is_skipped(self):
        got = facts(build(COUNTS, live="nan", real="inf", status_real="inf"))
        self.assertNotIn("live_time", got)
        self.assertNotIn("real_time", got)

    def test_the_instrument_has_a_bounded_ascii_shape(self):
        self.assertEqual(
            facts(build(COUNTS, device="DP5 Rev_1-b"))["instrument"], "DP5 Rev_1-b"
        )
        self.assertNotIn("instrument", facts(build(COUNTS, device="x" * 33)))
        self.assertNotIn("instrument", facts(build(COUNTS, device="\xe9cran")))

    def test_the_other_status_lines_are_never_read(self):
        data = build(COUNTS, status_extra="Operator: Jane Doe")
        self.assertNotIn("Jane", repr(amptek_mca.read(data)))

    def test_the_blanks_inside_a_point_collapse(self):
        data = build(COUNTS, points=((120, "6.0"), (210, "11.0"))).replace(
            b"120 6.0", b"120 \t  6.0"
        )
        self.assertEqual(facts(data)["calibration"], "120 6.0; 210 11.0")


class AmptekPublishedValuesTests(SimpleTestCase):
    def test_a_live_time_longer_than_the_real_time_is_left_out(self):
        for live, kept in (("330.569220", False), ("330.175000", True)):
            with self.subTest(live):
                got = facts(
                    build(
                        COUNTS, live=live, status_real="330.175000", status_dead="0.09%"
                    )
                )
                self.assertEqual("live_time" in got, kept)
                self.assertEqual(got["real_time"], "330.175000")

    def test_a_time_that_is_not_positive_is_left_out(self):
        for value in ("0.000000", "-5", "1e999"):
            with self.subTest(value):
                self.assertNotIn("live_time", facts(build(COUNTS, live=value)))
                self.assertNotIn("real_time", facts(build(COUNTS, status_real=value)))
                self.assertNotIn(
                    "real_time", facts(build(COUNTS, real=value, status=False))
                )

    def test_a_serial_of_zeros_gives_way_to_the_header(self):
        got = facts(build(COUNTS, status_serial="0000", serial="77"))
        self.assertEqual(got["serial_number"], "77")
        self.assertNotIn(
            "serial_number", facts(build(COUNTS, status_serial="00", serial="000"))
        )

    def test_the_serial_digits_are_ascii_behind_a_bom_too(self):
        data = build(COUNTS, status=False, serial="5").replace(
            b"SERIAL_NUMBER - 5", "SERIAL_NUMBER - \u0663".encode()
        )
        self.assertNotIn("serial_number", facts(b"\xef\xbb\xbf" + data))

    def test_keys_of_a_multi_line_description_are_dropped_when_the_header_lacks_them(
        self,
    ):
        data = (
            build(COUNTS, status=False)
            .replace(b"SERIAL_NUMBER - 0\n", b"")
            .replace(b"START_TIME - 11/11/2031 11:11:11\n", b"")
            .replace(
                b"DESCRIPTION - ",
                b"DESCRIPTION - x\nSERIAL_NUMBER - 987654\nSTART_TIME - 01/01/2000 00:00:00",
            )
        )
        got = facts(data)
        self.assertNotIn("serial_number", got)
        self.assertNotIn("acquired_at", got)

    def test_a_number_holds_at_most_32_characters(self):
        for length, kept in ((32, True), (33, False)):
            with self.subTest(length):
                value = "1." + "0" * (length - 2)
                got = facts(build(COUNTS, live=value, status=False))
                self.assertEqual("live_time" in got, kept)


class AmptekCsvTests(SimpleTestCase):
    def test_the_series_passes_the_csv_contract(self):
        for data in (build(COUNTS), build(COUNTS, label="Channel")):
            reading = amptek_mca.read(data)
            self.assertEqual(check_csv(write_csv(reading.series)), ())


class AmptekRealFileTests(SimpleTestCase):
    def test_a_padre_file_is_taken_as_kev(self):
        data = REAL.read_bytes()
        self.assertIn(b"\n", data)
        self.assertNotIn(b"\r", data)
        reading = amptek_mca.read(data)
        self.assertEqual(len(reading.series.rows), 2048)
        self.assertEqual(reading.series.columns, ("energy_keV", "counts"))
        self.assertIn("calibration_unit_assumed", reading.warnings)
        points = [(904.04, 9.7), (1074.76, 11.5), (1251.55, 13.4)]
        gain, offset = linear_regression(*zip(*points))
        for channel, (x, _) in enumerate(reading.series.rows):
            self.assertAlmostEqual(x, offset + gain * channel, delta=1e-9)
        lines = data.decode("ascii").split("\n")
        start = lines.index("<<DATA>>") + 1
        stop = lines.index("<<END>>")
        total = 0
        for line in lines[start:stop]:
            total += int(line)
        self.assertEqual(stop - start, 2048)
        self.assertEqual(sum(r[1] for r in reading.series.rows), total)
        got = {f.key: f.value for f in reading.facts}
        self.assertEqual(got["instrument"], "PX5")
        self.assertEqual(got["serial_number"], "2524")
        self.assertEqual(got["acquired_at"], "12/18/2024 11:30:50")
        self.assertEqual(got["real_time"], "2761.689000")
        self.assertNotIn("live_time", got)
        calibration = [f for f in reading.facts if f.key == "calibration"]
        self.assertEqual(
            [(f.value, f.unit) for f in calibration],
            [("904.04 9.7; 1074.76 11.5; 1251.55 13.4", None)],
        )
        self.assertEqual(check_csv(write_csv(reading.series)), ())
