"""Private preview of a deposited image: built once, served to its owner only."""

import io
import struct
import uuid
import zlib
from unittest import mock

from django.contrib.auth.models import Group, User
from django.utils import timezone
from PIL import Image, ImageOps

from manuspectrum.analysis_batches import previews
from manuspectrum.measurement_files import prepare, staging
from manuspectrum.models import MeasurementItem
from tests.test_analysis_api import ApiCase

CAUSE = "image_unreadable"
FLOAT_CAUSE = "image_float_range"


def encoded(image, fmt, **options):
    out = io.BytesIO()
    image.save(out, fmt, **options)
    return out.getvalue()


def bomb_png(width=40000, height=40000):
    """A PNG whose header declares more pixels than Pillow accepts, with no data."""

    def chunk(kind, body):
        crc = zlib.crc32(kind + body)
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IEND", b"")


def sixteen_bit_tiff(mode="I;16"):
    image = Image.new(mode, (60, 40))
    image.putdata([20000 + x * 4 for x in range(60 * 40)])
    return encoded(image, "TIFF")


def float_tiff(low, high):
    image = Image.new("F", (60, 40))
    image.putdata([low + (high - low) * x / 2399 for x in range(60 * 40)])
    return encoded(image, "TIFF")


class PreviewCase(ApiCase):
    def image_item(self, run, data, name="view.png"):
        item = MeasurementItem(
            run=run,
            origin="upload",
            source_name=name,
            sha256=uuid.uuid4().hex * 2,
            size=len(data),
            nature="image",
            state="prepared",
            outcome="not_measure",
            decision="aside",
            touched_at=timezone.now(),
        )
        item.staged_name = staging.store(run.id, item.id, data, name.split(".")[-1])
        item.save()
        return item

    def preview(self, run, item, size):
        return Image.open(
            io.BytesIO(staging.read(run.id, f"{item.id}-preview-{size}.jpg"))
        )

    def served(self, run, item, **query):
        return self.client.get(self.name("image", run, item_id=item.pk), query)


