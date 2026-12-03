import { ApiError } from "./api";
import { tooLargeText } from "./messages";

const KIB = 1024;
export const FILE_MARGIN = KIB;
export const REQUEST_MARGIN = 64 * KIB;
export const ZIP_MARGIN = 64 * KIB;

export const isZip = (entry) => /\.zip$/i.test(entry.file.name);

const dirOf = (path) => {
    const at = path.lastIndexOf("/");
    return at < 0 ? "" : path.slice(0, at);
};

export const entriesFromInput = (fileList) =>
    Array.from(fileList || [], (file) => ({
        file,
        relativeDir: dirOf(file.webkitRelativePath || ""),
    }));

const fileOf = (entry) =>
    new Promise((resolve, reject) => entry.file(resolve, reject));

const readAll = async (reader) => {
    const found = [];
    for (;;) {
        const batch = await new Promise((resolve, reject) =>
            reader.readEntries(resolve, reject),
        );
        if (!batch.length) return found;
        found.push(...batch);
    }
};

const walk = async (entry, dir, out) => {
    if (entry.isFile) {
        out.push({ file: await fileOf(entry), relativeDir: dir });
    } else if (entry.isDirectory) {
        const here = dir ? `${dir}/${entry.name}` : entry.name;
        for (const child of await readAll(entry.createReader())) {
            await walk(child, here, out);
        }
    }
};

/**
 * Entries of a drop. Every `webkitGetAsEntry()` is taken before the first
 * `await`: the browser empties the item list once the event handler returns.
 */
export const entriesFromDrop = async (items) => {
    const roots = [];
    for (const item of Array.from(items || [])) {
        const entry =
            typeof item.webkitGetAsEntry === "function"
                ? item.webkitGetAsEntry()
                : null;
        if (entry) roots.push(entry);
    }
    const out = [];
    for (const root of roots) await walk(root, "", out);
    return out;
};

/**
 * Splits entries into requests. The server compares `Content-Length`, which
 * is the file bytes plus the multipart framing and the `paths` fields, with
 * `request_bytes` / `zip_bytes`: a margin of 1 KiB per file and 64 KiB per
 * request (64 KiB for a ZIP) is kept under each limit. A ZIP travels alone.
 *
 * `limits.file_bytes` is a number, or a function of the entry for a workflow
 * whose limit depends on the file. `limits.alone_bytes(entry)` (optional) is
 * the size up to which a non-ZIP entry too big for a shared request may travel
 * alone (0: it may not); such a chunk carries `alone: true`. An entry over its
 * own `file_bytes` is refused either way.
 */
export const planChunks = (entries, limits) => {
    const chunks = [];
    const refused = [];
    const budget = limits.request_bytes - REQUEST_MARGIN;
    let current = [];
    let bytes = 0;
    const flush = () => {
        if (current.length) chunks.push(current);
        current = [];
        bytes = 0;
    };
    for (const entry of entries) {
        const { size, name } = entry.file;
        if (isZip(entry)) {
            if (size > limits.zip_bytes - ZIP_MARGIN) {
                refused.push({
                    name,
                    reason: "too_large",
                    label: tooLargeText(),
                });
            } else {
                flush();
                chunks.push([entry]);
            }
            continue;
        }
        const cost = size + FILE_MARGIN;
        const own =
            typeof limits.file_bytes === "function"
                ? limits.file_bytes(entry)
                : limits.file_bytes;
        const aloneBytes = limits.alone_bytes ? limits.alone_bytes(entry) : 0;
        if (
            size <= own &&
            cost > budget &&
            size + REQUEST_MARGIN <= aloneBytes
        ) {
            flush();
            const lone = [entry];
            lone.alone = true;
            chunks.push(lone);
            continue;
        }
        if (size > own || cost > budget) {
            refused.push({
                name,
                reason: "too_large",
                label: tooLargeText(),
            });
            continue;
        }
        if (current.length >= limits.request_files || bytes + cost > budget) {
            flush();
        }
        current.push(entry);
        bytes += cost;
    }
    flush();
    return { chunks, refused };
};

/**
 * Sends the chunks one after the other. A chunk the server refuses as a
 * whole for its size (`request_too_large`) or as a bad ZIP (`zip_*`) is
 * rejected file by file and sending goes on; any other failure (a 400 such
 * as `paths_mismatch`, `run_not_collecting`, `network`, `forbidden`, `gone`)
 * stops it (`stopped` is its code, `stoppedError` the `ApiError`, `null` for
 * `step_left`) and the names not sent are listed in `unsent`. `shouldStop()` is
 * asked before each chunk: true stops with `step_left` (the step that sends
 * was left, nobody follows the upload any more).
 */
export const sendChunks = async (
    api,
    runId,
    chunks,
    { onProgress, shouldStop = () => false } = {},
) => {
    const totalFiles = chunks.reduce((n, chunk) => n + chunk.length, 0);
    const accepted = [];
    const rejected = [];
    let sentFiles = 0;
    let stopped = null;
    let stoppedError = null;
    let done = 0;
    for (; done < chunks.length; done += 1) {
        if (shouldStop()) {
            stopped = "step_left";
            break;
        }
        const chunk = chunks[done];
        const zip = chunk.length === 1 && isZip(chunk[0]);
        const options = chunk.alone ? { zip, alone: true } : { zip };
        try {
            const answer = await api.uploadFiles(
                runId,
                chunk.map(({ file, relativeDir }) => ({
                    file,
                    path: relativeDir,
                })),
                options,
            );
            accepted.push(...(answer.accepted || []));
            rejected.push(...(answer.rejected || []));
        } catch (error) {
            if (!(error instanceof ApiError)) throw error;
            const reason = error.reason;
            if (reason === "request_too_large" || reason.startsWith("zip_")) {
                for (const { file } of chunk) {
                    rejected.push({
                        name: file.name,
                        reason,
                        label: error.message,
                    });
                }
            } else {
                stopped = reason;
                stoppedError = error;
                break;
            }
        }
        sentFiles += chunk.length;
        if (onProgress) {
            onProgress({
                sentFiles,
                totalFiles,
                chunksDone: done + 1,
                chunks: chunks.length,
            });
        }
    }
    const unsent = stopped
        ? chunks.slice(done).flatMap((c) => c.map((e) => e.file.name))
        : [];
    return { accepted, rejected, unsent, stopped, stoppedError };
};
