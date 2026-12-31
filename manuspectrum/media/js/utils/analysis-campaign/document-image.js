/**
 * The Document's photos of step 1: what is accepted, the names and order the
 * views get, the packets, the credit and the sequence that makes the manifest
 * through Arches' Image Service Manager route (`arches.urls.manifest_manager`)
 * and attaches it through `documentManifest` of the campaign's client.
 *
 * The view's label is the file name without its extension, and the route
 * appends views in the order received, so the browser renames the files and
 * sends them one request at a time, in order: create (first packet), credit
 * (the route ignores `manifest_attribution` at creation), attach to the
 * Document, then the remaining packets. Every image is public as soon as it is
 * sent.
 */
import { t, tv } from "../i18n";
import { campaignErrorText } from "./messages";
import { plural } from "../measurement-files/messages";
import { imageMaxBytes } from "../measurement-files/reference";
import { byteProgress } from "../measurement-files/upload-progress";

const KIB = 1024;
const MIB = KIB * KIB;

/** The extensions the route accepts; it ignores every other file in silence. */
export const ACCEPTED_EXTENSIONS = [".jpg", ".jpeg", ".tif", ".tiff", ".png"];
const FORM_BYTES = 256 * KIB;

/** What one request may carry: the image limit the server states less the form's own bytes. */
export const requestBytes = () => imageMaxBytes() - FORM_BYTES;

/** The image limit in whole megabytes, as the pages say it. */
export const imageMegabytes = () => Math.floor(imageMaxBytes() / MIB);
/** Packets are filled up to `packetBytes()`, never above this size. */
export const PACKET_BYTES = 50 * MIB;

/** What a packet may hold: `PACKET_BYTES`, less when a request carries less; an image above it travels alone. */
export const packetBytes = () => Math.min(PACKET_BYTES, requestBytes());
const NAME_MAX = 120;
const CREDIT_MAX = 500;

let counter = 0;

const extensionOf = (name) => {
    const at = String(name).lastIndexOf(".");
    return at > 0 ? String(name).slice(at).toLowerCase() : "";
};
const baseOf = (name) => {
    const ext = extensionOf(name);
    return ext ? String(name).slice(0, String(name).length - ext.length) : name;
};

/** A name for a view: no path separator or control character, trimmed, bounded; else *fallback*. */
export const cleanName = (name, fallback) => {
    const cleaned = String(name ?? "")
        // eslint-disable-next-line no-control-regex
        .replace(/[\u0000-\u001f\u007f]/g, "")
        .replace(/[\\/]/g, "-")
        .trim()
        .slice(0, NAME_MAX)
        .trim();
    return cleaned || fallback;
};

const nameOf = (item) =>
    cleanName(item.name, cleanName(baseOf(item.file.name), "view"));

const formatRefusal = () =>
    t("acPhotoRefusedFormat", "Only JPEG, PNG and TIFF images are accepted.");

const unreadableRefusal = () =>
    t("acPhotoUnreadable", "This file is empty or is not a readable image.");

/**
 * *files* (browser files) appended to *items* (`[{key, file, name}]`, the
 * order they will be sent in): `{items, refused}`, `refused` being
 * `[{name, label}]` for a file that is not an accepted image, is too large for
 * one request or is already listed.
 */
export const addItems = (items, files) => {
    const kept = [...items];
    const refused = [];
    const listed = new Set(
        kept.map((i) => `${i.file.name}\u0000${i.file.size}`),
    );
    for (const file of Array.from(files || [])) {
        const signature = `${file.name}\u0000${file.size}`;
        let label = null;
        if (!ACCEPTED_EXTENSIONS.includes(extensionOf(file.name))) {
            label = formatRefusal();
        } else if (!(file.size > 0)) {
            label = unreadableRefusal();
        } else if (file.size > requestBytes()) {
            label = tv(
                "acPhotoRefusedSizeMb",
                "This image is too large to be sent ({mb} MB at most).",
                { mb: imageMegabytes() },
            );
        } else if (listed.has(signature)) {
            label = t(
                "acPhotoRefusedListed",
                "This image is already in the list.",
            );
        }
        if (label) {
            refused.push({ name: file.name, label });
            continue;
        }
        listed.add(signature);
        counter += 1;
        kept.push({
            key: counter,
            file,
            name: cleanName(baseOf(file.name), "view"),
        });
    }
    return { items: kept, refused };
};

