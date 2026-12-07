"""Read-only audit of the IIIF manifests, their canvases and the uploaded files.

``collect()`` reads everything the audit needs in ONE ``REPEATABLE READ READ
ONLY`` transaction (``read_only_snapshot``) and returns a ``Facts``; the
``*_rows`` functions turn it into the CSV rows (``manage.py audit_iiif``).
Nothing is written to the database.

Every reference found in a tile is extracted once, by regular expressions run
in PostgreSQL over ``tiles.tiledata`` (node by node) and over
``tiles.provisionaledits`` (as a whole), then joined on equality:

- a uuid, case-folded, equal to a manifest ``globalid``, a canvas uuid (the
  ``fileid`` of its image) or a ``files.fileid``;
- an image file name after ``/iiif/2/``, ``/iiif/3/`` or ``uploadedfiles/``,
  percent-decoded and case-folded, whatever the host;
- an external URL, without scheme, fragment or trailing slash, case-folded
  (the only token compared by URL: external manifests, canvases and images).

``vw_annotations`` is never read. A reference to a manifest (``/manifest/<uuid>``),
a canvas (``/manifest/canvas/<uuid>``) or a local image that does not exist
is *dangling*: when one exists the ``unused`` verdicts cannot be trusted, since
a form the matching does not know may be stored.

Every approximation errs towards ``used``: a name shared by two manifests
marks both, the host of a local reference is ignored, a ``files`` row attached
to a tile is used, and a mention outside ``tiles`` is reported but never makes
a manifest used.
"""

import hashlib
import json
import re
import uuid
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.core.files.storage import default_storage
from django.core.management.base import CommandError
from django.db import connection, transaction

from arches.app.models.models import File, IIIFManifest, Node

from manuspectrum.iiif import sources
from manuspectrum.utils import manifest_registry

SNAPSHOT_SQL = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
LISTED = 10
CHECKSUM_BLOCK = 1 << 20

UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_NOT_URL = r'"[:space:]\\'
_NOT_NAME = r'/?#"\\'
IMAGE_PATTERN = rf"([^{_NOT_URL}]*(?:/iiif/[23]/|uploadedfiles/)[^{_NOT_NAME}]+)"
MANIFEST_PATTERN = rf"([^{_NOT_URL}]*/manifest/({UUID})[^{_NOT_URL}]*)"
MANIFEST_ID_PATTERN = rf"[^{_NOT_URL}]*/manifest/([0-9]+)(?![0-9A-Za-z-])"
CANVAS_PATTERN = rf"([^{_NOT_URL}]*)/manifest/canvas/({UUID})"
URL_PATTERN = rf"(https?://[^{_NOT_URL}<>]+)"
DEFAULT_MANIFEST_PATTERN = r'"defaultManifest"[[:space:]]*:[[:space:]]*"([^"]+)"'
_IMAGE = re.compile(r"^(.*)(?:/iiif/[23]/|uploadedfiles/)([^/?#]+)")
_UUID = re.compile(UUID)
_MANIFEST_PATH = re.compile(rf"/manifest/({UUID})")
_LOCAL_MANIFEST_PATH = re.compile(rf"^(?:/iiif)?/manifest/{UUID}/?$")
_DOCUMENT_MANIFEST = re.compile(r"/iiif/v[23]/manifest/")
_CANVAS_UUID = re.compile(rf"/canvas/({UUID})")

MANIFEST_COLUMNS = (
    "id",
    "globalid",
    "label",
    "kind",
    "public_url",
    "admin_url",
    "canvases",
    "tiles_citing_manifest",
    "tiles_citing_canvases",
    "tiles_citing_images",
    "canvases_cited",
    "resources",
    "nodes",
    "same_label_manifests",
    "status",
    "hint",
    "last_edit_date",
    "last_edit_type",
)
CANVAS_COLUMNS = (
    "manifest_id",
    "position",
    "label",
    "canvas_uuid",
    "file_name",
    "tiles_citing_canvas",
    "tiles_citing_image",
    "file_row_present",
    "file_on_disk",
    "other_canvases_same_image",
)
FILE_COLUMNS = (
    "fileid",
    "path",
    "size",
    "tileid",
    "manifests",
    "tiles_citing",
    "on_disk",
    "status",
)
CHECKSUM_COLUMNS = ("sha256", "same_content")
DANGLING_COLUMNS = ("kind", "reference", "host", "tiles", "resources")
MENTION_COLUMNS = ("table_column", "kind", "value", "rows", "manifests")
EXTERNAL_UNREGISTERED = "external-unregistered"
REPORTS = {
    "manifests": MANIFEST_COLUMNS,
    "canvases": CANVAS_COLUMNS,
    "files": FILE_COLUMNS,
    "dangling": DANGLING_COLUMNS,
    "other_mentions": MENTION_COLUMNS,
}

