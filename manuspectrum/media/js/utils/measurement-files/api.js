import arches from "arches";
import Cookies from "js-cookie";

export class ApiError extends Error {
    constructor(status, reason, message = "") {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.reason = reason;
    }
}

/**
 * The three route bases `templates/arches_urls.htm` publishes. A missing entry
 * is a template fault and throws, rather than calling a guessed path.
 */
export const measurementUrls = (source = arches.urls) => {
    const pick = (key) => {
        const url = source && source[`measurement_${key}`];
        if (!url) throw new Error(`arches.urls.measurement_${key} is missing`);
        return url;
    };
    return {
        runs: pick("runs"),
        codes: pick("codes"),
        documents: pick("documents"),
    };
};

export const query = (params = {}) => {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
        if (value !== undefined && value !== null && value !== "") {
            search.set(key, value);
        }
    }
    const text = search.toString();
    return text ? `?${text}` : "";
};

const parse = (text) => {
    try {
        return { body: JSON.parse(text) };
    } catch {
        return null;
    }
};

const failure = (status, text) => {
    const parsed = parse(text);
    const body = parsed && parsed.body;
    const code = body && (body.error || body.reason);
    if (typeof code === "string" && code) {
        const message = body.message;
        return new ApiError(
            status,
            code,
            typeof message === "string" ? message : "",
        );
    }
    if (status === 404) return new ApiError(status, "gone");
    if (status === 403) return new ApiError(status, "forbidden");
    return new ApiError(status, `http_${status}`);
};

/**
 * One request over `XMLHttpRequest`, the only way to follow the bytes of an
 * upload: resolves to `{ok, status, text}` as the `fetch` path does, calls
 * `onProgress({loaded, total})` (`total` 0 when unknown) and rejects on a
 * transport failure.
 */
const sendWithProgress = (xhr, url, { method, headers, body }, onProgress) =>
    new Promise((resolve, reject) => {
        xhr.open(method, url);
        for (const [name, value] of Object.entries(headers)) {
            xhr.setRequestHeader(name, value);
        }
        xhr.upload.onprogress = (event) =>
            onProgress({
                loaded: event.loaded,
                total: event.lengthComputable ? event.total : 0,
            });
        xhr.onload = () =>
            resolve({
                ok: xhr.status >= 200 && xhr.status < 300,
                status: xhr.status,
                text: xhr.responseText,
            });
        xhr.onerror =
            xhr.onabort =
            xhr.ontimeout =
                () => reject(new Error("network"));
        xhr.send(body);
    });

/**
 * The request function every client of the lab-workflow API shares:
 * `call(url, {method = "GET", json, form, onProgress})` resolves to the parsed
 * body or throws `ApiError` (see `createApi`). `allowEmpty` makes a 204, or a
 * 2xx with an empty body, resolve to `null`; without it such an answer is
 * `bad_response`. With `onProgress` the same request (headers, body,
 * credentials) goes through `XMLHttpRequest` and reports
 * `{loaded, total}` as its body is sent.
 */
export const createCaller = ({
    fetchImpl = (...args) => window.fetch(...args),
    xhrFactory = () => new XMLHttpRequest(),
    csrfToken = () => Cookies.get("csrftoken") || "",
    allowEmpty = false,
} = {}) => {
    return async (url, { method = "GET", json, form, onProgress } = {}) => {
        const headers = { Accept: "application/json" };
        let body;
        if (method !== "GET") headers["X-CSRFToken"] = csrfToken();
        if (json !== undefined) {
            headers["Content-Type"] = "application/json";
            body = JSON.stringify(json);
        } else if (form) {
            body = form;
        }
        let response;
        let text;
        try {
            if (onProgress) {
                response = await sendWithProgress(
                    xhrFactory(),
                    url,
                    { method, headers, body },
                    onProgress,
                );
                text = response.text;
            } else {
                response = await fetchImpl(url, {
                    method,
                    headers,
                    body,
                    credentials: "same-origin",
                });
                text = await response.text();
            }
        } catch {
            throw new ApiError(0, "network");
        }
        if (!response.ok) throw failure(response.status, text);
        if (allowEmpty && (response.status === 204 || text === "")) {
            return null;
        }
        const parsed = parse(text);
        if (!parsed) throw new ApiError(response.status, "bad_response");
        return parsed.body;
    };
};

/**
 * Client of the measurement-files API (bases from `arches.urls`). Every method resolves to the parsed
 * body (200 and 202 alike: `state` tells them apart) or throws `ApiError`
 * whose `reason` is the server's `error` code (or the `reason` of a route that
 * sends no `error`) and `message` its text in the
 * run's language (empty when absent), else `gone` (404), `forbidden`
 * (403), `network` (fetch rejected), `bad_response` (2xx that is not JSON) or
 * `http_<status>`. No rule lives here beyond the wire format.
 */
