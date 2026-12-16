import { t, tv } from "../i18n";
import { plural } from "../measurement-files/messages";
import { textIn } from "../measurement-files/reference";
import { badgeOf } from "../measurement-files/run-step";
import { rowCode } from "./cells";
import { fieldLabel } from "./labels";
import { createdCounts } from "./messages";
import { stepNameOf } from "../measurement-files/steps";
import { whereTo } from "./run";

const PREFIX = "ac";
const CODES_SHOWN = 5;

/** Rows listed before « and N more »: the list is cut to keep the page light. */
export const ROWS_PAGE = 100;

/** The step that settles each blocker; a code this table does not know goes to the table. */
const BLOCKER_STEP = {
    date_missing: "document",
    not_editable: "data",
    not_creatable: "data",
    other_project: "data",
    position_unchecked: "image",
};

const stepOf = (code) => stepNameOf(BLOCKER_STEP[code] || "table", PREFIX);

const codesOf = (rows) => {
    const codes = new Map();
    for (const row of rows || []) codes.set(row.id, rowCode(row));
    return codes;
};

const measurementsOf = (n) =>
    plural(n, "acResultMeasures", "{n} measurement", "{n} measurements");

/**
 * The numbers of the dry run, from `counts` of `GET runs/<id>/plan`: the
 * analyses to create and to complete (the primary lines), those left
 * unchanged, the blocked rows (an alert while any), then the components,
 * samples, positions and files the write adds.
 */
export const planMetrics = (counts) => {
    const c = counts || {};
    const line = (key, label, tone = "plain") => ({
        key,
        value: c[key] || 0,
        label,
        tone,
    });
    return [
        line("create", t("acMetricCreate", "analyses to create"), "primary"),
        line(
            "complete",
            t("acMetricComplete", "analyses to complete"),
            "primary",
        ),
        line("nothing", t("acMetricNothing", "unchanged measurements")),
        line(
            "blocked",
            t("acMetricBlocked", "blocked measurements"),
            c.blocked > 0 ? "alert" : "plain",
        ),
        line("components", t("acMetricComponents", "components to create")),
        line("samples", t("acMetricSamples", "samples to create")),
        line("zones", t("acMetricZones", "positions to record")),
        line(
            "zones_to_check",
            t("acMetricZonesToCheck", "positions to check"),
            c.zones_to_check > 0 ? "alert" : "plain",
        ),
        line("files", t("acMetricFiles", "files to attach")),
        ...(c.manifests > 0
            ? [
                  line(
                      "manifests",
                      t("acMetricManifests", "image manifests to create"),
                  ),
              ]
            : []),
        ...(c.images > 0
            ? [line("images", t("acMetricImages", "images to publish"))]
            : []),
        ...(c.photos > 0
            ? [
                  line(
                      "photos",
                      t("acMetricPhotos", "macro/micro views to attach"),
                  ),
              ]
            : []),
    ];
};

/**
 * The line that says what goes online when the campaign is written, from the
 * dry run (`rows[].images`, `public_at_creation`): `{rows, images, text}`, null
 * when no row publishes an image. The images are served by the image server as
 * soon as their manifest is made, embargo or not.
 */
export const publicNotice = (plan) => {
    const publishing = ((plan && plan.rows) || []).filter(
        (row) => row.public_at_creation,
    );
    if (publishing.length === 0) return null;
    const images = publishing.reduce((sum, row) => sum + (row.images || 0), 0);
    return {
        rows: publishing.length,
        images,
        text: tv(
            "acPublicNotice",
            "Published online when the campaign is created, with or without an embargo: {images} of {analyses}. The image server has no access control, the original files and their metadata are served, and file names become the labels of the views.",
            {
                images: plural(
                    images,
                    "acImagesCount",
                    "{n} image",
                    "{n} images",
                ),
                analyses: plural(
                    publishing.length,
                    "mfAnalyses",
                    "{n} analysis",
                    "{n} analyses",
                ),
            },
        ),
    };
};

/**
 * The blockers of the plan grouped by code, `[{code, label, rows, count,
 * countText, codes, step}]` in order of appearance: `rows` the planned rows' ids,
 * `codes` the lab codes of the first five (from `rows` of `GET
 * runs/<id>/rows`), `label` the server's sentence (`labels.blockers`),
 * `step` the name of the workflow step that settles it (the data step for
 * what was read, the table step for cells and components).
 */
