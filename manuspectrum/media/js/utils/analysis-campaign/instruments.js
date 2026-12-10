import { plural } from "../measurement-files/messages";
import { familyKeys, techniqueItems } from "../measurement-files/reference";

/** The family a technique cell stands for: its list item's family, else the family key it holds. */
export const familyOfValue = (value) => {
    if (typeof value !== "string") return null;
    const item = techniqueItems().find((entry) => entry.id === value);
    return item ? item.family : value;
};

/** The families the rows hold, once each, in the server's order (the ones it names; all of them when it named none). */
export const familiesOf = (rows) => {
    const present = new Set();
    for (const row of rows || []) {
        const family = familyOfValue(
            row.cells && row.cells.technique && row.cells.technique.value,
        );
        if (family) present.add(family);
    }
    const known = familyKeys();
    return known.length
        ? known.filter((family) => present.has(family))
        : [...present];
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
