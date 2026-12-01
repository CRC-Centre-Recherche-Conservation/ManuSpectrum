import { tv } from "../i18n";
import { errorText, plural } from "./messages";

/**
 * The two sources of step 2: `a` (upload) and `b` (files already stored).
 * Toggling one flips it, but at least one stays on and `b` stays off while
 * nothing is stored (`bAllowed: false`).
 */
export const toggleSource = (current, which, { bAllowed = true } = {}) => {
    if (which === "b" && !bAllowed) return { a: current.a, b: false };
    const next = { ...current, [which]: !current[which] };
    return next.a || next.b ? next : current;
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

/** « N / M fichiers envoyés · K paquets » from the progress of `sendChunks`. */
export const uploadLine = ({ sentFiles, totalFiles, chunks }) =>
    `${plural(
        totalFiles,
        "mfUploadFiles",
        "{sent} / {n} file sent",
        "{sent} / {n} files sent",
        { sent: sentFiles },
    )} · ${plural(chunks, "mfUploadPackages", "{n} package", "{n} packages")}`;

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