_TILE_SOURCES = """
    SELECT t.tileid, t.resourceinstanceid AS resourceid, e.key AS node, e.value::text AS txt
    FROM tiles t
    CROSS JOIN LATERAL jsonb_each(
        CASE WHEN jsonb_typeof(t.tiledata) = 'object' THEN t.tiledata ELSE '{}'::jsonb END
    ) e
    UNION ALL
    SELECT t.tileid, t.resourceinstanceid, NULL, t.tiledata::text
    FROM tiles t WHERE jsonb_typeof(t.tiledata) <> 'object'
    UNION ALL
    SELECT t.tileid, t.resourceinstanceid, NULL, t.provisionaledits::text
    FROM tiles t WHERE t.provisionaledits IS NOT NULL
"""
_OTHER_COLUMNS = (
    ("cards", "config"),
    ("cards_x_nodes_x_widgets", "config"),
    ("workflow_history", "componentdata"),
    ("load_staging", "value"),
)


@contextmanager
def read_only_snapshot():
    """One ``REPEATABLE READ READ ONLY`` transaction: every read sees the same data and nothing can be written.

    Opened as the first statement of an outermost transaction and checked
    with ``SHOW``. A nested call (inside a transaction the caller already
    holds, as in a test case) uses the caller's transaction: PostgreSQL cannot
    change its mode.
    """
    nested = connection.in_atomic_block
    with transaction.atomic():
        if not nested:
            with connection.cursor() as cursor:
                cursor.execute(SNAPSHOT_SQL)
                cursor.execute("SHOW transaction_read_only")
                if cursor.fetchone()[0] != "on":
                    raise CommandError("The read-only transaction is not in force.")
        yield


def token_of_url(url):
    """The comparison form of an external URL: no scheme, fragment or trailing slash, case-folded."""
    return re.sub(r"^https?://", "", url.split("#", 1)[0]).rstrip("/").lower()


def parse_image(text):
    """``(prefix, name)`` of a URL or path naming an image after ``/iiif/2|3/`` or ``uploadedfiles/`` (name percent-decoded and case-folded), else None."""
    match = _IMAGE.match(text or "")
    return (match[1], unquote(match[2]).lower().strip()) if match else None


def image_candidates(text):
    """``(prefix, [names])`` of a text naming an image: the whole name, without trailing whitespace, and cut at its first whitespace (a name may hold spaces, and free text may follow it); None when it names none."""
    match = _IMAGE.match(text or "")
    if not match:
        return None
    whole = unquote(match[2]).lower()
    names = []
    for name in (
        whole,
        whole.strip(),
        whole.split(None, 1)[0] if whole.split() else "",
    ):
        if name and name not in names:
            names.append(name)
    return match[1], names


def _label_of(value):
    return manifest_registry.extract_label({"label": value}) or ""


def _dicts(value):
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


@dataclass
class Canvas:
    """One canvas of a manifest: its uuid (the ``fileid`` of its image, local manifests), image file names and URL tokens."""

    position: int
    label: str
    uuid: str | None
    name: str | None
    names: set = field(default_factory=set)
    urls: set = field(default_factory=set)


@dataclass
class Manifest:
    id: int
    globalid: str
    label: str
    local: bool
    urls: set
    canvases: list


_ID_KEYS = ("@id", "id", "service")


