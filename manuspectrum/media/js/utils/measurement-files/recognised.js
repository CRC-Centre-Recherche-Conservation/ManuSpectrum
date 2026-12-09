import { t, tv } from "../i18n";

const CLUE_BINARY = ["mfClueBinary", "Binary signature"];
const CLUE_XML = ["mfClueXml", "XML structure"];
const CLUE_TEXT = ["mfClueTextHeader", "Text header"];
const CLUE_COLUMNS = ["mfClueTextColumns", "Text columns"];

const info = (label, clue, reader = true) => ({
    label: [null, label],
    clue,
    reader,
});

/**
 * What the table « Ce qui a été reconnu » says of each format the server
 * names. Labels are product names, shown as written; `clue` is how the
 * format is recognised (a translation key and its English source);
 * `reader: false` marks a format recognised but not converted.
 */
export const FORMAT_INFO = {
    opus: info("OPUS (Bruker)", CLUE_BINARY),
    asd: info("ASD (FieldSpec)", CLUE_BINARY),
    galactic_spc: info("SPC (Galactic)", CLUE_BINARY),
    bruker_spx: info("SPX (Bruker)", CLUE_XML),
    mzxml: info("mzXML", CLUE_XML),
    elio_mca: info("MCA (Elio)", CLUE_TEXT),
    delimited: info("Delimited text", CLUE_COLUMNS),
    amptek_mca: info("MCA (Amptek)", CLUE_TEXT),
    renishaw_wdf: info("WDF (Renishaw WiRE)", CLUE_BINARY, false),
    csv: info("CSV", CLUE_COLUMNS),
};

/** The product name of a format the server names; a format the table does not know keeps its name. */
export const formatLabel = (format) =>
    FORMAT_INFO[format] ? FORMAT_INFO[format].label[1] : format;

export const FAMILY_LABELS = {
    fors: ["mfFamilyFors", "FORS"],
    ftir: ["mfFamilyFtir", "FTIR"],
    xrf: ["mfFamilyXrf", "XRF"],
    raman: ["mfFamilyRaman", "Raman"],
    mass_spec: ["mfFamilyMassSpec", "Mass spectrometry"],
    xrd: ["mfFamilyXrd", "X-ray diffraction"],
    uv_vis: ["mfFamilyUvVis", "UV-visible spectroscopy"],
    libs: ["mfFamilyLibs", "Laser-induced breakdown spectroscopy"],
    luminescence: ["mfFamilyLuminescence", "Luminescence spectroscopy"],
    colorimetry: ["mfFamilyColorimetry", "Colorimetry"],
};

const mostFrequent = (counts) => {
    let best = null;
    for (const [value, n] of counts) {
        if (
            best === null ||
            n > best[1] ||
            (n === best[1] && value < best[0])
        ) {
            best = [value, n];
        }
    }
    return best && best[0];
};

/**
 * Formats of the files read, by count then name, each with its most
 * frequent `content_family`; `notMeasure` counts the files read that are
 * not measurements. Files refused at intake never become items.
 */
export const recognisedRows = (rows) => {
    const byFormat = new Map();
    let notMeasure = 0;
    for (const row of rows) {
        if (row.outcome === "not_measure") {
            notMeasure += 1;
            continue;
        }
        if (!row.format) continue;
        const seen = byFormat.get(row.format) || {
            count: 0,
            families: new Map(),
        };
        seen.count += 1;
        if (row.content_family) {
            seen.families.set(
                row.content_family,
                (seen.families.get(row.content_family) || 0) + 1,
            );
        }
        byFormat.set(row.format, seen);
    }
    const formats = [...byFormat].map(([format, { count, families }]) => ({
        format,
        family: mostFrequent(families),
        count,
    }));
    formats.sort((a, b) => b.count - a.count || (a.format < b.format ? -1 : 1));
    return { formats, notMeasure };
};

const isUploadedCsv = (row) => row.origin === "upload" && row.format === "csv";

/**
 * Rows of « CSV et fichiers non convertis déposés avec les bruts »:
 * `aside` (set aside), `refused` (breaks the CSV contract, `reason` is the
 * server's `reason_label`), `ok` (an uploaded CSV written as it is) and
 * `pair` (a raw file and the CSV beside it, the raw named first).
 */
export const labRows = (rows) => {
    const byId = new Map(rows.map((row) => [row.id, row]));
    const paired = new Set();
    const out = [];
    for (const row of rows) {
        if (row.cause === "lab_csv_set_aside") {
            out.push({ names: [row.name], kind: "aside", reason: "" });
        } else if (row.cause === "csv_contract") {
            out.push({
                names: [row.name],
                kind: "refused",
                reason: row.reason_label || "",
            });
        } else if (row.paired_item_id) {
            if (paired.has(row.id)) continue;
            const other = byId.get(row.paired_item_id);
            paired.add(row.id);
            if (!other) continue;
            paired.add(other.id);
            const [raw, csv] =
                row.format === "csv" ? [other, row] : [row, other];
            out.push({ names: [raw.name, csv.name], kind: "pair", reason: "" });
        } else if (isUploadedCsv(row) && row.decision === "ready") {
            out.push({ names: [row.name], kind: "ok", reason: "" });
        }
    }
    return out;
};

/** `[format, count]` pairs, most frequent first, for « Par format ». */
export const countByFormat = (rows) => {
    const counts = new Map();
    for (const row of rows) {
        if (!row.format) continue;
        counts.set(row.format, (counts.get(row.format) || 0) + 1);
    }
    return [...counts].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1));
};

/**
 * « Ce qui a été reconnu »: one row per format of `GET items` (label, how it
 * is recognised, `reader` false when no converter exists, the technique of
 * its most frequent family or `null`, count) and the files that are not
 * measurements. A format the table does not know keeps the server's name.
 */
export const recognisedTable = (items) => {
    const { formats, notMeasure } = recognisedRows(items);
    return {
        notMeasure,
        rows: formats.map(({ format, family, count }) => {
            const known = FORMAT_INFO[format];
            const label = FAMILY_LABELS[family];
            return {
                format,
                label: formatLabel(format),
                clue: known ? t(known.clue[0], known.clue[1]) : "",
                reader: known ? known.reader : true,
                technique: label ? t(label[0], label[1]) : null,
                count,
            };
        }),
    };
};

const labText = (row) => {
    if (row.kind === "aside") {
        return t(
            "mfLabAside",
            "Set aside: a raw file gets one CSV, our conversion is written.",
        );
    }
    if (row.kind === "refused") {
        return tv("mfLabRefused", "Refused: {reason}", { reason: row.reason });
    }
    if (row.kind === "pair") {
        return t(
            "mfLabPair",
            "Written together, without conversion (no reader for this format).",
        );
    }
    return t("mfLabOk", "CSV checked, written as it is.");
};

/** The rows of `labRows` with the sentence of what will be done. */
export const labView = (rows) =>
    rows.map((row) => ({ ...row, text: labText(row) }));