class BuildTests(PreviewCase):
    def test_a_large_image_gets_both_sizes_without_enlarging(self):
        run = self.make_batch(state="review")
        item = self.image_item(run, encoded(Image.new("RGB", (3000, 2000)), "PNG"))
        small = self.image_item(
            run, encoded(Image.new("RGB", (100, 80)), "PNG"), "small.png"
        )
        self.assertTrue(previews.build(run, item))
        self.assertTrue(previews.build(run, small))
        for size in previews.SIZES:
            image = self.preview(run, item, size)
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(max(image.size), size)
        self.assertEqual(self.preview(run, small, 1024).size, (100, 80))

    def test_a_sixteen_bit_tiff_is_stretched_not_clipped_to_black(self):
        run = self.make_batch(state="review")
        item = self.image_item(run, sixteen_bit_tiff(), "depth.tif")
        self.assertTrue(previews.build(run, item))
        low, high = self.preview(run, item, 256).convert("L").getextrema()
        self.assertGreater(high - low, 100)

    def test_a_big_endian_sixteen_bit_tiff_gets_its_previews(self):
        data = sixteen_bit_tiff("I;16B")
        self.assertEqual(Image.open(io.BytesIO(data)).mode, "I;16B")
        run = self.make_batch(state="review")
        item = self.image_item(run, data, "depth.tif")
        self.assertTrue(previews.build(run, item))
        low, high = self.preview(run, item, 256).convert("L").getextrema()
        self.assertGreater(high - low, 100)

    def test_a_large_image_is_reduced_before_it_is_flattened_and_keeps_its_ratio(self):
        run = self.make_batch(state="review")
        item = self.image_item(
            run, encoded(Image.new("RGB", (6000, 4000), "teal"), "TIFF"), "big.tif"
        )
        with mock.patch.object(previews, "_flat", wraps=previews._flat) as flat:
            self.assertTrue(previews.build(run, item))
        self.assertLessEqual(max(flat.call_args.args[0].size), previews.WORKING * 2)
        self.assertEqual(self.preview(run, item, 1024).size, (1024, 683))
        self.assertEqual(self.preview(run, item, 256).size, (256, 171))

    def test_the_orientation_is_applied_and_no_metadata_is_kept(self):
        exif = Image.Exif()
        exif[0x0112] = 6
        exif[0x010F] = "Camera maker"
        data = encoded(Image.new("RGB", (40, 20)), "JPEG", exif=exif)
        run = self.make_batch(state="review")
        item = self.image_item(run, data, "turned.jpg")
        self.assertTrue(previews.build(run, item))
        image = self.preview(run, item, 256)
        self.assertEqual(image.size, (20, 40))
        self.assertEqual(len(image.getexif()), 0)

    def test_a_big_endian_sixteen_bit_image_over_the_working_size_is_stretched(self):
        image = Image.new("I;16B", (4200, 20))
        image.putdata([20000 + x % 4200 for x in range(4200 * 20)])
        run = self.make_batch(state="review")
        item = self.image_item(run, encoded(image, "TIFF"), "deep.tif")
        self.assertTrue(previews.build(run, item))
        low, high = self.preview(run, item, 1024).convert("L").getextrema()
        self.assertGreater(high - low, 100)

    def test_a_palette_image_over_the_working_size_gets_its_previews(self):
        run = self.make_batch(state="review")
        wide = Image.new("P", (4200, 300), 3)
        wide.putpalette([0, 0, 0, 255, 0, 0, 0, 255, 0, 0, 0, 255] + [9] * 756)
        item = self.image_item(run, encoded(wide, "PNG"), "indexed.png")
        self.assertTrue(previews.build(run, item))
        self.assertEqual(self.preview(run, item, 1024).size, (1024, 73))
        red, green, blue = self.preview(run, item, 1024).getpixel((5, 5))
        self.assertLess(red + green, 12)
        self.assertGreater(blue, 240)

    def test_a_one_bit_image_over_the_working_size_gets_its_previews(self):
        run = self.make_batch(state="review")
        item = self.image_item(
            run, encoded(Image.new("1", (4200, 300), 1), "TIFF"), "bilevel.tif"
        )
        self.assertTrue(previews.build(run, item))
        self.assertEqual(self.preview(run, item, 256).getpixel((5, 5)), (255, 255, 255))

    def test_the_orientation_is_applied_to_the_reduced_image_not_the_full_one(self):
        exif = Image.Exif()
        exif[0x0112] = 6
        run = self.make_batch(state="review")
        item = self.image_item(
            run, encoded(Image.new("RGB", (6000, 400)), "PNG", exif=exif), "turned.png"
        )
        real = ImageOps.exif_transpose
        sizes = []

        def spy(image, *args, **kwargs):
            sizes.append(image.size)
            return real(image, *args, **kwargs)

        with mock.patch.object(ImageOps, "exif_transpose", spy):
            self.assertTrue(previews.build(run, item))
        self.assertEqual(len(sizes), 1)
        self.assertLessEqual(max(sizes[0]), previews.WORKING * 2)
        self.assertEqual(self.preview(run, item, 1024).size, (68, 1024))

    def test_a_float_image_whose_values_leave_zero_to_one_is_refused_with_its_cause(
        self,
    ):
        run = self.make_batch(state="review")
        item = self.image_item(run, float_tiff(0.0, 1.5), "flux.tif")
        self.assertFalse(previews.build(run, item))
        item.refresh_from_db()
        self.assertEqual(item.cause, FLOAT_CAUSE)
        self.assertFalse(list(staging.run_dir(run.id).glob(f"{item.id}-preview-*")))

    def test_a_negative_float_image_is_refused_too(self):
        run = self.make_batch(state="review")
        item = self.image_item(run, float_tiff(-0.5, 0.5), "flux.tif")
        self.assertFalse(previews.build(run, item))
        item.refresh_from_db()
        self.assertEqual(item.cause, FLOAT_CAUSE)

    def test_a_float_image_within_zero_to_one_is_accepted(self):
        run = self.make_batch(state="review")
        item = self.image_item(run, float_tiff(0.0, 1.0), "flux.tif")
        self.assertTrue(previews.build(run, item))
        item.refresh_from_db()
        self.assertEqual(item.cause, "")

    def test_a_transparent_image_is_flattened_on_white(self):
        run = self.make_batch(state="review")
        rgba = self.image_item(
            run, encoded(Image.new("RGBA", (10, 10), (0, 0, 0, 0)), "PNG")
        )
        self.assertTrue(previews.build(run, rgba))
        self.assertEqual(self.preview(run, rgba, 256).getpixel((1, 1)), (255, 255, 255))

    def test_a_decompression_bomb_is_refused_with_the_cause(self):
        run = self.make_batch(state="review")
        item = self.image_item(run, bomb_png())
        self.assertFalse(previews.build(run, item))
        item.refresh_from_db()
        self.assertEqual(item.cause, CAUSE)
        self.assertFalse(list(staging.run_dir(run.id).glob(f"{item.id}-preview-*")))

    def test_an_image_between_one_and_two_times_the_pixel_limit_is_refused(self):
        run = self.make_batch(state="review")
        item = self.image_item(run, encoded(Image.new("RGB", (300, 300)), "PNG"))
        with mock.patch.object(Image, "MAX_IMAGE_PIXELS", 60000):
            self.assertFalse(previews.build(run, item))
        item.refresh_from_db()
        self.assertEqual(item.cause, CAUSE)

    def test_bytes_that_are_not_an_image_are_refused_with_the_cause(self):
        run = self.make_batch(state="review")
        item = self.image_item(run, b"not an image at all")
        self.assertFalse(previews.build(run, item))
        item.refresh_from_db()
        self.assertEqual(item.cause, CAUSE)

    def test_an_item_with_both_sizes_is_not_decoded_again(self):
        run = self.make_batch(state="review")
        item = self.image_item(run, encoded(Image.new("RGB", (50, 50)), "PNG"))
        self.assertTrue(previews.build(run, item))
        staging.store(run.id, item.id, b"garbage", "png")
        self.assertTrue(previews.build(run, item))
        item.refresh_from_db()
        self.assertEqual(item.cause, "")

    def test_the_previews_go_with_the_item(self):
        run = self.make_batch(state="review")
        item = self.image_item(run, encoded(Image.new("RGB", (50, 50)), "PNG"))
        previews.build(run, item)
        staging.remove_item(run.id, item.id)
        self.assertFalse(list(staging.run_dir(run.id).glob(f"{item.id}-*")))

    def test_the_stream_accessor_reads_a_staged_file_without_loading_it(self):
        run = self.make_batch(state="review")
        item = self.image_item(run, b"abc")
        with staging.open_stream(run.id, item.staged_name) as handle:
            self.assertEqual(handle.read(), b"abc")
        with self.assertRaises(ValueError):
            staging.open_stream(run.id, "../x")