const SIGNATURES = [
    [0xff, 0xd8],
    [0x89, 0x50, 0x4e, 0x47],
    [0x49, 0x49, 0x2a, 0x00],
    [0x4d, 0x4d, 0x00, 0x2a],
];

/** Whether *bytes* start like a JPEG, a PNG or a TIFF. */
export const hasImageSignature = (bytes) =>
    SIGNATURES.some(
        (signature) =>
            bytes.length >= signature.length &&
            signature.every((byte, at) => bytes[at] === byte),
    );

/**
 * Sets aside the *files* whose first bytes are not those of a JPEG, PNG or
 * TIFF: `{kept, refused}`, `refused` as in `addItems`. A file that cannot be
 * read here stays in `kept`; the server judges it.
 */
export const checkSignatures = async (files) => {
    const kept = [];
    const refused = [];
    for (const file of Array.from(files || [])) {
        let known = true;
        try {
            if (file && typeof file.slice === "function" && file.size > 0) {
                const head = file.slice(0, 4);
                if (typeof head.arrayBuffer === "function") {
                    known = hasImageSignature(
                        new Uint8Array(await head.arrayBuffer()),
                    );
                }
            }
        } catch {
            known = true;
        }
        if (known) {
            kept.push(file);
        } else {
            refused.push({
                name: file.name,
                label: ACCEPTED_EXTENSIONS.includes(extensionOf(file.name))
                    ? unreadableRefusal()
                    : formatRefusal(),
            });
        }
    }
    return { kept, refused };
};

/** *items* with the one at *from* moved to *to*; *items* itself when nothing moves. */
export const moveItem = (items, from, to) => {
    const inside = (i) => Number.isInteger(i) && i >= 0 && i < items.length;
    if (!inside(from) || !inside(to) || from === to) return items;
    const moved = [...items];
    const [item] = moved.splice(from, 1);
    moved.splice(to, 0, item);
    return moved;
};

const defaultMake = (blob, name) => new File([blob], name, { type: blob.type });

/** The file sent for *item*: its chosen name and its extension in lower case. */
export const photoFileOf = (item, make = defaultMake) =>
    make(item.file, `${nameOf(item)}${extensionOf(item.file.name)}`);

/** The sentence for two photos that would get the same view name, else null. */
export const namesProblem = (items) => {
    const seen = new Set();
    for (const item of items) {
        const key = nameOf(item).toLowerCase();
        if (seen.has(key)) {
            return t(
                "acPhotoNamesClash",
                "Two photos have the same name: each view needs a distinct name.",
            );
        }
        seen.add(key);
    }
    return null;
};

/** *items* cut into packets, in order: filled up to `packetBytes()`, an image above it alone. */
export const packetsOf = (items) => {
    const packets = [];
    let current = [];
    let bytes = 0;
    for (const item of items) {
        const { size } = item.file;
        if (current.length && bytes + size > packetBytes()) {
            packets.push(current);
            current = [];
            bytes = 0;
        }
        current.push(item);
        bytes += size;
    }
    if (current.length) packets.push(current);
    return packets;
};

/** The sentence for a missing or too long credit, else null. */
export const creditProblem = (credit) => {
    const text = String(credit ?? "").trim();
    if (!text) {
        return t(
            "acPhotoCreditRequired",
            "Enter the photo credit (author, institution).",
        );
    }
    return text.length > CREDIT_MAX
        ? t("acPhotoCreditLong", "The credit is too long.")
        : null;
};

