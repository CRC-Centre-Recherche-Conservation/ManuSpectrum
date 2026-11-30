/**
 * Preview of a measurement CSV under a stored display, drawn the way the XY
 * card does (`xy-reader.js`: expand the stored configuration, validate, parse,
 * transform).
 */
import XyParser from "../xy-parser";
import {
    applyTransforms,
    deriveAxisLabel,
    deriveXAxisLabel,
    expandStoredConfig,
    seriesRoles,
} from "../xy-transforms";

/** The first `lines` lines of a CSV. */
export const csvExcerpt = (csv, lines = 12) =>
    csv ? csv.split("\n").slice(0, lines).join("\n") : "";

/**
 * `{ok: true, x, ys, names, xLabel, yLabel, xReversed}`, or
 * `{ok: false, reason}` with `reason` one of `no_csv`, `no_display`,
 * `invalid` (refused by `validateContent`, unreadable, or no finite point).
 * `options.generatedLabel` names the x axis of a file that holds intensities
 * only; `options.labels` translates the chain annotations of the y label.
 */
export const previewSeries = (csv, storedConfig, options = {}) => {
    if (!csv) return { ok: false, reason: "no_csv" };
    if (!storedConfig) return { ok: false, reason: "no_display" };
    const invalid = { ok: false, reason: "invalid" };
    const config = expandStoredConfig(storedConfig);
    const validation = XyParser.validateContent(csv, {
        xColumnMode: config.xColumnMode,
        xColumnIndex: config.xColumnIndex,
    });
    if (!validation.valid) return invalid;
    let parsed;
    try {
        parsed = applyTransforms(XyParser.parse(csv, config), config);
    } catch {
        return invalid;
    }
    if (!parsed || !parsed.x?.some(Number.isFinite)) return invalid;
    let ys = parsed.ys || [parsed.y];
    let names = parsed.seriesNames || [""];
    if (parsed.ys) {
        const roles = seriesRoles(parsed, config);
        const keep = parsed.ys.map((_, i) => roles[i] !== "ignore");
        ys = ys.filter((_, i) => keep[i]);
        names = names.filter((_, i) => keep[i]);
    }
    const display = storedConfig.display;
    return {
        ok: true,
        x: parsed.x,
        ys,
        names,
        xLabel: deriveXAxisLabel(
            display?.xAxisLabel,
            config,
            options.generatedLabel || "",
        ),
        yLabel: deriveAxisLabel(display?.yAxisLabel, config, options.labels),
        xReversed: Boolean(display?.xReversed),
    };
};
