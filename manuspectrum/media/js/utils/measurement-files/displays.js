/**
 * Display (XY renderer configuration) choice for the measurement workflow.
 *
 * A config is the object `GET /renderer/<XY id>` serves: `configid`, `name`,
 * `family` (the server's matching family, `null` when unknown) and `config`
 * (`presetKey`, `display.xAxisLabel`, `display.yAxisLabel`).
 */

const MARGIN = 8;

/**
 * Case- and accent-insensitive form of a text: NFKD, combining marks removed,
 * case-folded, `ß` as `ss` and a final sigma as `σ`. The form the lists,
 * grids and searches of the lab workflows compare in.
 */
export const foldText = (text) =>
    String(text ?? "")
        .normalize("NFKD")
        .replace(/\p{M}/gu, "")
        .toLowerCase()
        .replace(/ß/g, "ss")
        .replace(/ς/g, "σ");

const option = (config) => ({
    configid: config.configid,
    name: config.name,
    family: config.family ?? null,
});

const haystack = (config) =>
    foldText(
        [
            config.name,
            config.family,
            config.config?.display?.xAxisLabel,
            config.config?.display?.yAxisLabel,
        ].join(" "),
    );

/**
 * The configs in four groups, in the order `technique`, `used`, `family`,
 * `others`; each config is in exactly one, the first that claims it.
 * `technique` holds those whose `config.presetKey` is `techniquePreset`,
 * `used` those of `usedIds` (array or Set), `family` those whose family is
 * `fileFamily`. `others` is folded unless `othersOpen`, or a `query`
 * (matched on the folded name, family and axis labels) is typed. Empty groups
 * are dropped; `total` is the group's size.
 */
export const displayGroups = ({
    configs,
    techniquePreset,
    usedIds,
    fileFamily,
    query,
    othersOpen,
}) => {
    const needle = foldText(query).trim();
    const used = new Set(usedIds || []);
    const buckets = { technique: [], used: [], family: [], others: [] };
    for (const config of configs) {
        if (needle && !haystack(config).includes(needle)) continue;
        let key = "others";
        if (techniquePreset && config.config?.presetKey === techniquePreset) {
            key = "technique";
        } else if (used.has(config.configid)) {
            key = "used";
        } else if (fileFamily && config.family === fileFamily) {
            key = "family";
        }
        buckets[key].push(option(config));
    }
    return Object.entries(buckets)
        .filter(([, options]) => options.length)
        .map(([key, options]) => ({
            key,
            options,
            folded: key === "others" && !othersOpen && !needle,
            total: options.length,
        }));
};

/** The options a keyboard walks over: folded groups contribute nothing. */
export const flatOptions = (groups) =>
    groups.filter((group) => !group.folded).flatMap((group) => group.options);

/** The next active index, wrapping around; -1 when there is nothing to walk. */
export const moveActive = (length, index, delta) =>
    length === 0 ? -1 : (((index + delta) % length) + length) % length;

/**
 * Where a menu of `size` opens: below `anchor`, above it when it would cross
 * the bottom margin, and kept 8 px inside `viewport`.
 */
export const menuPosition = (anchor, size, viewport) => {
    let top = anchor.bottom;
    if (top + size.height > viewport.height - MARGIN) {
        top = anchor.top - size.height;
    }
    const left = Math.min(anchor.left, viewport.width - size.width - MARGIN);
    return { top: Math.max(top, MARGIN), left: Math.max(left, MARGIN) };
};