class PreparationTests(PreviewCase):
    def test_the_preparation_builds_the_previews_of_the_images_once(self):
        run = self.make_batch(**{"date_start": "2026-02-10", "date_end": "2026-02-12"})
        good = self.image_item(run, encoded(Image.new("RGB", (50, 50)), "PNG"))
        bad = self.image_item(run, bomb_png(), "bomb.png")
        run.state = "preparing"
        run.save(update_fields=["state"])
        while prepare.prepare_run(run):
            pass
        good.refresh_from_db()
        bad.refresh_from_db()
        self.assertEqual(good.cause, "")
        self.assertTrue(
            (staging.run_dir(run.id) / f"{good.id}-preview-256.jpg").exists()
        )
        self.assertEqual(bad.cause, CAUSE)


class RouteTests(PreviewCase):
    def setUp(self):
        super().setUp()
        self.run = self.make_batch(state="review")
        self.item = self.image_item(
            self.run, encoded(Image.new("RGB", (600, 400)), "PNG")
        )
        previews.build(self.run, self.item)

    def test_the_owner_gets_the_jpeg_private_and_not_stored(self):
        for size in (256, 1024):
            answer = self.served(self.run, self.item, w=size)
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(answer["Content-Type"], "image/jpeg")
            self.assertIn("no-store", answer["Cache-Control"])
            self.assertIn("private", answer["Cache-Control"])
            self.assertEqual(
                Image.open(io.BytesIO(answer.content)).size[0], min(600, size)
            )

    def test_other_sizes_are_a_bodyless_404(self):
        for query in ({"w": 512}, {"w": "x"}, {}):
            answer = self.served(self.run, self.item, **query)
            self.assertEqual((answer.status_code, answer.content), (404, b""), query)

    def test_another_user_or_run_or_nature_is_a_bodyless_404(self):
        other = self.make_batch(state="review")
        stranger = User.objects.create_user("preview_img_stranger", password="x")
        stranger.groups.add(Group.objects.get(name="Resource Editor"))
        measure = self.measure(self.run, "X3_f12v.mca")
        staging.store(self.run.id, measure.id, b"x", "preview-256.jpg")
        cases = [(other, self.item), (self.run, measure)]
        for run, item in cases:
            answer = self.served(run, item, w=256)
            self.assertEqual((answer.status_code, answer.content), (404, b""))
        self.client.force_login(stranger)
        answer = self.served(self.run, self.item, w=256)
        self.assertEqual((answer.status_code, answer.content), (404, b""))

    def test_an_unreadable_image_is_a_404(self):
        bad = self.image_item(self.run, bomb_png(), "bomb.png")
        previews.build(self.run, bad)
        answer = self.served(self.run, bad, w=256)
        self.assertEqual((answer.status_code, answer.content), (404, b""))

    def test_a_files_run_is_not_served_here(self):
        files = self.make_run(kind="files", state="review")
        item = self.image_item(files, encoded(Image.new("RGB", (9, 9)), "PNG"))
        previews.build(files, item)
        answer = self.served(files, item, w=256)
        self.assertEqual(answer.status_code, 404)