export const blockerGroups = (plan, rows) => {
    const labels = (plan && plan.labels && plan.labels.blockers) || {};
    const lab = codesOf(rows);
    const groups = new Map();
    for (const row of (plan && plan.rows) || []) {
        for (const code of row.blockers || []) {
            if (!groups.has(code)) {
                groups.set(code, {
                    code,
                    label: labels[code] || code,
                    rows: [],
                    step: stepOf(code),
                });
            }
            groups.get(code).rows.push(row.row);
        }
    }
    return [...groups.values()].map((group) => ({
        ...group,
        count: group.rows.length,
        countText: measurementsOf(group.rows.length),
        codes: group.rows
            .slice(0, CODES_SHOWN)
            .map((id) => lab.get(id))
            .filter(Boolean),
    }));
};

/**
 * The warnings of the plan, `[{code, label, detail}]`: each row warning once
 * with the number of rows that carry it, then the run's own: `spots_close`
 * with its number of pairs, `names_shared` with the names that are shared.
 * `label` is the server's sentence (`labels.warnings`); `detail` is text.
 */
export const warningLines = (plan) => {
    const labels = (plan && plan.labels && plan.labels.warnings) || {};
    const label = (code) => labels[code] || code;
    const counts = new Map();
    for (const row of (plan && plan.rows) || []) {
        for (const code of row.warnings || []) {
            counts.set(code, (counts.get(code) || 0) + 1);
        }
    }
    const lines = [...counts].map(([code, n]) => ({
        code,
        label: label(code),
        detail: measurementsOf(n),
    }));
    const shared = [];
    let close = 0;
    for (const warning of (plan && plan.warnings) || []) {
        if (warning.code === "names_shared") shared.push(warning.name);
        else if (warning.code === "spots_close") close += 1;
    }
    if (close > 0) {
        lines.push({
            code: "spots_close",
            label: label("spots_close"),
            detail: plural(close, "acPairs", "{n} pair", "{n} pairs"),
        });
    }
    if (shared.length > 0) {
        lines.push({
            code: "names_shared",
            label: label("names_shared"),
            detail: shared.join(", "),
        });
    }
    return lines;
};

/**
 * The text of one side of a difference: a list of records by its *names* (the
 * server's `stored_names` / `yours_names`, parallel to the list, `""` for a
 * record the person may not read: the field's own word stands alone), the
 * size of a list that has no names, else the value.
 */
const valueText = (value, names, field) => {
    if (!Array.isArray(value)) return String(value ?? "");
    if (Array.isArray(names) && names.length > 0) {
        return names.map((name) => name || fieldLabel(field)).join(", ");
    }
    return plural(value.length, "acSelected", "{n} item", "{n} items");
};

/**
 * The differences between what a row would write and what its Analysis
 * holds, `[{row, code, field, label, stored, yours}]` by position; `rows` is
 * `GET runs/<id>/rows` and gives the lab code of each row. A list of records
 * (operators, place) is shown by the names the plan carries.
 */
export const differenceRows = (plan, rows) => {
    const codes = codesOf(rows);
    const out = [];
    for (const planned of (plan && plan.rows) || []) {
        for (const difference of planned.differences || []) {
            out.push({
                row: planned.row,
                code: codes.get(planned.row) || "",
                field: difference.field,
                label: fieldLabel(difference.field),
                stored: valueText(
                    difference.stored,
                    difference.stored_names,
                    difference.field,
                ),
                yours: valueText(
                    difference.yours,
                    difference.yours_names,
                    difference.field,
                ),
            });
        }
    }
    return out;
};

const INTENTS = {
    create: ["acIntentCreate", "will be created", "mf-b-ready", "fa-plus"],
    complete: [
        "acIntentComplete",
        "will be completed",
        "mf-badge-running",
        "fa-pencil",
    ],
    nothing: ["acIntentNothing", "left unchanged", "mf-badge", "fa-minus"],
    blocked: ["acIntentBlocked", "blocked", "mf-b-failed", "fa-ban"],
};

const STATE_CLASS = {
    written: "mf-badge-written",
    failed: "mf-badge-failed",
    running: "mf-badge-running",
};

/**
 * Whether a `ready` row of a run being written, or written, is one the write
 * leaves out: the plan blocked it (`options.write_skipped`), or the write is
 * over and never reached it.
 */
const notWritten = (row, run) => {
    const skipped = (run && run.options && run.options.write_skipped) || [];
    return skipped.includes(row.id) || Boolean(run && run.state === "written");
};

const nameOf = (name, language) => (name ? textIn(name, language) : "");