/**
 * `{ok: true}` when the photos may be sent, else `{ok: false, reason, text}`,
 * `reason` one of `no_photo`, `names`, `credit`, `rights`. A manifest this
 * campaign started (`started`) may be attached with no new photo.
 */
export const photoReadiness = ({ items, credit, rights, started }) => {
    const blocked = (reason, text) => ({ ok: false, reason, text });
    if (!items.length && !started) {
        return blocked("no_photo", t("acPhotoNone", "Choose the photos."));
    }
    const clash = namesProblem(items);
    if (clash) return blocked("names", clash);
    const missing = creditProblem(credit);
    if (missing) return blocked("credit", missing);
    if (!rights) {
        return blocked(
            "rights",
            t(
                "acPhotoRightsRequired",
                "Confirm that you hold the right to publish these photographs.",
            ),
        );
    }
    return { ok: true };
};

const append = (form, name, value) => {
    if (value !== undefined && value !== null) form.append(name, value);
};

/** The form that makes the manifest from its first packet (`operation=create`). */
export const createForm = ({ title, transactionId, files }) => {
    const form = new FormData();
    form.append("operation", "create");
    form.append("manifest_title", String(title || "").trim() || "null");
    append(form, "transaction_id", transactionId);
    for (const file of files) form.append("files", file);
    return form;
};

/** The form that appends *files* to the manifest at *manifest*. */
export const addForm = ({ manifest, files }) => {
    const form = new FormData();
    form.append("manifest", manifest);
    for (const file of files) form.append("files", file);
    return form;
};

/** The form that sets the credit of the manifest at *manifest*. */
export const attributionForm = ({ manifest, credit }) => {
    const form = new FormData();
    form.append("manifest", manifest);
    form.append("manifest_attribution", String(credit).trim());
    return form;
};

const SEND_REASONS = {
    http_500: [
        "acPhotoServerFailed",
        "The image server could not read one of these images. Check the file, then try again.",
    ],
    image_service: [
        "acPhotoImageService",
        "The image server could not be reached. Nothing was added.",
    ],
    bad_request: [
        "acPhotoBadRequest",
        "The server refused these photos. Nothing was added.",
    ],
    not_an_image: [
        "acPhotoNotAnImage",
        "This file is not a readable image. Nothing was added.",
    ],
};

/**
 * The text of a failed request: the server's wording, else the page's own
 * for a bare 500 and for the reasons the photo route sends.
 */
export const sendErrorText = (error) => {
    const entry =
        error &&
        !error.message &&
        Object.prototype.hasOwnProperty.call(SEND_REASONS, error.reason)
            ? SEND_REASONS[error.reason]
            : null;
    return entry ? t(entry[0], entry[1]) : campaignErrorText(error);
};

/**
 * Sends the photos one request at a time and attaches the manifest: create
 * with the first packet (skipped when *state* is `started`: the manifest this
 * run began is continued), credit, attach, then the remaining packets. A
 * *state* `attached` (this page attached it and the packets stopped midway)
 * only adds the packets. *state* is `{state: "none" | "started" | "attached",
 * manifest}`.
 *
 * Resolves to `{ok, manifest, attached, sent, step}` (`sent`: photos accepted
 * by the route, `attached`: the Document holds the manifest) and, when it
 * stops, `error` (an `ApiError`, absent when `shouldStop()` stopped it) and
 * `step` (`create`, `credit`, `attach`, `add`). `onBytes({sentBytes,
 * totalBytes})` follows the file bytes; `onStep(step)` is called before each
 * request. `shouldStop()` is asked before each request.
 */
