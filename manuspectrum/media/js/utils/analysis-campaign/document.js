import { t } from "../i18n";
import { runLanguage } from "../measurement-files/document-step";
import { campaignErrorText } from "./messages";
import { plural } from "../measurement-files/messages";
import { imageLine } from "./manifest";
import { dateProblem } from "./cells";
import { editable } from "./run";

/** The format of the two campaign dates: what the Arches date picker writes and the server reads. */
export const DATE_FORMAT = "YYYY-MM-DD";

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const DEFAULTS = {
    date_start: null,
    date_end: null,
    operators: [],
    place: null,
    embargo: false,
    include_existing: false,
};

const day = (value) =>
    typeof value === "string" && DAY.test(value) ? value : null;
const id = (value) => (typeof value === "string" && value ? value : null);

/**
 * The `options` body for the campaign form `{dateStart, dateEnd, operators,
 * place, embargo, includeExisting}`: a day as `YYYY-MM-DD` or null, operators
 * once each, a place id or null, the embargo as a boolean. `include_existing`
 * is sent only when the form holds it (step 2 owns it).
 */
export const optionsOf = (form) => {
    const body = {
        date_start: day(form.dateStart),
        date_end: day(form.dateEnd),
        operators: [
            ...new Set(
                (Array.isArray(form.operators) ? form.operators : []).filter(
                    id,
                ),
            ),
        ],
        place: id(form.place),
        embargo: Boolean(form.embargo),
    };
    if (form.includeExisting !== undefined) {
        body.include_existing = Boolean(form.includeExisting);
    }
    return body;
};

/** The campaign form for the `options` a run shows (the inverse of `optionsOf`). */
export const formOf = (options) => {
    const shown = options || {};
    return {
        dateStart: day(shown.date_start),
        dateEnd: day(shown.date_end),
        operators: Array.isArray(shown.operators) ? [...shown.operators] : [],
        place: id(shown.place),
        embargo: Boolean(shown.embargo),
    };
};

/** The sentence for an end day before the start day, else null. */
export const spanError = (start, end) =>
    start && end && end < start
        ? t("acSpanError", "The end date is before the start date.")
        : null;

/**
 * Why the two campaign days cannot be saved, else null: each one a real
 * `YYYY-MM-DD` day (*badStart* and *badEnd* tell that the browser holds text
 * it cannot read as a day), the end not before the start.
 */
export const datesProblem = ({ start, end, badStart, badEnd }) =>
    badStart || badEnd
        ? t(
              "acDateInvalid",
              "Type the date as YYYY-MM-DD, for example 2026-05-01.",
          )
        : dateProblem({ start, end });

/**
 * The keys of *wanted* (a body of `optionsOf`) the run's shown options
 * *shown* do not hold, or null; a key the run does not show stands for its
 * default.
 */
export const changedOptions = (shown, wanted) => {
    const current = shown || {};
    const changed = {};
    for (const [key, value] of Object.entries(wanted)) {
        const held = current[key] === undefined ? DEFAULTS[key] : current[key];
        if (JSON.stringify(held) !== JSON.stringify(value)) {
            changed[key] = value;
        }
    }
    return Object.keys(changed).length > 0 ? changed : null;
};

/** The sentence for a Document or Project that can no longer change. */
export const lockedText = () =>
    t(
        "acDocumentLocked",
        "The document can no longer be changed: files have been uploaded. « Delete » deletes this campaign.",
    );

const failureText = (error) =>
    error && error.reason === "run_document_mismatch"
        ? lockedText()
        : campaignErrorText(error);

/**
 * Creates the run of the campaign with its options at the first save, or
 * moves the run the workflow already has to this Document and Project (the
 * same call: the server answers the stored run for a repeated workflow id)
 * and sets the options the run does not show while it is editable. Resolves
 * to `{value, run}` (`value` is the history value) or `{error}` (its text);
 * it never rejects, and never creates a second run.
 */
export const saveDocument = async ({ api, workflowId, draft, options }) => {
    if (!draft) {
        return { error: t("mfDocumentRequired", "Choose a document.") };
    }
    const span = spanError(options.date_start, options.date_end);
    if (span) return { error: span };
    try {
        let run = await api.createRun({
            workflowId,
            documentId: draft.document_id,
            projectId: draft.project_id,
            language: runLanguage(),
            options,
        });
        const changes = editable(run)
            ? changedOptions(run.options, options)
            : null;
        if (changes) run = await api.setOptions(run.id, changes);
        return { value: { ...draft, run_id: run.id }, run };
    } catch (error) {
        return { error: failureText(error) };
    }
};

export const imageNone = () =>
    t(
        "acImageNone",
        "This document has no image: the measurements will be created without a position.",
    );

/** The image line for *views* (a list, one entry per canvas): their number, or that there is none. */
export const imageText = (views) => {
    const line = imageLine(views);
    return line.key === "views"
        ? plural(
              line.count,
              "acImageViews",
              "Document image: {n} view",
              "Document image: {n} views",
          )
        : imageNone();
};

/**
 * The image line of a Document, read once per Document through *store*. With
 * the saved run (*runId*, *api*) the run's own answer is the source: its canvas
 * count. Before the first save, the Document's image state
 * (`api.documentImage`) tells whether it holds an image and its view count;
 * the public manifest is never read. Any failure gives null: the step says
 * nothing and stays usable.
 */
export const loadImageText = async ({ store, documentId, runId, api }) => {
    try {
        if (runId && api) {
            const held = await store.memo(
                `${store.keys.manifest(documentId)}:${runId}`,
                async () => {
                    const answer = await api.documentManifest(runId);
                    return answer.state === "attached" ? answer.views || 0 : 0;
                },
            );
            return imageText(Array.from({ length: held }));
        }
        const image = await store.memo(store.keys.manifest(documentId), () =>
            api.documentImage(documentId),
        );
        if (image.state !== "attached") return imageNone();
        return image.views > 0
            ? imageText(Array.from({ length: image.views }))
            : t("acImageHeld", "This document has an image.");
    } catch {
        return null;
    }
};