const errorDetail = (row, imagesFailed) => {
    if (row.error && row.error.code === "undo_failed") {
        return (
            row.error.label ||
            t("acRowUndoFailed", "The removal failed; try again.")
        );
    }
    if (imagesFailed) {
        return (
            row.error.label ||
            t(
                "acRowImagesFailedReason",
                "The images of this measurement could not be published.",
            )
        );
    }
    return row.state === "failed" && row.error ? row.error.label : "";
};

/** « 3 positions · f. 1r, f. 2v » for a row holding two or more positions (`positions`, `position_pages` of `GET rows`), `""` otherwise. */
export const positionsLine = (row) => {
    const n = row && Number.isInteger(row.positions) ? row.positions : 0;
    if (n < 2) return "";
    const pages = [...new Set((row.position_pages || []).filter(Boolean))];
    const count = plural(
        n,
        "acPositionsCount",
        "{n} position",
        "{n} positions",
    );
    return pages.length ? `${count} · ${pages.join(", ")}` : count;
};

/**
 * One line per row, by position: `{id, code, name, state, badge: {css, icon,
 * label}, detail}`. Before the write a ready row carries the plan's
 * `action` (will be created, completed, unchanged, blocked); a written or
 * failed row carries its own state, a failed one its reason in `detail`; a
 * written row that holds an error (its images failed) says so in its badge and
 * `detail`;
 * without a plan (writing, written) a waiting row says so, or « Not written:
 * blocked » when the write leaves it out (`notWritten`). `name` is the
 * Analysis a row creates, in the run's language.
 */
export const rowLines = (plan, rows, run) => {
    const language = (run && run.language) || "en";
    const planned = new Map(
        ((plan && plan.rows) || []).map((found) => [found.row, found]),
    );
    return (rows || []).map((row) => {
        const found = planned.get(row.id);
        const own = row.state === "written" || row.state === "failed";
        const imagesFailed =
            row.state === "written" &&
            Boolean(row.error) &&
            row.error.code !== "undo_failed";
        let badge;
        if (imagesFailed) {
            badge = {
                css: STATE_CLASS.failed,
                icon: "fa-exclamation-triangle",
                label: t(
                    "acRowImagesFailed",
                    "Recorded; image publication failed",
                ),
            };
        } else if (!found && row.state === "ready" && notWritten(row, run)) {
            badge = {
                css: STATE_CLASS.failed,
                icon: "fa-ban",
                label: t("acRowNotWritten", "Not written: blocked"),
            };
        } else if (found && !own) {
            const [key, fallback, css, icon] =
                INTENTS[found.action] || INTENTS.nothing;
            badge = { css, icon, label: t(key, fallback) };
        } else {
            const shown = badgeOf(row.state);
            badge = {
                css: STATE_CLASS[shown.kind] || "mf-badge",
                icon: shown.icon,
                label:
                    row.state === "written"
                        ? t("acRowRecorded", "Recorded")
                        : shown.label,
            };
        }
        return {
            id: row.id,
            code: rowCode(row),
            name: nameOf(found && found.name, language),
            state: row.state,
            badge,
            detail: errorDetail(row, imagesFailed),
            positions: positionsLine(row),
        };
    });
};

/**
 * The files an Analysis already holds that the person has neither added nor
 * set aside, from the files of the run (`GET runs/<id>/files`): `{ids,
 * count, names}`, or null when there is none. The server's own rule for
 * `held` once written: cause `already_provided`, decision still `pending`,
 * not answered « add ».
 */
export const heldQuestion = (files) => {
    const held = (files || []).filter(
        (file) =>
            file.cause &&
            file.cause.code === "already_provided" &&
            file.decision === "pending" &&
            !file.added,
    );
    return held.length
        ? {
              ids: held.map((file) => file.id),
              count: held.length,
              names: held.map((file) => file.name),
          }
        : null;
};

/** The question's sentence for `n` files. */
export const heldText = (n) =>
    plural(
        n,
        "acHeldQuestion",
        "{n} file is already attached to its analysis. Attach it again or skip it?",
        "{n} files are already attached to their analysis. Attach them again or skip them?",
    );

/** The light record kept in the workflow history when the write is accepted. */
export const announced = (counts) => {
    const c = counts || {};
    return {
        create: c.create || 0,
        complete: c.complete || 0,
        components: c.components || 0,
        samples: c.samples || 0,
        files: c.files || 0,
    };
};

const COMPARED = [
    ["create", "created", "acCompareCreated", "analyses created"],
    ["complete", "completed", "acCompareCompleted", "analyses completed"],
    ["components", "components", "acCompareComponents", "components created"],
    ["samples", "samples", "acCompareSamples", "samples created"],
    ["files", "files", "acCompareFiles", "files attached"],
];

