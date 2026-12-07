"""Re-run the XY configuration trigger over measurement files already stored.

The ``ms_xy_stamp_file_config`` trigger fires on every write, so a file saved
after it was installed is already configured. What it cannot reach is stock
written before it, or before a technique was added to ``TECHNIQUE_PRESETS``.
Touching those rows is enough: the trigger applies its usual rule, and never
touches an entry a curator has configured or cleared.

Then the refinement of ``utils.xy_config_refinement`` runs over the same
tiles: an ``auto`` entry whose file holds a reflectance already computed moves
to the "already computed" twin of its configuration. The report names the
resource and the file of each switch, and of every entry, ``auto`` or
``manual``, whose configuration names a reference column its file does not hold.

Dry-run by default; pass ``--apply`` to keep the changes.
"""

from django.core.cache import cache

from django.core.management.base import BaseCommand
from django.db import connection, transaction

from arches.app.models.models import TileModel

from manuspectrum.constants.xy_presets import (
    CONFIG_SOURCE_AUTO,
    CONFIG_SOURCE_KEY,
    DATA_FILE_NODE_ID,
    DATA_FILE_NODEGROUP_ID,
)
from manuspectrum.utils.xy_config_refinement import mismatched_entries, refine_entries
from manuspectrum.views.spectrum_preview import file_record_key

COUNT_AUTO_ENTRIES = """
    SELECT count(*)
    FROM tiles, jsonb_array_elements(tiledata -> %(node)s) AS entry
    WHERE nodegroupid = %(nodegroup)s::uuid
      AND jsonb_typeof(tiledata -> %(node)s) = 'array'
      AND entry ->> %(source_key)s = %(auto)s
"""

TOUCH_FILE_TILES = """
    UPDATE tiles SET tiledata = tiledata
    WHERE nodegroupid = %(nodegroup)s::uuid
"""


class Command(BaseCommand):
    help = (
        "Apply the technique-derived XY viewer configuration to measurement "
        "files already in store (dry-run by default, pass --apply to write)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Keep the changes (default is a dry-run report).",
        )
        parser.add_argument(
            "--resource",
            dest="resource_id",
            help="Restrict to a single Analysis resource instance id.",
        )

    def handle(self, *args, **options):
        params = {
            "node": DATA_FILE_NODE_ID,
            "nodegroup": DATA_FILE_NODEGROUP_ID,
            "source_key": CONFIG_SOURCE_KEY,
            "auto": CONFIG_SOURCE_AUTO,
        }
        scope = ""
        if options["resource_id"]:
            params["resource"] = options["resource_id"]
            scope = " AND resourceinstanceid = %(resource)s::uuid"

        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(COUNT_AUTO_ENTRIES + scope, params)
            (before,) = cursor.fetchone()
            cursor.execute(TOUCH_FILE_TILES + scope, params)
            tiles = cursor.rowcount
            cursor.execute(COUNT_AUTO_ENTRIES + scope, params)
            (after,) = cursor.fetchone()
            switched, mismatches = self.refine_tiles(options["resource_id"])
            if not options["apply"]:
                transaction.set_rollback(True)

        changed = after - before
        summary = f"{changed} file(s) configured, {tiles} tile(s) touched"
        if options["apply"]:
            self.stdout.write(self.style.SUCCESS(summary))
            if changed or switched:
                self.stdout.write(
                    "Reindex the Analysis model so the changes reach search:\n"
                    "  python manage.py es index_resources"
                )
        else:
            self.stdout.write(self.style.WARNING(summary + " (dry run)"))
        self.report_refinement(switched, mismatches, options["apply"])
        if not options["apply"]:
            self.stdout.write("Pass --apply to write.")

    def refine_tiles(self, resource_id):
        """Refine every file-list tile, one at a time; ``(switched, mismatches)``.

        ``switched`` holds ``(resource id, file name)`` of each entry moved to
        its twin. Writes only the tiles that changed. The caller's transaction
        decides whether the writes stay; the preview memos are dropped on commit.
        """
        tiles = TileModel.objects.filter(nodegroup_id=DATA_FILE_NODEGROUP_ID)
        if resource_id:
            tiles = tiles.filter(resourceinstance_id=resource_id)
        configs = {}
        moved = []
        mismatches = []
        for tile in tiles.only("tileid", "resourceinstance_id", "data").iterator():
            entries = (tile.data or {}).get(DATA_FILE_NODE_ID)
            if not isinstance(entries, list):
                continue
            refined, switched = refine_entries(entries, tile.pk)
            if switched:
                TileModel.objects.filter(pk=tile.pk).update(
                    data={**tile.data, DATA_FILE_NODE_ID: refined}
                )
                moved.extend(
                    (str(tile.resourceinstance_id), item.get("name") or "")
                    for item in refined
                    if isinstance(item, dict) and str(item.get("file_id")) in switched
                )
                keys = [file_record_key(file_id) for file_id in switched]
                transaction.on_commit(lambda keys=keys: cache.delete_many(keys))
            for entry, name in mismatched_entries(refined, tile.pk, configs=configs):
                mismatches.append(
                    (
                        str(tile.resourceinstance_id),
                        entry.get("name") or "",
                        name,
                        entry.get(CONFIG_SOURCE_KEY) or "",
                    )
                )
        return moved, mismatches

    def report_refinement(self, switched, mismatches, applied):
        outcome = "switched" if applied else "would switch"
        self.stdout.write(
            f"{len(switched)} file(s) {outcome} to the already-computed "
            "configuration" + (" (resource, file):" if switched else "")
        )
        for resource, name in switched:
            self.stdout.write(f"  {resource}  {name}")
        if mismatches:
            self.stdout.write(
                f"{len(mismatches)} file(s) hold a configuration that names a "
                "reference column they do not have "
                "(resource, file, configuration, source):"
            )
            for resource, name, config_name, source in mismatches:
                self.stdout.write(f"  {resource}  {name}  {config_name}  {source}")
