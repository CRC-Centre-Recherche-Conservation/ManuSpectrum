import { t } from "../i18n";
import { previewSeries } from "./preview";
import { languageCodes, textIn } from "./reference";

/**
 * The stored configuration to draw a preview under: the display's entry of
 * the renderer list (`configs`, already refreshed after a creation), else the
 * one the preview answer carries; `null` when the item has no display.
 */
export const previewConfig = (answer, configs) => {
    const id = answer?.display?.config_id;
    if (!id) return null;
    const listed = configs.find((config) => config.configid === id);
    return listed?.config ?? answer.display.config ?? null;
};

const traces = (series) =>
    series.ys.map((y, index) => ({
        x: series.x,
        y,
        name: series.names[index] || "",
        type: "scatter",
        mode: "lines",
    }));

/**
 * What the preview draws. `{state: "ok", traces, xLabel, yLabel, xReversed,
 * noDisplay}`, or `{state}` with `no_csv` (nothing was staged) or `invalid`
 * (the CSV cannot be drawn under that display). Without a display the CSV is
 * read with the default columns and the axes carry the generic titles
 * (`noDisplay`). `text` holds the page's generic titles `{xAxis, xAxisPoint,
 * yAxis}`.
 */
export const plotOf = ({ csv, config, text = {} }) => {
    const series = previewSeries(csv, config || {}, {
        generatedLabel: text.xAxisPoint || "",
    });
    if (!series.ok) {
        return { state: series.reason === "no_csv" ? "no_csv" : "invalid" };
    }
    return {
        state: "ok",
        traces: traces(series),
        xLabel: series.xLabel || text.xAxis || "",
        yLabel: series.yLabel || text.yAxis || "",
        xReversed: series.xReversed,
        noDisplay: !config,
    };
};

const WARNINGS = {
    calibration_unit_unknown:
        "The file gives calibration points without saying they are in keV: the axis stays in channels.",
    calibration_unit_assumed:
        "The file does not state the unit of its calibration: the energies are taken as keV.",
    no_calibration:
        "The file holds no energy calibration: the axis stays in channels.",
    date_order_unknown:
        "The date is given as written; its day/month order is unknown.",
    detector_jumps_uncorrected:
        "Detector splice steps are not corrected in this spectrum.",
    h2o_compensation_not_applied:
        "The file names a water-vapour compensation; it was not applied to this CSV.",
    grids_differ:
        "The spectra of this file are on different x grids: they are not summed and only the raw file is kept.",
};

const WARNING_KEYS = {
    calibration_unit_unknown: "mfWarnCalibrationUnit",
    calibration_unit_assumed: "mfWarnCalibrationAssumed",
    no_calibration: "mfWarnNoCalibration",
    date_order_unknown: "mfWarnDateOrder",
    detector_jumps_uncorrected: "mfWarnDetectorJumps",
    h2o_compensation_not_applied: "mfWarnH2o",
    grids_differ: "mfWarnGrids",
};

/** The wording of a converter warning code; an unknown code is shown as it came. */
export const warningText = (code) =>
    WARNINGS[code] ? t(WARNING_KEYS[code], WARNINGS[code]) : String(code);

/** « key_name » as « Key name ». */
const humanise = (key) => {
    const words = String(key).replace(/_/g, " ");
    return words.charAt(0).toUpperCase() + words.slice(1);
};

/** The facts of a preview answer as `{label, text}` lines (`value` and its `unit`). */
export const factsView = (facts) =>
    (facts || []).map((fact) => ({
        label: humanise(fact.key),
        text: [fact.value, fact.unit].filter((part) => part).join(" "),
    }));

/** The description in a language, the site's other languages in order when it is missing, `""` when none. */
export const descriptionOf = (description, language) =>
    description ? textIn(description, language) : "";

/** The tab shown first: the page's language when the description has it, else the first language it has. */
export const firstLanguage = (description, pageLanguage) => {
    const base = String(pageLanguage || "").split("-")[0];
    const wanted = languageCodes().includes(base) ? base : languageCodes()[0];
    if (!description || description[wanted]) return wanted;
    return languageCodes().find((code) => description[code]) || wanted;
};

/**
 * The note under the curve: no display, an unreadable CSV, or the cause the
 * reviewer still has to settle for this display.
 */
export const previewNote = ({ plot, row }) => {
    if (plot.state === "no_csv") {
        return t("mfPreviewNoCsv", "No CSV is staged for this file.");
    }
    if (plot.state === "invalid") {
        return t(
            "mfPreviewInvalid",
            "The CSV cannot be drawn with this display: choose another one.",
        );
    }
    if (plot.noDisplay) {
        return t(
            "mfPreviewNoDisplay",
            "No display configuration: the XY viewer will request one. The spectrum is plotted without axis titles.",
        );
    }
    if (
        row &&
        row.cause === "content_vs_display" &&
        row.decision === "pending"
    ) {
        return t(
            "mfPreviewContentVsDisplay",
            "The file says another quantity than this display: check the axes before validating.",
        );
    }
    return "";
};