export const sendPhotos = async ({
    api,
    runId,
    items,
    credit,
    title,
    transactionId,
    state,
    makeFile = defaultMake,
    onBytes,
    onStep,
    shouldStop = () => false,
}) => {
    const packets = packetsOf(items);
    const sizes = packets.map((p) => p.reduce((n, i) => n + i.file.size, 0));
    const holding = state.state === "attached";
    let manifest = state.state === "none" ? null : state.manifest;
    let attached = holding;
    let done = 0;
    let sent = 0;
    let step = null;
    const report = (fraction = 0) => {
        if (onBytes) onBytes(byteProgress(sizes, done, fraction));
    };
    const filesOf = (packet) =>
        packet.map((item) => photoFileOf(item, makeFile));
    const request = async (name, call) => {
        step = name;
        if (shouldStop()) return false;
        if (onStep) onStep(name);
        await call();
        return true;
    };
    const packet = (form, size) => async () => {
        report(0);
        const answer = await api.sendManifestForm(form, {
            onProgress: ({ loaded, total }) =>
                report(total ? loaded / total : 0),
        });
        done += 1;
        sent += size;
        report(0);
        return answer;
    };
    const result = (extra) => ({ manifest, attached, sent, step, ...extra });
    try {
        let next = 0;
        if (!manifest) {
            const first = packets[next];
            const created = await request("create", async () => {
                const answer = await packet(
                    createForm({
                        title,
                        transactionId,
                        files: filesOf(first),
                    }),
                    first.length,
                )();
                manifest = answer.url || `/manifest/${answer.globalid}`;
            });
            if (!created) return result({ ok: false });
            next = 1;
        }
        if (!holding) {
            if (
                !(await request("credit", () =>
                    api.sendManifestForm(
                        attributionForm({ manifest, credit }),
                        {},
                    ),
                ))
            ) {
                return result({ ok: false });
            }
            if (
                !(await request("attach", async () => {
                    await api.attachManifest(runId, { manifest });
                    attached = true;
                }))
            ) {
                return result({ ok: false });
            }
        }
        for (; next < packets.length; next += 1) {
            const rest = packets[next];
            const added = await request("add", () =>
                packet(
                    addForm({ manifest, files: filesOf(rest) }),
                    rest.length,
                )(),
            );
            if (!added) return result({ ok: false });
        }
        return result({ ok: true });
    } catch (error) {
        return result({ ok: false, error });
    }
};

/** What the Document holds after an attach (`{views, placeable}`), and the views that cannot carry a position. */
export const attachedLine = ({ views, placeable }) => {
    const line = plural(
        views,
        "acManifestAttached",
        "The document now holds a manifest of {n} view.",
        "The document now holds a manifest of {n} views.",
    );
    const without = views - placeable;
    return without > 0
        ? `${line} ${plural(
              without,
              "acManifestNoService",
              "{n} view has no image service: it cannot carry a position.",
              "{n} views have no image service: they cannot carry a position.",
          )}`
        : line;
};

/** What a manifest this campaign started holds (`{views}`). */
export const startedLine = ({ views }) =>
    plural(
        views,
        "acManifestStarted",
        "A manifest of {n} view was started by this campaign and is not yet attached to the document. Send again to attach it, adding the photos you choose.",
        "A manifest of {n} views was started by this campaign and is not yet attached to the document. Send again to attach it, adding the photos you choose.",
    );

/**
 * The sentence for a send that stopped: the failure, how many of *total*
 * photos the route accepted (`sent`) and whether the Document holds the
 * manifest (`attached`).
 */
export const stoppedLine = ({ error, attached, sent, total }) => {
    const reason = sendErrorText(error);
    if (attached) {
        return `${reason} ${tv(
            "acPhotoStoppedAttached",
            "{n} of {total} photos were sent and the document holds them. Choose the others again to add them.",
            { n: sent, total },
        )}`;
    }
    return sent > 0
        ? `${reason} ${plural(
              sent,
              "acPhotoStoppedKept",
              "{n} photo was sent but the document does not hold it yet. Send again to continue.",
              "{n} photos were sent but the document does not hold them yet. Send again to continue.",
          )}`
        : reason;
};
