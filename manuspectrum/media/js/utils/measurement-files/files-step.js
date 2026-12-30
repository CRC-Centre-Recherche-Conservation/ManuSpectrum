import { tv } from "../i18n";
import { errorText, plural } from "./messages";
import { sizeText } from "./upload-progress";

/**
 * The two sources of step 2: `a` (upload) and `b` (files already stored).
 * Toggling one flips it, but at least one stays on.
 */
export const toggleSource = (current, which) => {
    const next = { ...current, [which]: !current[which] };
    return next.a || next.b ? next : current;
};

/**
 * What step 2 shows: `launched` once the read started, `closed` past it,
 * `sending` while a send runs, `received` once files wait, else `empty`.
 */
export const stepState = ({ phase, sending, received }) => {
    if (phase !== "collecting") {
        return ["preparing", "review"].includes(phase) ? "launched" : "closed";
    }
    if (sending) return "sending";
    return received > 0 ? "received" : "empty";
};

const extensionOf = (name) => {
    const match = /\.[^./]+$/.exec(name || "");
    return match ? match[0].toLowerCase() : "";
};

const sharedPrefix = (paths) => {
    const lists = paths.map((p) => p.split("/"));
    const limit = Math.min(...lists.map((l) => l.length - 1));
    let n = 0;
    while (n < limit && lists.every((l) => l[n] === lists[0][n])) {
        n += 1;
    }
    return n;
};

/**
 * The received files by folder: `[{key, label, count, ids, exts}]`. A folder
 * is the `field` property of a file (`relative_dir`) shown without the segments every folder shares (the last
 * one always stays); files with no folder are grouped by extension (`.spx`).
 * Folders first, each side sorted by label.
 */
export const foldersOf = (uploads, field = "relative_dir") => {
    const byDir = new Map();
    const byExt = new Map();
    for (const item of uploads) {
        const bucket = item[field] ? byDir : byExt;
        const key = item[field] || extensionOf(item.name);
        if (!bucket.has(key)) bucket.set(key, []);
        bucket.get(key).push(item);
    }
    const strip = byDir.size ? sharedPrefix([...byDir.keys()]) : 0;
    const make = (key, label, items) => ({
        key,
        label,
        count: items.length,
        ids: items.map((i) => i.id),
        exts: [...new Set(items.map((i) => extensionOf(i.name)))]
            .filter(Boolean)
            .sort(),
    });
    const order = (a, b) => a.label.localeCompare(b.label);
    return [
        ...[...byDir]
            .map(([key, items]) =>
                make(key, key.split("/").slice(strip).join("/"), items),
            )
            .sort(order),
        ...[...byExt]
            .map(([key, items]) => make(`ext:${key}`, key || "?", items))
            .sort(order),
    ];
};

/** How much of a folder is ticked: `none`, `some` or `all` (the `mfState` binding's input). */
export const folderState = (folder, selected) => {
    const ticked = folder.ids.filter((id) => selected.has(id)).length;
    if (!ticked) return "none";
    return ticked === folder.ids.length ? "all" : "some";
};

const FIRST_REASON = "type_not_allowed";

/**
 * Refused and rejected files, `[{name, reason, label}]`, as `[{reason, text, count,
 * names, shown, more}]`: one group per reason, `type_not_allowed` first (a
 * campaign folder holds `.pdf`, `.xlsx`, `.docx`), then the largest, ties in
 * order of first appearance. `shown` keeps the first names.
 */
export const refusalGroups = (rows, { shown = 5 } = {}) => {
    const groups = new Map();
    for (const row of rows) {
        if (!groups.has(row.reason)) {
            groups.set(row.reason, {
                reason: row.reason,
                text: errorText(row),
                names: [],
            });
        }
        groups.get(row.reason).names.push(row.name);
    }
    const rank = (g) => (g.reason === FIRST_REASON ? 1 : 0);
    return [...groups.values()]
        .sort((a, b) => rank(b) - rank(a) || b.names.length - a.names.length)
        .map((g) => ({
            ...g,
            count: g.names.length,
            shown: g.names.slice(0, shown),
            more: Math.max(g.names.length - shown, 0),
        }));
};

/**
 * The refusals as one summary: `{total, parts: [{reason, label, count, names}]}`,
 * one part per reason in `refusalGroups` order, worded by the server's label.
 */
export const refusalSummary = (rows) => ({
    total: rows.length,
    parts: refusalGroups(rows).map((g) => ({
        reason: g.reason,
        label: g.text,
        count: g.count,
        names: g.names,
    })),
});

/** The wording of the two run caps by refusal reason, for the measurement files workflow. */
export const RUN_FULL_TEXTS = {
    run_full_bytes: [
        "mfRunFullBytes",
        "This import has reached its size limit ({size}).",
    ],
    run_full_files: [
        "mfRunFullFiles",
        "This import has reached its limit of {files} files.",
    ],
};

/**
 * *rows* with the refusals of *texts* worded with the caps of *limits*
 * (`run_bytes`, `run_files`); every other row, and all of them while the
 * limits are unknown, keep the server's label.
 */