/**
 * The lines « announced / written », `[{key, label, announced, written,
 * same, text}]`: what the dry run announced (`announced`, the history value)
 * against what the write did (`report` of `GET runs/<id>/report`: `created`,
 * `completed`, `files`, `failed`, `held`, `resources`). Files left out
 * because the Analysis already held them, and failures, are lines of their
 * own once they are not zero.
 */
export const compare = (before, report) => {
    const made = createdCounts(report && report.resources);
    const written = {
        created: (report && report.created) || 0,
        completed: (report && report.completed) || 0,
        components: made.components,
        samples: made.samples,
        files: (report && report.files) || 0,
    };
    const lines = COMPARED.map(([key, field, msg, fallback]) => {
        const was = (before && before[key]) || 0;
        const now = written[field];
        return {
            key,
            label: t(msg, fallback),
            announced: was,
            written: now,
            same: was === now,
            text: tv(
                "acCompareLine",
                "{announced} planned, {written} recorded",
                {
                    announced: was,
                    written: now,
                },
            ),
        };
    });
    const extra = (key, n, msg, fallback) =>
        n > 0
            ? [
                  {
                      key,
                      label: t(msg, fallback),
                      announced: null,
                      written: n,
                      same: false,
                      text: String(n),
                  },
              ]
            : [];
    return [
        ...lines,
        ...extra(
            "held",
            (report && report.held) || 0,
            "acCompareHeld",
            "files not attached (already on their analysis)",
        ),
        ...extra(
            "failed",
            (report && report.failed) || 0,
            "acCompareFailed",
            "failed",
        ),
    ];
};

/**
 * Whether « Create » is allowed: the dry run holds a row to create or
 * complete, or a row is already written (a stopped campaign is finished by
 * writing again). `{ok}` or `{ok: false, reason: "nothing"}`.
 */
export const canCreate = (counts) => {
    const c = counts || {};
    return c.create > 0 || c.complete > 0 || c.written > 0
        ? { ok: true }
        : { ok: false, reason: "nothing" };
};

export const nothingText = () =>
    t(
        "acCreateNothing",
        "Nothing to create: no measurement is ready to create or complete an analysis.",
    );

/** A run back in `review` that already holds written rows: a stopped one, finished by `write` again. */
export const isStopped = (phase, progress) =>
    phase === "review" && progress.done > 0;

/**
 * The label of the write button: « Resume » for a stopped campaign, « Create »,
 * and with blocked rows (`counts.blocked`) the number of analyses it writes
 * and of rows that stay out.
 */
export const createLabel = (stopped, counts) => {
    if (stopped) return t("acResume", "Resume");
    const c = counts || {};
    if (!(c.blocked > 0)) return t("acCreate", "Create");
    return `${plural(
        written(c),
        "acCreateN",
        "Create {n} analysis",
        "Create {n} analyses",
    )} — ${blockedPhrase(c.blocked)}`;
};

const written = (c) => (c.create || 0) + (c.complete || 0);

const blockedPhrase = (n) =>
    plural(
        n,
        "acCreateBlocked",
        "{n} blocked measurement will not be recorded",
        "{n} blocked measurements will not be recorded",
    );

/** The question asked before writing with blocked rows, null when none is blocked. */
export const createConfirmText = (counts) => {
    const c = counts || {};
    if (!(c.blocked > 0)) return null;
    return plural(
        written(c),
        "acCreateConfirm",
        "{blocked}. Create the other one anyway?",
        "{blocked}. Create the {n} others anyway?",
        { blocked: blockedPhrase(c.blocked) },
    );
};

/** The line of the status bar for the phase, the write phase (`rows`, `images` or `files`) and a pending stop. */
export const statusTitle = ({
    phase,
    stopped,
    stopRequested,
    writing,
    failed,
}) => {
    if (phase === "writing") {
        if (stopRequested) {
            return t(
                "acCreateStopping",
                "Stopping after the current measurement…",
            );
        }
        if (writing === "images") {
            return t("acCreateWritingImages", "Publishing the images…");
        }
        return writing === "files"
            ? t("acCreateWritingFiles", "Attaching the files…")
            : t("acCreateWritingRows", "Recording the analyses…");
    }
    if (phase === "written") {
        return failed
            ? t("acCreateWrittenFailed", "Recording completed with errors")
            : t("acCreateWritten", "All measurements recorded");
    }
    return stopped
        ? t("acCreateStopped", "Recording stopped")
        : t("acCreateDryRun", "Preview: nothing has been recorded yet");
};

