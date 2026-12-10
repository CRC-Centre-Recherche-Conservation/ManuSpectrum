import { t, tv } from "../i18n";
import { plural } from "../measurement-files/messages";

const count = (value) => (Number.isFinite(value) && value > 0 ? value : 0);

const measuresOf = (rows) => {
    const withReadable = rows
        .map(
            (row) =>
                (row.files || []).filter(
                    (file) =>
                        file.nature === "measure" && file.outcome === "csv",
                ).length,
        )
        .filter((n) => n > 0);
    return {
        files: withReadable.reduce((sum, n) => sum + n, 0),
        measurements: withReadable.length,
        repeats: withReadable.filter((n) => n > 1).length,
    };
};

const rawOf = (rows) =>
    rows.reduce(
        (sum, row) =>
            sum +
            (row.files || []).filter(
                (file) =>
                    file.nature === "measure" && file.outcome === "raw_only",
            ).length,
        0,
    );

const line = (key, n, label, result = "", action = null) => ({
    key,
    count: n,
    label,
    result,
    action,
});

/**
 * « 142 readable spectra → 131 measurements (11 with a repeat) » and the
 * lines like it, from the flat run (`counts` per nature), the rows of the
 * run (`GET rows`, `null` before the first reading) and what the files and
 * tables routes counted: `extra.unplaced` (files of no row), `extra.aside`
 * (the server's set-aside list, the documents set aside included) and
 * `extra.tables` (`GET tables`, which leaves out a removed table: the table line counts
 * those). A nature with no file has no line. Each
 * line is `{key, count, label, result, action}`; `action` (`aside`,
 * `unplaced`) names the files-panel filter that lists the files.
 */
export const natureLines = (run, rows, extra = {}) => {
    const counts = (run && run.counts) || {};
    const placed = rows || [];
    const measures = measuresOf(placed);
    const raw = rawOf(placed);
    const documents = count(counts.set_aside);
    const aside = Math.max(count(extra.aside) - documents, 0);
    const tables = extra.tables || [];
    const tableCount = Array.isArray(extra.tables)
        ? tables.length
        : count(counts.table);
    const recognised = tables.reduce((sum, x) => sum + count(x.recognised), 0);
    const columns = tables.reduce((sum, x) => sum + count(x.total), 0);
    const acquisitions = placed.filter((row) => row.kind === "imaging").length;
    const lines = [];
    if (measures.files) {
        const found = plural(
            measures.measurements,
            "acResultMeasures",
            "{n} measurement",
            "{n} measurements",
        );
        lines.push(
            line(
                "measure",
                measures.files,
                plural(
                    measures.files,
                    "acLineMeasure",
                    "{n} readable spectrum",
                    "{n} readable spectra",
                ),
                measures.repeats
                    ? `${found} (${tv("acResultRepeats", "{n} with a repeat", {
                          n: measures.repeats,
                      })})`
                    : found,
            ),
        );
    }
    if (count(counts.image)) {
        lines.push(
            line(
                "image",
                counts.image,
                plural(
                    counts.image,
                    "acLineImage",
                    "{n} picture",
                    "{n} pictures",
                ),
                acquisitions
                    ? plural(
                          acquisitions,
                          "acResultAcquisitions",
                          "{n} imaging acquisition",
                          "{n} imaging acquisitions",
                      )
                    : "",
            ),
        );
    }
    if (raw) {
        lines.push(
            line(
                "raw",
                raw,
                plural(raw, "acLineRaw", "{n} raw file", "{n} raw files"),
                t("acResultRaw", "joined to their measurement, not read"),
            ),
        );
    }
    if (tableCount) {
        lines.push(
            line(
                "table",
                tableCount,
                plural(tableCount, "acLineTable", "{n} table", "{n} tables"),
                columns
                    ? tv(
                          "acResultColumns",
                          "{recognised} columns recognised out of {total}",
                          { recognised, total: columns },
                      )
                    : "",
            ),
        );
    }
    if (count(counts.annotations)) {
        lines.push(
            line(
                "annotations",
                counts.annotations,
                plural(
                    counts.annotations,
                    "acLineAnnotations",
                    "{n} Annotate-On export",
                    "{n} Annotate-On exports",
                ),
            ),
        );
    }
    if (documents) {
        lines.push(
            line(
                "document",
                documents,
                plural(
                    documents,
                    "acLineDocument",
                    "{n} document dropped",
                    "{n} documents dropped",
                ),
                t("acResultDocuments", "left aside: not read, not kept"),
            ),
        );
    }
    if (aside) {
        lines.push(
            line(
                "aside",
                aside,
                plural(
                    aside,
                    "acLineAside",
                    "{n} file set aside",
                    "{n} files set aside",
                ),
                "",
                "aside",
            ),
        );
    }
    if (count(extra.unplaced)) {
        lines.push(
            line(
                "unplaced",
                extra.unplaced,
                plural(
                    extra.unplaced,
                    "acLineUnplaced",
                    "{n} file in no row",
                    "{n} files in no row",
                ),
                t(
                    "acResultUnplaced",
                    "to join by hand in the table, or to leave",
                ),
                "unplaced",
            ),
        );
    }
    return lines;
};

const filesRead = (run, read) => {
    const total = count(run && run.counts && run.counts.total);
    return read === null || read === undefined
        ? total
        : Math.min(total, count(Number(read)));
};

/** « 38 files read · 12 measurements found »: the files the run holds and the rows it built. */
export const statusLine = (run, rows, read = null) =>
    [
        plural(
            filesRead(run, read),
            "acFilesRead",
            "{n} file read",
            "{n} files read",
        ),
        plural(
            count(rows),
            "acMeasurementsFound",
            "{n} measurement found",
            "{n} measurements found",
        ),
    ].join(" · ");
