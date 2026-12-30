import arches from "arches";
import Cookies from "js-cookie";

import { shownLanguage } from "../measurement-files/reference";

import {
    createApi,
    createCaller,
    measurementUrls,
    query,
} from "../measurement-files/api";

/**
 * The route bases `templates/arches_urls.htm` publishes for the campaign, and
 * the two measurement ones the campaign shares (the personal dictionary and
 * the document picker). A missing entry throws, never a guessed path.
 */
export const campaignUrls = (source = arches.urls) => {
    const pick = (key) => {
        const url = source && source[`analysis_${key}`];
        if (!url) throw new Error(`arches.urls.analysis_${key} is missing`);
        return url;
    };
    const own = {
        runs: pick("runs"),
        fields: pick("fields"),
        techniques: pick("techniques"),
        settings: pick("settings"),
    };
    const { codes, documents } = measurementUrls(source);
    return {
        ...own,
        ...(source.analysis_document_image
            ? { documentImage: source.analysis_document_image }
            : {}),
        codes,
        documents,
    };
};

const sum = (counts) =>
    Object.entries(counts).reduce(
        (total, [key, n]) =>
            key !== "set_aside" && Number.isFinite(n) ? total + n : total,
        0,
    );

/**
 * The run as every reader of a run (`phase`, `run-store`, `poll`,
 * `delete-batch`) expects it, whatever envelope the server answered in.
 *
 * `GET runs/<id>` answers `{run, counts, rows: {total, ready}, to_decide,
 * limits?}` and becomes `{...run, counts: {...counts, total}, rowTotals,
 * toDecide, limits}`; `total` sums the files per nature, the documents set
 * aside excepted (`counts.set_aside`). `{run}` (create, options) becomes the
 * run alone. A body that already is the run (write, retry, undo) or only a
 * `state` (undo) is copied as it is. `run.rows` stays the run's per-state row
 * counts; keys an answer does not carry are absent, never defaulted.
 */
export const flat = (answer) => {
    if (!answer || typeof answer !== "object") return answer;
    const { run } = answer;
    if (!run || typeof run !== "object") return { ...answer };
    const out = { ...run };
    if (answer.counts) {
        out.counts = { ...answer.counts, total: sum(answer.counts) };
    }
    if (answer.rows) out.rowTotals = answer.rows;
    if (answer.to_decide !== undefined) out.toDecide = answer.to_decide;
    if (answer.progress !== undefined) out.progress = answer.progress;
    if (answer.limits) out.limits = answer.limits;
    return out;
};

/**
 * Client of the campaign API (`views/analysis_batches.py`), built on the
 * measurement client. What the measurement client does with the same route,
 * verb and body is taken from a `createApi` instance on the campaign's bases:
 * `uploadFiles`, `prepare`, `stop`, `fields`, `forgetWorkflow`, `codes`,
 * `saveCode`, `deleteCode`, `documents`, `documentStatus`, and `run`, `write`,
 * `retry`, `undo` whose answer goes through `flat`. The other methods are the
 * campaign's and go through a caller that accepts an empty 2xx (`deleteRow`,
 * `forgetSetting`, 204). `pages` reads the Document's canvases of the run and
 * `place` writes one position per row (`{row, position, point?, folio?,
 * confirm?}`) and checks Component zones (`zones`, `{key: bool}`), the
 * server's answer unchanged. `documentImage` reads the image state of a
 * Document before any run exists (`{state: "attached" | "none", views}`);
 * `documentManifest` reads and
 * `attachManifest` writes the Document's manifest (`{url}` or `{manifest}`);
 * `sendManifestForm` posts a form to Arches' Image Service Manager route
 * (`arches.urls.manifest_manager`) and follows its bytes through `onProgress`.
 * `reportCsvUrl` and `workbookUrl` (the table to fill in, `.xlsx`) are
 * addresses for an `<a download>`: nothing is fetched.
 * `imageUrl` is the address of the private JPEG preview of a deposited image
 * (`?w=256|1024`), for an `<img>`: nothing is fetched.
 * Errors are `ApiError` as in the measurement client.
 * Rows and decisions answer the server's body unchanged; no rule lives here.
 */