/** « N of M analyses » for the bar, from `writeProgress`. */
export const progressLine = (progress) =>
    plural(
        progress.total,
        "acWriteProgress",
        "{done} of {n} analysis",
        "{done} of {n} analyses",
        { done: progress.done },
    );

/**
 * `{line, percent, width}` of the write's bar: the analyses count while rows
 * are written, then, with every row written and the images or the files still
 * going (`phase` `images` or `files`), the phase named instead of a full count
 * and no percent.
 */
export const barOf = (progress) => {
    if (progress.phase === "images" || progress.phase === "files") {
        return {
            line:
                progress.phase === "images"
                    ? t("acCreateWritingImages", "Publishing the images…")
                    : t("acCreateWritingFiles", "Attaching the files…"),
            percent: "",
            width: "100%",
        };
    }
    return {
        line: progressLine(progress),
        percent: `${progress.percent}%`,
        width: `${progress.percent}%`,
    };
};

/** The sentence of a stopped campaign for the shared `stoppedNote`: how many rows are written of those to write. */
export const STOPPED_SENTENCE = [
    "acStoppedNote",
    "Creation was stopped: {done} of {total} measurements recorded.",
];

/** The fixed sentence on who sees the analyses once created, by `options.embargo`. */
export const visibilityText = (options) =>
    options && options.embargo
        ? t(
              "acVisibilityEmbargo",
              "The analyses and samples created are hidden from visitors while under embargo: they do not appear in the Data Lab. The components created are not restricted. Limitation: chemical imaging maps are not access-controlled; anyone who knows their address can view them.",
          )
        : t(
              "acVisibilityDraft",
              "The analyses created are drafts. A draft is not hidden: it is visible to everyone, marked « unpublished ». Names, positions and files appear in the Data Lab as soon as they are created.",
          );

const STATE_SENTENCES = {
    collecting: ["acStateCollecting", "No file is read yet."],
    preparing: ["acStatePreparing", "The files are being read."],
    no_rows: ["acStateNoRows", "The campaign holds no measurement yet."],
    undoing: ["acStateUndoing", "This campaign is being deleted."],
    undone: ["acStateUndone", "This campaign has been deleted."],
};

/**
 * What a run that cannot be checked says, `{text, step}` (`step` the workflow
 * step to go to, null when none helps), or null when the step can be shown:
 * the stored numbers stand in for a dry run the server would refuse. A run
 * `gone` says nothing here (the error alert does).
 */
export const stateNote = (run) => {
    if (run && run.state === "undoing") {
        const [key, fallback] = STATE_SENTENCES.undoing;
        return { text: t(key, fallback), step: null };
    }
    const where = whereTo(run, "create");
    const sentence = where && STATE_SENTENCES[where.key];
    if (!sentence) return null;
    return {
        text: t(sentence[0], sentence[1]),
        step: stepNameOf(where.step, PREFIX),
    };
};

/** « Go to the « Data » step », the label of a button that moves to *title*. */
export const goToText = (title) =>
    tv("acGoTo", "Go to the « {step} » step", { step: title });

const STEP_TITLES = {
    document: ["mfStepDocument", "Document"],
    data: ["acStepData", "Data"],
    table: ["acStepTable", "Measurement table"],
    image: ["acStepImage", "Location"],
    create: ["acStepCreate", "Review and create"],
    summary: ["mfStepSummary", "Summary"],
};

/** The label of a button that moves to the workflow step *name* (`<prefix>-table`). */
export const goToLabel = (name) => {
    const entry = STEP_TITLES[name.slice(PREFIX.length + 1)];
    return goToText(entry ? t(entry[0], entry[1]) : name);
};

/** The history value of the step: the run, what the dry run announced, the client's start time. */
export const createValue = (runId, before, startedAt) => ({
    run_id: runId,
    announced: before || null,
    started_at: startedAt || null,
});

/** The announced numbers a history value holds, null when a tab closed before it was saved. */
export const announcedOf = (saved) => (saved && saved.announced) || null;

/** The help line on the positions the dry run cannot check: their image is read when the campaign is written. */
export const uncheckedText = (n) =>
    plural(
        n,
        "acZonesUnchecked",
        "{n} position is verified against its image only when the campaign is created.",
        "{n} positions are verified against their image only when the campaign is created.",
    );

/** « and N more », the button that lists the next rows. */
export const moreText = (n) => tv("mfAndMore", "and {n} more", { n });
