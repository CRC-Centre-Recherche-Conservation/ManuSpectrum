import arches from "arches";

import { t, tv } from "../i18n";
import { errorText, plural } from "./messages";
import { phase } from "./run-state";

/** Delay before a typed query reaches the server (#428). */
export const DOCUMENT_QUERY_DELAY_MS = 300;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The Document named by `?document=<uuid>` of a location search, else `null`. */
export const documentFromSearch = (search) => {
    const value = new URLSearchParams(search || "").get("document");
    return value && UUID.test(value) ? value.toLowerCase() : null;
};

/**
 * What the pickers start from: the saved value of the step when there is one,
 * else the Document of the URL (its name is read from its status).
 */
export const initialSelection = (saved, search) => {
    if (saved && saved.document_id) {
        return {
            documentId: saved.document_id,
            documentName: saved.document_name || "",
            projectId: saved.project_id || null,
            fromSaved: true,
        };
    }
    const documentId = documentFromSearch(search);
    return {
        documentId,
        documentName: "",
        projectId: null,
        fromSaved: false,
    };
};

/** The value the step would save for the pickers, `null` while no Document is chosen. */
export const draftValue = ({
    workflowId,
    documentId,
    documentName,
    projectId,
}) =>
    documentId
        ? {
              run_id: workflowId,
              document_id: documentId,
              document_name: documentName || "",
              project_id: projectId || null,
          }
        : null;

/** The language code the server stores a run under: `fr-FR` gives `fr`. */
export const runLanguage = (activeLanguage = arches.activeLanguage) =>
    String(activeLanguage || "en").split("-")[0];

/**
 * Creates the run of the batch (or moves the one that has no file yet to this
 * Document and Project). Resolves to `{ value }`, the value kept in the
 * workflow history, or to `{ error }`, its text; it never rejects.
 */
export const saveDocument = async ({ api, workflowId, draft }) => {
    if (!draft) {
        return {
            error: t("mfDocumentRequired", "Choose a document."),
        };
    }
    try {
        const answer = await api.createRun({
            workflowId,
            documentId: draft.document_id,
            projectId: draft.project_id,
            language: runLanguage(),
        });
        return { value: { ...draft, run_id: answer.run.id } };
    } catch (error) {
        return { error: errorText(error) };
    }
};

/** Said when the run of the saved value no longer exists: how to erase the workflow's batch. */
export const documentGoneText = () =>
    t(
        "mfDocumentGone",
        "This batch no longer exists on the server. « Delete », top right, erases it; then start the workflow again.",
    );

/**
 * Whether the Document and Project can still change, from `GET runs/<id>`
 * (or the error of reading it): not once a file was dropped or the run left
 * `collecting`. A run that is gone, or unreadable for now, stays unlocked.
 */
export const lockOf = (runOrError) => {
    const current = phase(runOrError);
    if (current === "gone") return { locked: false, gone: true };
    if (!current) return { locked: false, gone: false };
    const total = (runOrError.counts && runOrError.counts.total) || 0;
    return { locked: current !== "collecting" || total > 0, gone: false };
};

/** « Les 50 premiers par nom… » when the server holds more matches than it listed, else `null`. */
export const documentsMoreHint = (answer) =>
    answer && answer.more
        ? tv(
              "mfDocumentsMore",
              "The first {n} by name: type part of the name",
              { n: (answer.documents || []).length },
          )
        : null;

/**
 * The `ajax` block of the Document picker. `getProject` is read when the
 * query leaves; `onAnswer` sees every answer that is used. A query the picker
 * has abandoned (`abort`) is dropped, answer included.
 */
