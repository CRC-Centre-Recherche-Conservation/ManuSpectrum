import arches from "arches";

import { t, tv } from "../i18n";
import { errorText, plural } from "./messages";
import { pct, phase } from "./run-state";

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
        "This import no longer exists on the server. Use « Delete » (top right) to close this workflow, then start a new one.",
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
              "First {n} by name: type part of the name to narrow the list",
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
    holding,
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
            ...(holding ? { holding } : {}),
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

const analyses = (n) => plural(n, "mfAnalyses", "{n} analysis", "{n} analyses");

/**
 * The parts of a set of four counts, `{tone, text, alone}` in the order of the
 * bar: raw and CSV, raw without CSV, CSV without raw, no file. A zero count is
 * left out. `tone` names the colour of the part in the bar, `alone` words it
 * without its count.
 */
const storedParts = (counts) =>
    [
        {
            tone: "complete",
            n: counts.complete,
            text: ["mfStoredComplete", "{n} with raw file and CSV"],
            alone: ["mfStoredAllComplete", "raw file and CSV"],
        },
        {
            tone: "raw",
            n: counts.raw_without_csv,
            text: ["mfStoredNoCsv", "{n} with raw file but no CSV"],
            alone: ["mfStoredAllNoCsv", "raw file but no CSV"],
        },
        {
            tone: "csv",
            n: counts.csv_only,
            text: ["mfStoredCsvOnly", "{n} with CSV but no raw file"],
            alone: ["mfStoredAllCsvOnly", "CSV but no raw file"],
        },
        {
            tone: "none",
            n: counts.without_file,
            text: ["mfStoredEmpty", "{n} with no file"],
            alone: ["mfStoredNothing", "none attached"],
        },
    ]
        .filter((part) => part.n)
        .map(({ tone, n, text, alone }) => ({
            tone,
            text: tv(text[0], text[1], { n }),
            alone: t(alone[0], alone[1]),
        }));

/** A technique's row: its count says how many when all are in one state. */
const storedText = (counts) => {
    const parts = storedParts(counts);
    if (parts.length === 1) return parts[0].alone;
    return parts.map((part) => part.text).join(", ");
};

/** The sentence of the card when the counts have no parts to show. */
const summaryOf = (total, status) => {
    if (!total) {
        return t(
            "mfStoredNoAnalysis",
            "No analysis is proposed for this document.",
        );
    }
    if ((status.without_file || 0) === total) {
        return plural(
            total,
            "mfStoredNone",
            "The only analysis has no file yet.",
            "None of the {n} analyses has a file yet.",
        );
    }
    return null;
};

/**
 * The status card of step 1 from `GET documents/<id>/status`: one sentence
 * or the coloured parts of the whole document, the bar (a share without a file
 * is its empty end), one row per technique, and the other Projects of
 * the Document. With a Project they are « Also studied by »; the server lists
 * every Project of a Document studied by several when there is none,
 * « Studied by N projects ».
 */
export const statusCard = (answer, { language, hasProject }) => {
    const status = (answer && answer.document_status) || {};
    const total = status.analyses || 0;
    const summary = summaryOf(total, status);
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
        summary,
        parts: summary ? [] : storedParts(status),
        widths: {
            complete: pct(status.complete || 0, total),
            raw: pct(status.raw_without_csv || 0, total),
            csv: pct(status.csv_only || 0, total),
        },
        convertHint: (status.raw_without_csv || 0) > 0,
        techniques: (status.by_technique || []).map((row) => ({
            label: labelIn(row.label, language),
            analyses: row.analyses || 0,
            stored: storedText(row),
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