export const createCampaignApi = ({
    fetchImpl = (...args) => window.fetch(...args),
    csrfToken = () => Cookies.get("csrftoken") || "",
    urls = campaignUrls(),
    transactionReverseUrl,
} = {}) => {
    const inherited = createApi({
        fetchImpl,
        csrfToken,
        urls: {
            runs: urls.runs,
            codes: urls.codes,
            documents: urls.documents,
            fields: urls.fields,
        },
        transactionReverseUrl,
    });
    const call = createCaller({ fetchImpl, csrfToken, allowEmpty: true });
    const run = (runId, suffix = "") => `${urls.runs}/${runId}${suffix}`;
    const get = (url) => call(url);
    const send = (method, url, json = {}) => call(url, { method, json });
    const shown = (path, params = {}) =>
        `${path}${query({ ...params, lang: shownLanguage() })}`;

    const listFiles = (runId, { page, row, unplaced, aside } = {}) =>
        get(
            run(
                runId,
                `/files${query({
                    page,
                    row,
                    unplaced: unplaced ? 1 : undefined,
                    aside: aside ? 1 : undefined,
                })}`,
            ),
        );

    const flattened =
        (method) =>
        async (...args) =>
            flat(await inherited[method](...args));

    return {
        uploadFiles: inherited.uploadFiles,
        prepare: inherited.prepare,
        stop: inherited.stop,
        fields: inherited.fields,
        forgetWorkflow: inherited.forgetWorkflow,
        codes: inherited.codes,
        saveCode: inherited.saveCode,
        deleteCode: inherited.deleteCode,
        documents: inherited.documents,
        documentStatus: inherited.documentStatus,
        run: flattened("run"),
        write: async (runId) =>
            flat(await send("POST", run(runId, shown("/write")))),
        retry: flattened("retry"),
        undo: flattened("undo"),

        createRun: async ({
            workflowId,
            documentId,
            projectId,
            language,
            options,
        }) =>
            flat(
                await send("POST", urls.runs, {
                    workflow_id: workflowId,
                    document_id: documentId,
                    project_id: projectId || null,
                    language,
                    ...(options === undefined ? {} : { options }),
                }),
            ),
        setOptions: async (runId, options) =>
            flat(await send("PATCH", run(runId, "/options"), options)),

        listFiles,
        allFiles: async (runId, filter = {}) => {
            const first = await listFiles(runId, filter);
            const files = [...first.files];
            for (let page = 2; page <= (first.pages || 1); page += 1) {
                files.push(
                    ...(await listFiles(runId, { ...filter, page })).files,
                );
            }
            return files;
        },
        decideFiles: (runId, action, itemIds, config) =>
            send("POST", run(runId, "/files/decisions"), {
                items: itemIds,
                action,
                ...(config === undefined ? {} : { config }),
            }),
        preview: (runId, itemId) => get(run(runId, `/files/${itemId}/preview`)),
        imageUrl: (runId, itemId, width = 256) =>
            run(runId, `/files/${itemId}/image${query({ w: width })}`),

        rows: (runId) => get(run(runId, shown("/rows"))),
        row: (runId, rowId) =>
            get(run(runId, shown("/rows", { row: rowId, claims: 1 }))),
        addRow: (runId, kind) =>
            send("POST", run(runId, shown("/rows")), kind ? { kind } : {}),
        setCell: (runId, rowId, field, value) =>
            send("PATCH", run(runId, shown(`/rows/${rowId}`)), {
                field,
                value,
            }),
        setCells: (runId, rowIds, field, value) =>
            send("PATCH", run(runId, shown("/rows")), {
                rows: rowIds,
                field,
                value,
            }),
        deleteRow: (runId, rowId) =>
            call(run(runId, `/rows/${rowId}`), { method: "DELETE" }),

        pages: (runId) => get(run(runId, "/pages")),
        documentImage: (documentId) => {
            if (!urls.documentImage) {
                throw new Error(
                    "arches.urls.analysis_document_image is missing",
                );
            }
            return get(urls.documentImage(documentId));
        },
        documentManifest: (runId) => get(run(runId, "/document-manifest")),
        attachManifest: (runId, body) =>
            send("POST", run(runId, "/document-manifest"), body),
        sendManifestForm: (form, { onProgress } = {}) => {
            const url = urls.manifestManager || arches.urls.manifest_manager;
            if (!url)
                throw new Error("arches.urls.manifest_manager is missing");
            return call(url, { method: "POST", form, onProgress });
        },
        place: (runId, items, zones) =>
            send("POST", run(runId, shown("/placements")), {
                items,
                ...(zones && Object.keys(zones).length ? { zones } : {}),
            }),

        toDecide: (runId) =>
            get(run(runId, `/to-decide${query({ lang: shownLanguage() })}`)),
        decide: (runId, { kind, key, action, value, remember, forget }) =>
            send(
                "POST",
                run(runId, `/decisions${query({ lang: shownLanguage() })}`),
                {
                    kind,
                    key,
                    ...(action === undefined ? {} : { action }),
                    ...(value === undefined ? {} : { value }),
                    ...(remember === true ? { remember: true } : {}),
                    ...(forget === true ? { forget: true } : {}),
                },
            ),
        tables: (runId) => get(run(runId, "/tables")),
        targets: (runId) => get(run(runId, "/targets")),

        plan: (runId) => get(run(runId, shown("/plan"))),
        publish: (runId) => send("POST", run(runId, "/publish")),
        report: (runId) =>
            get(run(runId, `/report${query({ lang: shownLanguage() })}`)),
        reportCsvUrl: (runId) => run(runId, "/report?format=csv"),
        workbookUrl: (runId) => run(runId, "/workbook"),

        techniques: (family) =>
            get(
                `${urls.techniques}${query({ family, lang: shownLanguage() })}`,
            ),
        settings: () => get(urls.settings),
        forgetSetting: (kind, key) =>
            call(
                `${urls.settings}/${encodeURIComponent(kind)}/${String(key)
                    .split("/")
                    .map(encodeURIComponent)
                    .join("/")}`,
                { method: "DELETE" },
            ),
    };
};
