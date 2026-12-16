/**
 * Sending side of the Files step: entries from the folder picker or from
 * Dropzone, request planning against the run's limits, chunked sending.
 * Collecting a drop belongs to Dropzone (`mf-files-step.js`).
 */
import { ApiError } from "./api";
import { tooLargeText } from "./messages";
import { byteProgress } from "./upload-progress";

const KIB = 1024;
export const FILE_MARGIN = KIB;
export const REQUEST_MARGIN = 64 * KIB;
export const ZIP_MARGIN = 64 * KIB;

export const isZip = (entry) => /\.zip$/i.test(entry.file.name);

const dirOf = (path) => {
    const at = path.lastIndexOf("/");
    return at < 0 ? "" : path.slice(0, at);
};

/**
 * Entries of the folder picker. A file with a relative path whose name starts
 * with `.` is skipped, as Dropzone skips the hidden files it reads in a
 * dropped folder; a file without a relative path is kept whatever its name.
 */
export const entriesFromInput = (fileList) =>
    Array.from(fileList || [])
        .filter(
            (file) => !(file.webkitRelativePath && file.name.startsWith(".")),
        )
        .map((file) => ({
            file,
            relativeDir: dirOf(file.webkitRelativePath || ""),
        }));

/**
 * Entry of a file Dropzone has collected from a drop. `fullPath`, set for a
 * file read in a dropped folder (`folder/sub/name`), is the only place the
 * folder is kept; a file dropped at the root has none or its bare name.
 */
export const entryOfDropped = (file) => ({
    file,
    relativeDir: dirOf(file.fullPath || ""),
});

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

/** The entries of a chunk whose first byte the browser cannot read. */
const splitReadable = async (chunk) => {
    const good = [];
    const bad = [];
    for (const entry of chunk) {
        const { file } = entry;
        try {
            if (typeof file.slice === "function") {
                const head = file.slice(0, 1);
                if (typeof head.arrayBuffer === "function") {
                    await head.arrayBuffer();
                }
            }
            good.push(entry);
        } catch {
            bad.push(entry);
        }
    }
    return { good, bad };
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
 *
 * A `network` failure may come from a file the browser refuses to read (its
 * bytes, not the server): the first byte of each file of that chunk is read
 * once, the files that cannot be read are listed in `unreadable` and left out,
 * and the rest of the chunk is sent once more.
 *
 * `onBytes({sentBytes, totalBytes})`, when given, follows the bytes: at the
 * start, as each request's body is sent and when each chunk ends (the file
 * bytes of the chunks, the packet in flight counted by the share of its
 * request already sent).
 */
export const sendChunks = async (
    api,
    runId,
    chunks,
    { onProgress, onBytes, shouldStop = () => false } = {},
) => {
    const plan = [...chunks];
    const totalFiles = plan.reduce((n, chunk) => n + chunk.length, 0);
    const accepted = [];
    const rejected = [];
    const unreadable = [];
    let sentFiles = 0;
    let stopped = null;
    let stoppedError = null;
    let done = 0;
    const reportBytes = (fraction = 0, finished = done) => {
        if (!onBytes) return;
        const sizes = plan.map((c) => c.reduce((n, e) => n + e.file.size, 0));
        onBytes(byteProgress(sizes, finished, fraction));
    };
    const attempt = async (chunk) => {
        const zip = chunk.length === 1 && isZip(chunk[0]);
        const options = chunk.alone ? { zip, alone: true } : { zip };
        if (onBytes) {
            options.onProgress = ({ loaded, total }) =>
                reportBytes(total ? loaded / total : 0);
        }
        try {
            return {
                answer: await api.uploadFiles(
                    runId,
                    chunk.map(({ file, relativeDir }) => ({
                        file,
                        path: relativeDir,
                    })),
                    options,
                ),
            };
        } catch (error) {
            if (!(error instanceof ApiError)) throw error;
            return { error };
        }
    };
    reportBytes();
    for (; done < plan.length; done += 1) {
        if (shouldStop()) {
            stopped = "step_left";
            break;
        }
        let chunk = plan[done];
        const planned = chunk.length;
        let outcome = await attempt(chunk);
        if (outcome.error && outcome.error.reason === "network") {
            const { good, bad } = await splitReadable(chunk);
            if (bad.length) {
                unreadable.push(...bad.map(({ file }) => file.name));
                chunk = good;
                plan[done] = good;
                outcome = good.length ? await attempt(good) : { answer: {} };
            }
        }
        if (outcome.error) {
            const { error } = outcome;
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
        } else {
            accepted.push(...(outcome.answer.accepted || []));
            rejected.push(...(outcome.answer.rejected || []));
        }
        sentFiles += planned;
        reportBytes(0, done + 1);
        if (onProgress) {
            onProgress({
                sentFiles,
                totalFiles,
                chunksDone: done + 1,
                chunks: plan.length,
            });
        }
    }
    const unsent = stopped
        ? plan.slice(done).flatMap((c) => c.map((e) => e.file.name))
        : [];
    return { accepted, rejected, unreadable, unsent, stopped, stoppedError };
};