export const wordRunFull = (rows, limits, texts = RUN_FULL_TEXTS) =>
    rows.map((row) => {
        const text = limits && texts[row.reason];
        if (!text) return row;
        const label = tv(text[0], text[1], {
            size: sizeText(limits.run_bytes),
            files: limits.run_files,
        });
        return { ...row, label };
    });

/** « Envoi : N / M fichiers · paquet k / m » from the progress of `sendChunks`. */
export const sendLine = ({ sentFiles, totalFiles, chunksDone, chunks }) =>
    plural(
        totalFiles,
        "mfSendLine",
        "Sending: {sent} / {n} file · part {k} / {m}",
        "Sending: {sent} / {n} files · part {k} / {m}",
        { sent: sentFiles, k: Math.min(chunksDone + 1, chunks), m: chunks },
    );

/** « ZIP · N fichiers extraits ». */
export const zipLine = (n) =>
    plural(
        n,
        "mfZipExtracted",
        "ZIP · {n} file extracted",
        "ZIP · {n} files extracted",
    );

/** Refused rows added to the ones already known, one per (name, reason). */
export const mergeRefusals = (known, added) => {
    const seen = new Set(known.map((r) => `${r.reason}\u0000${r.name}`));
    const merged = [...known];
    for (const row of added) {
        const key = `${row.reason}\u0000${row.name}`;
        if (seen.has(key)) continue;
        seen.add(key);
        merged.push(row);
    }
    return merged;
};

/**
 * Groups of « Fichiers déjà en base » from `GET runs/<id>/stored`: the server's label,
 * count of editable files, an example name, the Analyses they belong to and
 * how many are selected. `checked` is true when every editable file is
 * selected; `skipped` counts the files the visitor cannot edit, left out
 * (a group with none editable is not listed).
 */
export const storedGroups = (answer) => {
    const groups = [];
    for (const { format, label, files } of (answer && answer.formats) || []) {
        const editable = files.filter((f) => f.editable);
        if (!editable.length) continue;
        const selected = editable.filter((f) => f.selected).length;
        groups.push({
            key: format,
            label: label || format,
            count: editable.length,
            analyses: new Set(editable.map((f) => f.analysis_id)).size,
            example: editable[0].name,
            selected,
            skipped: files.length - editable.length,
            checked: selected === editable.length,
            fileIds: editable.map((f) => f.file_id),
        });
    }
    return groups;
};

/** Files « Lire les N fichiers » will read: the uploads plus the stored files selected. */
export const readCount = (uploads, groups) =>
    uploads + groups.reduce((n, g) => n + g.selected, 0);

/** Files can be added or removed only while the run is `collecting`. */
export const isReadOnly = (phase) => phase !== "collecting";

/** The value kept in the workflow history once the files are read. */
export const filesValue = (runId, files) => ({ run_id: runId, files });

/**
 * The `beforeunload` warning of a running upload: `set(true)` asks the
 * browser to confirm leaving, `set(false)` and `dispose()` remove it.
 */
export const createUnloadGuard = (win = window) => {
    let active = false;
    const handler = (event) => {
        event.preventDefault();
        event.returnValue = tv(
            "mfLeaveWhileSending",
            "Files are still being sent. Leave anyway?",
            {},
        );
    };
    const set = (on) => {
        if (on && !active) win.addEventListener("beforeunload", handler);
        if (!on && active) win.removeEventListener("beforeunload", handler);
        active = on;
    };
    return { set, dispose: () => set(false) };
};

/** The width of the upload bar, as a CSS percentage of the files sent. */
export const uploadPercent = (progress) =>
    `${progress && progress.totalFiles ? Math.floor((progress.sentFiles * 100) / progress.totalFiles) : 0}%`;

/**
 * The sources once the stored files are known: with nothing stored `b` goes
 * off (and `a` on when that left none), whatever was chosen before.
 */
export const sourcesFor = (current, hasStored) =>
    hasStored || !current.b ? current : { a: true, b: false };

/** The totals of the stored groups: files, selected, and left out. */
export const storedTotals = (groups) => ({
    count: groups.reduce((sum, g) => sum + g.count, 0),
    selected: groups.reduce((sum, g) => sum + g.selected, 0),
    skipped: groups.reduce((sum, g) => sum + g.skipped, 0),
});

/**
 * Whether « Sauvegarder et continuer » has something to do on step 2: the run
 * still collects, files wait (received or stored and selected) and nothing is
 * being sent or changed.
 */
export const readable = ({ phase, received, selected, sending, busy }) =>
    phase === "collecting" && !sending && !busy && received + selected > 0;

const MB = 1024 * 1024;

/**
 * « Jusqu'à N fichiers, M Mo par fichier… » from the run's limits; empty
 * without them. A run whose limits carry another cap for images
 * (`image_bytes`) says it after the first sentence.
 */
export const limitsLine = (limits) => {
    if (!limits || !limits.run_files) return "";
    const line = tv(
        "mfLimitsLine",
        "Up to {files} files, {size} MB per file; the folder structure is preserved.",
        {
            files: limits.run_files,
            size: Math.round(limits.file_bytes / MB),
        },
    );
    return limits.image_bytes && limits.image_bytes !== limits.file_bytes
        ? `${line} ${tv("acLimitsImages", "Images: {size} MB each.", {
              size: Math.round(limits.image_bytes / MB),
          })}`
        : line;
};