def _strings(node):
    """Every ``@id``, ``id`` and ``service`` string under *node*, whatever the nesting (``oa:Choice``, v3 ``Choice`` bodies)."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _ID_KEYS and isinstance(value, str):
                yield value
            elif isinstance(value, (dict, list)):
                yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def _canvas_of(position, canvas):
    raw_id = canvas.get("@id") or canvas.get("id")
    strings = [s for s in _strings(canvas) if s]
    found = _CANVAS_UUID.search(raw_id if isinstance(raw_id, str) else "")
    names = [p[1] for p in map(parse_image, strings) if p]
    return Canvas(
        position=position,
        label=_label_of(canvas.get("label")),
        uuid=found[1].lower() if found else None,
        name=names[0] if names else None,
        names=set(names),
        urls={
            token_of_url(i) for i in strings if i.startswith(("http://", "https://"))
        },
    )


def canvases_of(manifest_json):
    """The ``Canvas`` list of a Presentation 2 or 3 manifest, in order; every id and service string under a canvas is a reference."""
    if not isinstance(manifest_json, dict):
        return []
    canvases = [
        c
        for sequence in _dicts(manifest_json.get("sequences"))
        for c in _dicts(sequence.get("canvases"))
    ] + _dicts(manifest_json.get("items"))
    return [_canvas_of(i, canvas) for i, canvas in enumerate(canvases, 1)]


def _manifest_of(row):
    pk, globalid, label, url, manifest_json = row
    own = (
        [url, *(manifest_json.get("@id", ""), manifest_json.get("id", ""))]
        if (isinstance(manifest_json, dict))
        else [url]
    )
    return Manifest(
        id=pk,
        globalid=str(globalid).lower(),
        label=label or "",
        local=sources.original_url(url) is None,
        urls={
            token_of_url(u)
            for u in own
            if isinstance(u, str) and u.startswith(("http://", "https://"))
        },
        canvases=canvases_of(manifest_json),
    )


@dataclass
class Citations:
    """What the tiles say, keyed by token: ``{("uuid"|"name"|"url", token): {(tile, resource, node)}}``."""

    by_token: dict = field(default_factory=lambda: defaultdict(set))

    def add(self, kind, token, tile, resource, node):
        self.by_token[(kind, token)].add((str(tile), str(resource), node))

    def of(self, kind, tokens):
        found = set()
        for token in tokens:
            found |= self.by_token.get((kind, token), set())
        return found


@dataclass
class Facts:
    manifests: list
    files: list
    citations: Citations
    dangling: dict
    mentions: dict
    last_edit: dict
    resources: dict
    nodes: dict


def trusted_dangling(facts):
    """The dangling references that count for the self-check: every kind but ``EXTERNAL_UNREGISTERED`` (an external manifest nobody registered)."""
    return {k: v for k, v in facts.dangling.items() if k[0] != EXTERNAL_UNREGISTERED}


def _json(value):
    """A ``jsonb`` read through a raw cursor (Django hands it over as text) as a Python value."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _scan(cursor, pattern, condition="TRUE", params=()):
    """``(tile, resource, node, group 1, group 2)`` of every match of *pattern* in the tiles; *condition* may use ``m`` (the match groups)."""
    cursor.execute(
        f"WITH s AS ({_TILE_SOURCES}) "
        "SELECT DISTINCT s.tileid, s.resourceid, s.node, m[1], m[2] "
        "FROM s CROSS JOIN LATERAL regexp_matches(s.txt, %s, 'g') AS m "
        f"WHERE {condition}",
        [pattern, *params],
    )
    return cursor.fetchall()


def _local_hosts():
    hosts = set()
    for value in (
        getattr(settings, "PUBLIC_SERVER_ADDRESS", ""),
        getattr(settings, "CANTALOUPE_HTTP_ENDPOINT", ""),
        getattr(settings, "CANTALOUPE_INTERNAL_ENDPOINT", ""),
    ):
        host = urlsplit(value or "").hostname
        if host:
            hosts.add(host.lower())
    hosts.update(h.lower() for h in getattr(settings, "EXPLORER_LEGACY_HOSTS", ()))
    hosts.update(
        h.lower() for h in getattr(settings, "ALLOWED_HOSTS", ()) if h and h != "*"
    )
    return hosts


def _host_of(prefix):
    return (urlsplit(prefix).hostname or "").lower()


class _Dangling:
    """References to a manifest, canvas or local image that does not exist, by ``(kind, reference)``."""

    def __init__(self):
        self.found = defaultdict(
            lambda: {"host": "", "tiles": set(), "resources": set()}
        )

    def add(self, kind, reference, host, tile, resource):
        entry = self.found[(kind, reference)]
        entry["host"] = entry["host"] or host
        entry["tiles"].add(str(tile))
        entry["resources"].add(str(resource))


