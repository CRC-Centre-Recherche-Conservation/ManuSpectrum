import { plural } from "../measurement-files/messages";
import { FAMILY_LABELS } from "../measurement-files/recognised";

const FAMILIES = Object.keys(FAMILY_LABELS);

/** The families the rows hold, once each, in the order of the dictionary (the ones the page names). */
export const familiesOf = (rows) => {
    const present = new Set();
    for (const row of rows || []) {
        const family =
            row.cells && row.cells.technique && row.cells.technique.value;
        if (typeof family === "string") present.add(family);
    }
    return FAMILIES.filter((family) => present.has(family));
};

/** `{family: instrument id}` saved in the run's options. */
export const instrumentsOf = (options) =>
    options && options.instruments && typeof options.instruments === "object"
        ? { ...options.instruments }
        : {};

/**
 * The body of `PATCH options` for the dialog: the instrument chosen for each
 * family present (`chosen`, `{family: id}`), plus the saved ones of the other
 * families, which the dialog does not show and must not lose.
 */
export const instrumentsBody = (families, chosen, saved = {}) => {
    const instruments = {};
    for (const [family, id] of Object.entries(saved)) {
        if (!families.includes(family) && id) instruments[family] = id;
    }
    for (const family of families) {
        if (chosen[family]) instruments[family] = chosen[family];
    }
    return { instruments };
};

/** How many instruments the server left out of what was sent, as a sentence; `""` when none. */
export const droppedText = (sent, saved) => {
    const kept = saved || {};
    const dropped = Object.entries(sent || {}).filter(
        ([family, id]) => kept[family] !== id,
    ).length;
    return dropped
        ? plural(
              dropped,
              "acInstrumentsDropped",
              "{n} instrument could not be used and was left out.",
              "{n} instruments could not be used and were left out.",
          )
        : "";
};