export const documentsAjax = ({
    api,
    getProject,
    onAnswer = () => {},
    delay = DOCUMENT_QUERY_DELAY_MS,
}) => ({
    delay,
    data: (params) => ({ q: (params && params.term) || "" }),
    transport: (options, success, failure) => {
        let abandoned = false;
        api.documents({
            project: getProject() || undefined,
            q: (options.data && options.data.q) || "",
        }).then(
            (answer) => {
                if (abandoned) return;
                onAnswer(answer);
                success(answer);
            },
            (error) => {
                if (!abandoned) failure(error);
            },
        );
        return {
            abort: () => {
                abandoned = true;
            },
        };
    },
    processResults: (answer) => ({
        results: (answer.documents || []).map((d) => ({
            id: d.id,
            text: d.name,
        })),
    }),
});

/** One text of a language map (`{en: "…", fr: "…"}`): the language, its base, English, no language, then the first. */
export const labelIn = (map, language) => {
    if (typeof map === "string") return map;
    if (!map || typeof map !== "object") return "";
    const base = String(language || "en").split("-")[0];
    for (const key of [language, base, "en", "none", ""]) {
        const found = key !== undefined ? map[key] : undefined;
        const text = Array.isArray(found) ? found[0] : found;
        if (text) return text;
    }
    const first = Object.values(map).find(Boolean);
    return (Array.isArray(first) ? first[0] : first) || "";
};

const pct = (n, total) => `${(total ? (n * 100) / total : 0).toFixed(2)}%`;

const analyses = (n) => plural(n, "mfAnalyses", "{n} analysis", "{n} analyses");

/**
 * The status card of step 1 from `GET documents/<id>/status`: the counts and
 * the bar (shares of all the analyses), one row per technique, and the other
 * Projects of the Document. With a Project they are « Also studied by »; the
 * server lists every Project of a Document studied by several when there is
 * none, « Studied by N projects ».
 */
export const statusCard = (answer, { language, hasProject }) => {
    const status = (answer && answer.document_status) || {};
    const total = status.analyses || 0;
    const complete = status.complete || 0;
    const raw = status.raw_without_csv || 0;
    const none = status.without_file || 0;
    const csvOnly = status.csv_only || 0;
    const others = (status.other_projects || []).map((p) => ({
        id: p.project_id,
        name: p.name,
        text: `${p.name} (${analyses(p.analyses || 0)})`,
    }));
    let studiedBy = null;
    if (others.length) {
        studiedBy = hasProject
            ? { text: t("mfStudiedAlso", "Also studied by:") }
            : {
                  text: plural(
                      others.length,
                      "mfStudiedBy",
                      "Studied by {n} project:",
                      "Studied by {n} projects:",
                  ),
              };
    }
    return {
        total,
        totalText: analyses(total),
        complete,
        raw,
        none,
        csvOnly,
        widths: {
            complete: pct(complete, total),
            raw: pct(raw, total),
            none: pct(none, total),
            csvOnly: pct(csvOnly, total),
        },
        techniques: (status.by_technique || []).map((row) => ({
            label: labelIn(row.label, language),
            analyses: row.analyses || 0,
            complete: row.complete || 0,
            raw: row.raw_without_csv || 0,
            none: row.without_file || 0,
            csvOnly: row.csv_only || 0,
        })),
        studiedBy,
        others,
        scopeAll: !hasProject,
    };
};

/**
 * Keeps the answer of the latest request only: `next()` returns a function
 * that says whether its request is still the newest.
 */
export const createLatest = () => {
    let current = 0;
    return () => {
        current += 1;
        const mine = current;
        return () => mine === current;
    };
};

/**
 * Whether the workflow saved its first step, which is what creates the batch:
 * the first step's component holds a saved value naming a `run_id`. *steps* is
 * the workflow's `steps()`; each step's `workflowComponentAbstractLookup()`
 * maps instance names to the persistent components.
 */
export const batchCreated = (steps) => {
    const first = steps && steps[0];
    if (!first) return false;
    return Object.values(first.workflowComponentAbstractLookup()).some(
        (component) => {
            const saved = component.savedData();
            return Boolean(saved && saved.run_id);
        },
    );
};