def _manifest_node_values(cursor, nodes, known_ids, urls, local_hosts, dangling):
    """Report the values of manifest-datatype nodes (a bare uuid, a local path or URL, an external URL) that name no stored manifest."""
    if not nodes:
        return
    groups = {nodegroup for _node, nodegroup in nodes.values()}
    cursor.execute(
        "SELECT tileid, resourceinstanceid, tiledata, provisionaledits FROM tiles "
        "WHERE nodegroupid = ANY(%s::uuid[])",
        [list(groups)],
    )
    for tile, resource, data, edits in cursor.fetchall():
        data, edits = _json(data), _json(edits)
        values = [data] if isinstance(data, dict) else []
        if isinstance(edits, dict):
            values += [
                e["value"]
                for e in edits.values()
                if isinstance(e, dict) and isinstance(e.get("value"), dict)
            ]
        for value in values:
            for node in nodes:
                text = value.get(node)
                if not isinstance(text, str) or not text.strip():
                    continue
                _check_manifest_value(
                    text.strip(), known_ids, urls, local_hosts, dangling, tile, resource
                )


def is_local_reference(url, local_hosts):
    """Whether *url* names this site: relative, on one of *local_hosts*, or with the path ``/manifest/<uuid>`` or ``/iiif/manifest/<uuid>`` on any host (an old host of this site; the query is ignored). Another host's ``/<lang>/manifest/<uuid>`` is an external manifest."""
    parts = urlsplit(url)
    if not parts.scheme:
        return True
    return (parts.hostname or "").lower() in local_hosts or bool(
        _LOCAL_MANIFEST_PATH.match(parts.path)
    )


def _unknown_manifest(whole, found, local_hosts, dangling, tile, resource):
    """Record a reference to a ``/manifest/<uuid>`` that names no stored manifest: ``manifest`` when it is local (``is_local_reference``), else ``EXTERNAL_UNREGISTERED``."""
    host = _host_of(whole)
    if is_local_reference(whole, local_hosts):
        dangling.add("manifest", found.lower(), host, tile, resource)
    else:
        dangling.add(EXTERNAL_UNREGISTERED, whole, host, tile, resource)


def _check_manifest_value(text, known_ids, urls, local_hosts, dangling, tile, resource):
    if _UUID.fullmatch(text):
        if text.lower() not in known_ids:
            dangling.add("manifest", text.lower(), "", tile, resource)
        return
    absolute = text.startswith(("http://", "https://"))
    if absolute and token_of_url(text) in urls:
        return
    found = _MANIFEST_PATH.search(text)
    if found:
        if found[1].lower() not in known_ids:
            _unknown_manifest(text, found[1], local_hosts, dangling, tile, resource)
    elif absolute:
        dangling.add(EXTERNAL_UNREGISTERED, text, _host_of(text), tile, resource)