export const createApi = ({
    fetchImpl = (...args) => window.fetch(...args),
    xhrFactory,
    csrfToken = () => Cookies.get("csrftoken") || "",
    urls = measurementUrls(),
    transactionReverseUrl,
}) => {
    const call = createCaller({ fetchImpl, xhrFactory, csrfToken });
    const run = (runId, suffix = "") => `${urls.runs}/${runId}${suffix}`;
    const get = (url) => call(url);
    const post = (url, json = {}) => call(url, { method: "POST", json });

    const items = (runId, params) => get(run(runId, `/items${query(params)}`));

    const everyPage = async (runId, params) => {
        const first = await items(runId, { ...params, page: 1 });
        const rows = [...first.items];
        for (let page = 2; page <= (first.pages || 1); page += 1) {
            rows.push(...(await items(runId, { ...params, page })).items);
        }
        return { first, items: rows };
    };

    return {
        createRun: ({ workflowId, documentId, projectId, language }) =>
            post(urls.runs, {
                workflow_id: workflowId,
                document_id: documentId,
                project_id: projectId,
                language,
            }),
        run: (runId, { with: extras = [] } = {}) =>
            get(run(runId, query({ with: extras.join(",") }))),
        listFiles: (runId) => get(run(runId, "/files")),
        uploadFiles: (
            runId,
            entries,
            { zip = false, alone = false, onProgress } = {},
        ) => {
            const form = new FormData();
            for (const { file, path } of entries) {
                form.append("files", file);
                form.append("paths", path || "");
            }
            const flag = zip ? "?zip=1" : alone ? "?alone=1" : "";
            return call(run(runId, `/files${flag}`), {
                method: "POST",
                form,
                onProgress,
            });
        },
        removeItems: (runId, { itemIds = [], fileIds = [] } = {}) =>
            post(run(runId, "/remove"), {
                item_ids: itemIds,
                file_ids: fileIds,
            }),
        stored: (runId) => get(run(runId, "/stored")),
        selectStored: (runId, fileIds) =>
            post(run(runId, "/stored"), { file_ids: fileIds }),
        prepare: (runId) => post(run(runId, "/prepare")),

        items,
        allItems: async (runId, params = {}) =>
            (await everyPage(runId, params)).items,
        reviewItems: async (runId, params = {}) => {
            const all = await everyPage(runId, params);
            return {
                items: all.items,
                ready_to_write: all.first.ready_to_write,
                last_action: all.first.last_action ?? null,
            };
        },
        causes: (runId) => get(run(runId, "/causes")),
        analyses: (runId, params = {}) =>
            get(run(runId, `/analyses${query(params)}`)),
        decide: (runId, action, itemIds, params = {}) =>
            post(run(runId, "/decisions"), {
                action,
                item_ids: itemIds,
                params,
            }),
        decideCause: (runId, action, cause, params = {}) =>
            post(run(runId, "/decisions"), { action, cause, params }),
        setAsideAllPending: (runId) =>
            post(run(runId, "/decisions"), {
                action: "set_aside",
                all_pending: true,
            }),
        decisions: (runId) => get(run(runId, "/decisions")),
        undoDecision: (runId, target) =>
            post(run(runId, "/decisions/undo"), target || {}),
        preview: (runId, itemId) => get(run(runId, `/items/${itemId}/preview`)),

        write: (runId) => post(run(runId, "/write")),
        retry: (runId) => post(run(runId, "/retry")),
        stop: (runId) => post(run(runId, "/stop")),
        undo: (runId) => post(run(runId, "/undo")),

        codes: () => get(urls.codes),
        saveCode: (code, family) => post(urls.codes, { code, family }),
        deleteCode: (code) =>
            call(`${urls.codes}?code=${encodeURIComponent(code)}`, {
                method: "DELETE",
            }),
        documents: ({ project, q, holding } = {}) =>
            get(`${urls.documents}${query({ project, q, holding })}`),
        documentStatus: (documentId, { project } = {}) =>
            get(`${urls.documents}/${documentId}/status${query({ project })}`),

        fields: async () => {
            const url =
                urls.fields || (arches.urls && arches.urls.analysis_fields);
            if (!url) throw new Error("arches.urls.analysis_fields is missing");
            return get(url);
        },

        forgetWorkflow: (workflowId) => post(transactionReverseUrl(workflowId)),
    };
};