def collect():
    """Read the manifests, files, references and mentions in one read-only snapshot and return ``Facts``."""
    with read_only_snapshot(), connection.cursor() as cursor:
        manifests = [
            _manifest_of(row)
            for row in IIIFManifest.objects.order_by("id")
            .values_list("id", "globalid", "label", "url", "manifest")
            .iterator(chunk_size=50)
        ]
        files = list(
            File.objects.order_by("path").values_list("fileid", "path", "tile_id")
        )
        files = [(str(f), str(p), str(t) if t else None) for f, p, t in files]
        citations = Citations()
        dangling = _Dangling()

        manifest_ids = {m.globalid for m in manifests}
        canvas_uuids = {c.uuid for m in manifests for c in m.canvases if c.uuid}
        known_uuids = manifest_ids | canvas_uuids | {f[0].lower() for f in files}
        known_names = {os_name(path) for _f, path, _t in files}
        known_names |= {n for m in manifests for c in m.canvases for n in c.names}
        file_names = {os_name(path) for _f, path, _t in files}
        manifest_urls = {u for m in manifests for u in m.urls}
        urls = manifest_urls | {
            u for m in manifests for c in m.canvases for u in c.urls
        }
        local_hosts = _local_hosts()

        for tile, resource, node, token, _ in _scan(
            cursor, f"({UUID})", "lower(m[1]) = ANY(%s::text[])", [sorted(known_uuids)]
        ):
            citations.add("uuid", token.lower(), tile, resource, node)
        for tile, resource, node, text, _ in _scan(cursor, IMAGE_PATTERN):
            prefix, names = image_candidates(text)
            for name in names:
                citations.add("name", name, tile, resource, node)
            host = _host_of(prefix)
            if (not host or host in local_hosts) and not file_names.intersection(names):
                dangling.add(
                    "image",
                    names[0].strip(),
                    host,
                    tile,
                    resource,
                )
        for tile, resource, node, whole, found in _scan(
            cursor,
            MANIFEST_PATTERN,
            "lower(m[2]) <> ALL(%s::text[])",
            [sorted(manifest_ids)],
        ):
            if not (_DOCUMENT_MANIFEST.search(whole) or token_of_url(whole) in urls):
                _unknown_manifest(whole, found, local_hosts, dangling, tile, resource)
        for tile, resource, node, ident, _ in _scan(
            cursor,
            MANIFEST_ID_PATTERN,
            "m[1] = ANY(%s::text[])",
            [sorted(str(m.id) for m in manifests)],
        ):
            citations.add("id", ident, tile, resource, node)
        for tile, resource, node, prefix, found in _scan(
            cursor,
            CANVAS_PATTERN,
            "lower(m[2]) <> ALL(%s::text[])",
            [sorted(canvas_uuids)],
        ):
            dangling.add("canvas", found.lower(), _host_of(prefix), tile, resource)
        for tile, resource, node, url, _ in _scan(
            cursor,
            URL_PATTERN,
            "lower(regexp_replace(regexp_replace(m[1], '#.*$', ''), "
            "'^https?://|/+$', '', 'g')) = ANY(%s::text[])",
            [sorted(urls)],
        ):
            citations.add("url", token_of_url(url), tile, resource, node)

        _manifest_node_values(
            cursor,
            _nodes_of("manifest"),
            manifest_ids,
            urls,
            local_hosts,
            dangling,
        )
        mentions = _other_mentions(cursor, manifests, known_uuids, known_names, urls)
        last_edit = _last_edits(cursor, manifest_ids | canvas_uuids)
        cited = {t for tiles in citations.by_token.values() for t in tiles}
        resource_ids = {r for _t, r, _n in cited if r}
        resource_ids |= {r for e in dangling.found.values() for r in e["resources"]}
        resources = _resources(cursor, resource_ids)
        node_ids = {n for _t, _r, n in cited if n}
        return Facts(
            manifests=manifests,
            files=files,
            citations=citations,
            dangling={k: v for k, v in dangling.found.items()},
            mentions=mentions,
            last_edit=last_edit,
            resources=resources,
            nodes=_node_names(cursor, node_ids),
        )


def os_name(path):
    """The case-folded file name of a stored path."""
    return unquote(str(path).rsplit("/", 1)[-1]).lower()


def _nodes_of(datatype):
    return {
        str(node): (alias, group)
        for node, alias, group in Node.objects.filter(datatype=datatype).values_list(
            "nodeid", "alias", "nodegroup_id"
        )
    }


def _node_names(cursor, node_ids):
    valid = []
    for node in node_ids:
        try:
            valid.append(str(uuid.UUID(node)))
        except ValueError:
            continue
    cursor.execute(
        "SELECT nodeid::text, alias FROM nodes WHERE nodeid = ANY(%s::uuid[])", [valid]
    )
    return {node: alias or node for node, alias in cursor.fetchall()}


def _resources(cursor, resource_ids):
    cursor.execute(
        "SELECT r.resourceinstanceid::text, r.descriptors, g.name "
        "FROM resource_instances r JOIN graphs g ON g.graphid = r.graphid "
        "WHERE r.resourceinstanceid = ANY(%s::uuid[])",
        [sorted(resource_ids)],
    )
    return {
        rid: (_descriptor_name(_json(descriptors)), _plain(_json(model)))
        for rid, descriptors, model in cursor.fetchall()
    }


def _plain(value):
    if isinstance(value, dict):
        return value.get(settings.LANGUAGE_CODE) or next(iter(value.values()), "") or ""
    return str(value or "")


def _descriptor_name(descriptors):
    if not isinstance(descriptors, dict):
        return ""
    entry = descriptors.get(settings.LANGUAGE_CODE)
    if not isinstance(entry, dict) or not entry.get("name"):
        entry = next(
            (e for e in descriptors.values() if isinstance(e, dict) and e.get("name")),
            {},
        )
    return str(entry.get("name") or "")


def _last_edits(cursor, uuids):
    """``{uuid: (timestamp, edit type)}`` of the latest ``edit_log`` row mentioning each uuid."""
    cursor.execute(
        "SELECT DISTINCT ON (tok) tok, ts, edittype FROM ("
        " SELECT lower(m[1]) AS tok, e.timestamp AS ts, e.edittype"
        " FROM edit_log e CROSS JOIN LATERAL regexp_matches("
        "  concat_ws(' ', e.newvalue::text, e.oldvalue::text,"
        "   e.newprovisionalvalue::text, e.oldprovisionalvalue::text), %s, 'g') AS m"
        " WHERE lower(m[1]) = ANY(%s::text[])) x "
        "ORDER BY tok, ts DESC NULLS LAST",
        [f"({UUID})", sorted(uuids)],
    )
    return {tok: (ts, kind) for tok, ts, kind in cursor.fetchall()}


def _known_image(text, known_names, by_name):
    """``(known file name, manifest ids)`` of an image mention, or ``("", set())`` when it names no known file."""
    found = image_candidates(text)
    for name in found[1] if found else ():
        if name in known_names:
            return name, by_name.get(name, set())
    return "", set()


def _other_mentions(cursor, manifests, known_uuids, known_names, urls):
    """``{(table.column, kind, value): (row count, manifest ids)}`` of the mentions outside ``tiles``.

    *kind* is ``manifest`` (a ``defaultManifest``, a manifest id), ``file id``
    (a uuid of a ``files`` row or of a canvas), ``image`` (a file name) or
    ``url`` (an external URL).
    """
    by_uuid = defaultdict(set)
    by_name = defaultdict(set)
    by_url = defaultdict(set)
    by_id = {m.globalid for m in manifests}
    for m in manifests:
        by_uuid[m.globalid].add(m.id)
        for token in m.urls:
            by_url[token].add(m.id)
        for c in m.canvases:
            if c.uuid:
                by_uuid[c.uuid].add(m.id)
            for name in c.names:
                by_name[name].add(m.id)
            for token in c.urls:
                by_url[token].add(m.id)
    found = defaultdict(lambda: [set(), set()])
    for table, column in _OTHER_COLUMNS:
        label = f"{table}.{column}"
        scans = (
            (
                "manifest",
                DEFAULT_MANIFEST_PATTERN,
                "TRUE",
                [],
                lambda v: (
                    v,
                    {i for u in _UUID.findall(v) for i in by_uuid.get(u.lower(), ())}
                    | by_url.get(token_of_url(v), set()),
                ),
            ),
            (
                None,
                f"({UUID})",
                "lower(m[1]) = ANY(%s::text[])",
                [sorted(known_uuids)],
                lambda v: (v.lower(), by_uuid.get(v.lower(), set())),
            ),
            (
                "image",
                IMAGE_PATTERN,
                "TRUE",
                [],
                lambda v: _known_image(v, known_names, by_name),
            ),
            (
                "url",
                URL_PATTERN,
                "lower(regexp_replace(regexp_replace(m[1], '#.*$', ''), "
                "'^https?://|/+$', '', 'g')) = ANY(%s::text[])",
                [sorted(urls)],
                lambda v: (v, by_url.get(token_of_url(v), set())),
            ),
        )
        for kind, pattern, condition, params, shape in scans:
            cursor.execute(
                f"SELECT DISTINCT {table}.ctid::text, m[1] FROM {table} "
                f"CROSS JOIN LATERAL regexp_matches({column}::text, %s, 'g') AS m "
                f"WHERE {condition}",
                [pattern, *params],
            )
            for row, text in cursor.fetchall():
                value, ids = shape(text)
                if not value or (pattern == IMAGE_PATTERN and value not in known_names):
                    continue
                entry = found[
                    (
                        label,
                        kind or ("manifest" if value in by_id else "file id"),
                        value,
                    )
                ]
                entry[0].add(row)
                entry[1] |= ids
    return {key: (len(rows), ids) for key, (rows, ids) in found.items()}


def _cap(items):
    items = sorted(items)
    more = f" ... and {len(items) - LISTED} more" if len(items) > LISTED else ""
    return items[:LISTED], more


def _cell(items):
    shown, more = _cap(items)
    return " | ".join(shown) + more


def _hash_of(path):
    digest = hashlib.sha256()
    with default_storage.open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHECKSUM_BLOCK), b""):
            digest.update(block)
    return digest.hexdigest()


class Report:
    """The CSV rows of one audit, built from ``Facts`` (disk checks and checksums happen here, after the snapshot)."""

    def __init__(self, facts, checksums=False):
        self.facts = facts
        self._rows = {}
        self.language = settings.LANGUAGE_CODE.split("-")[0]
        self.by_name = defaultdict(list)
        for m in facts.manifests:
            for c in m.canvases:
                for name in c.names:
                    self.by_name[name].append((m.id, c.position))
        self.disk = {f[0]: self._on_disk(f[1]) for f in facts.files}
        self._checksums = self._hashes() if checksums else None

    @staticmethod
    def _on_disk(path):
        """``(present, size)``; ``(None, None)`` when the storage cannot be asked."""
        try:
            if not default_storage.exists(path):
                return False, None
            return True, default_storage.size(path)
        except Exception:  # noqa: BLE001
            return None, None

    def _hashes(self):
        by_size = defaultdict(list)
        for fileid, path, _tile in self.facts.files:
            present, size = self.disk[fileid]
            if present:
                by_size[size].append((fileid, path))
        hashes = {}
        for group in by_size.values():
            if len(group) > 1:
                for fileid, path in group:
                    try:
                        hashes[fileid] = _hash_of(path)
                    except OSError:
                        continue
        return hashes

    def _canvas_tiles(self, canvas):
        c = self.facts.citations
        return c.of("uuid", [canvas.uuid] if canvas.uuid else []) | c.of(
            "url", canvas.urls
        )

    def _image_tiles(self, canvas):
        return self.facts.citations.of("name", canvas.names)

    def _resources_cell(self, tiles):
        known = self.facts.resources
        ids = {r for _t, r, _n in tiles}
        return _cell(
            f"{rid} ({known.get(rid, ('', ''))[0]}; {known.get(rid, ('', ''))[1]})"
            for rid in ids
        )

    def _nodes_cell(self, tiles):
        names = {
            self.facts.nodes.get(n, n) if n else "(provisional edit)"
            for _t, _r, n in tiles
        }
        return _cell(names)

    def manifests(self):
        facts, cites = self.facts, self.facts.citations
        images = {
            m.id: {n for c in m.canvases for n in c.names} for m in facts.manifests
        }
        by_label = defaultdict(list)
        for m in facts.manifests:
            by_label[m.label.strip().casefold()].append(m.id)
        unregistered_hosts = {
            entry["host"]
            for (kind, _ref), entry in facts.dangling.items()
            if kind == EXTERNAL_UNREGISTERED and entry["host"]
        }
        rows = []
        for m in facts.manifests:
            manifest_tiles = (
                cites.of("uuid", [m.globalid])
                | cites.of("url", m.urls)
                | cites.of("id", [str(m.id)])
            )
            canvas_tiles, image_tiles, cited = set(), set(), 0
            for c in m.canvases:
                one, two = self._canvas_tiles(c), self._image_tiles(c)
                canvas_tiles |= one
                image_tiles |= two
                cited += bool(one or two)
            everything = manifest_tiles | canvas_tiles | image_tiles
            if everything:
                status = "used"
            else:
                status = "empty" if not m.canvases else "unused"
            last = [
                facts.last_edit[t]
                for t in [m.globalid, *(c.uuid for c in m.canvases if c.uuid)]
                if t in facts.last_edit and facts.last_edit[t][0]
            ]
            when, kind = max(last, key=lambda r: r[0]) if last else ("", "")
            rows.append(
                {
                    "id": m.id,
                    "globalid": m.globalid,
                    "label": m.label,
                    "kind": "local" if m.local else "external",
                    "public_url": f"/{self.language}/manifest/{m.globalid}",
                    "admin_url": f"/{self.language}/admin/models/iiifmanifest/{m.id}/change/",
                    "canvases": len(m.canvases),
                    "tiles_citing_manifest": len({t[0] for t in manifest_tiles}),
                    "tiles_citing_canvases": len({t[0] for t in canvas_tiles}),
                    "tiles_citing_images": len({t[0] for t in image_tiles}),
                    "canvases_cited": cited,
                    "resources": self._resources_cell(everything),
                    "nodes": self._nodes_cell(everything),
                    "same_label_manifests": _cell(
                        str(i)
                        for i in by_label[m.label.strip().casefold()]
                        if i != m.id
                    ),
                    "status": status,
                    "hint": self._hint(m, images, status, unregistered_hosts),
                    "last_edit_date": when.isoformat() if when else "",
                    "last_edit_type": kind,
                }
            )
        return rows

    def _hint(self, manifest, images, status, unregistered_hosts):
        mine = images[manifest.id]
        hints = []
        if not manifest.local and unregistered_hosts & {
            urlsplit(f"//{u}").hostname for u in manifest.urls
        }:
            hints.append("cited under another URL of its host?")
        if not manifest.canvases:
            hints.append("no canvas")
        if mine:
            others = {i: names for i, names in images.items() if i != manifest.id}
            same = [i for i, names in others.items() if names == mine]
            shared = [i for i, names in others.items() if names & mine]
            if same:
                hints.append("same images as " + ", ".join(f"#{i}" for i in same))
            elif shared:
                hints.append("shares images with " + ", ".join(f"#{i}" for i in shared))
            elif status != "used":
                hints.append("only copy of these images")
        return "; ".join(hints)

    def canvases(self):
        facts = self.facts
        file_names = {os_name(p): f for f, p, _t in facts.files}
        file_ids = {f.lower(): f for f, _p, _t in facts.files}
        rows = []
        for m in facts.manifests:
            if not m.local:
                continue
            for c in m.canvases:
                fileid = file_ids.get(c.uuid or "") or file_names.get(c.name or "")
                present = self.disk[fileid][0] if fileid else None
                rows.append(
                    {
                        "manifest_id": m.id,
                        "position": c.position,
                        "label": c.label,
                        "canvas_uuid": c.uuid or "",
                        "file_name": c.name or "",
                        "tiles_citing_canvas": len(
                            {t[0] for t in self._canvas_tiles(c)}
                        ),
                        "tiles_citing_image": len({t[0] for t in self._image_tiles(c)}),
                        "file_row_present": "yes" if fileid else "no",
                        "file_on_disk": _yes_no(present),
                        "other_canvases_same_image": _cell(
                            f"{i}#{p}"
                            for n in c.names
                            for i, p in self.by_name[n]
                            if (i, p) != (m.id, c.position)
                        ),
                    }
                )
        return rows

    def files(self):
        facts, cites = self.facts, self.facts.citations
        using, using_id = defaultdict(set), defaultdict(set)
        for m in facts.manifests:
            for c in m.canvases:
                for name in c.names:
                    using[name].add(m.id)
                if c.uuid:
                    using_id[c.uuid].add(m.id)
        groups = defaultdict(list)
        for fileid, _p, _t in facts.files:
            if self._checksums and fileid in self._checksums:
                groups[self._checksums[fileid]].append(fileid)
        rows = []
        for fileid, path, tile in facts.files:
            name = os_name(path)
            tiles = {t[0] for t in cites.of("uuid", [fileid.lower()])}
            tiles |= {t[0] for t in cites.of("name", [name])}
            present, size = self.disk[fileid]
            users = using[name] | using_id[fileid.lower()]
            status = "used" if tiles or users or tile else "orphan"
            row = {
                "fileid": fileid,
                "path": path,
                "size": "" if size is None else size,
                "tileid": tile or "",
                "manifests": _cell(str(i) for i in users),
                "tiles_citing": len(tiles),
                "on_disk": _yes_no(present),
                "status": status,
            }
            if self._checksums is not None:
                digest = self._checksums.get(fileid, "")
                row["sha256"] = digest
                row["same_content"] = _cell(
                    f for f in groups.get(digest, []) if f != fileid
                )
            rows.append(row)
        return rows

    def dangling(self):
        known = self.facts.resources
        return [
            {
                "kind": kind,
                "reference": reference,
                "host": entry["host"],
                "tiles": _cell(entry["tiles"]),
                "resources": _cell(
                    f"{r} ({known.get(r, ('', ''))[0]})" for r in entry["resources"]
                ),
            }
            for (kind, reference), entry in sorted(self.facts.dangling.items())
        ]

    def other_mentions(self):
        return [
            {
                "table_column": label,
                "kind": kind,
                "value": value,
                "rows": count,
                "manifests": _cell(str(i) for i in ids),
            }
            for (label, kind, value), (count, ids) in sorted(
                self.facts.mentions.items()
            )
        ]

    def rows(self, name):
        """The rows of report *name*, built once."""
        if name not in self._rows:
            self._rows[name] = getattr(self, name)()
        return self._rows[name]

    def columns(self, name):
        if name == "files" and self._checksums is not None:
            return FILE_COLUMNS + CHECKSUM_COLUMNS
        return REPORTS[name]


def _yes_no(value):
    return "unknown" if value is None else "yes" if value else "no"
