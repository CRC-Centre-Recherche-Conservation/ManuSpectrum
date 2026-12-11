import { t, tv } from "../i18n";
import { familyLabel } from "./review-step";

/**
 * What the display cell of a row shows. `kind`: `raw_only` (no CSV, so no
 * display), `na` (nothing to display), `none` (a CSV without display, shown as
 * a warning), `auto` (the technique's), `chosen`, or `reason` (the converter
 * proposed one and says why). `choosable` when the menu may be opened.
 */
export const displayCell = (row) => {
    const display = row.display || {};
    if (row.outcome === "raw_only") {
        return {
            kind: "raw_only",
            text: t("mfDisplayRawOnly", "raw only"),
            title: t(
                "mfDisplayRawOnlyTitle",
                "Raw file only: no CSV, so no display",
            ),
            badge: "",
            choosable: false,
        };
    }
    if (row.outcome !== "csv") {
        return {
            kind: "na",
            text: "—",
            title: "",
            badge: "",
            choosable: false,
        };
    }
    if (!display.config_id) {
        return {
            kind: "none",
            text: t("mfDisplayNone", "no display"),
            title: t(
                "mfDisplayNoneTitle",
                "No display for this file: choose one",
            ),
            badge: "",
            choosable: true,
        };
    }
    const name = display.name || "";
    if (display.source === "technique") {
        return {
            kind: "auto",
            text: name,
            title: name,
            badge: t("mfDisplayAuto", "automatic"),
            choosable: true,
        };
    }
    if (display.source === "converter") {
        return {
            kind: "reason",
            text: name,
            title: name,
            badge: t("mfDisplayNoCalibration", "no calibration"),
            choosable: true,
        };
    }
    return {
        kind: "chosen",
        text: name,
        title: name,
        badge: "",
        choosable: true,
    };
};

const distinct = (values) => [...new Set(values.filter(Boolean))];

/**
 * What the display menu needs from its target `rows`, the whole table
 * (`tableRows`) and the renderer `configs`: `techniquePreset` (the one preset
 * of the targets' techniques, `null` when they differ), `fileFamily` (their
 * one family, `null` when none or several), `usedIds` (displays chosen in
 * the batch), `currentId` (a single target's display) and `techniqueCurrent`
 * (a single target on its technique's display).
 */
export const menuInputs = ({ configs, rows, tableRows }) => {
    const presets = distinct(rows.map((row) => row.technique?.preset));
    const techniquePreset = presets.length === 1 ? presets[0] : null;
    const families = distinct(
        configs
            .filter((config) => presets.includes(config.config?.presetKey))
            .map((config) => config.family),
    );
    const single = rows.length === 1 ? rows[0] : null;
    return {
        techniquePreset,
        fileFamily: families.length === 1 ? families[0] : null,
        usedIds: distinct(
            tableRows
                .filter(
                    (row) =>
                        row.outcome === "csv" &&
                        row.display?.source !== "technique",
                )
                .map((row) => row.display?.config_id),
        ),
        currentId: single?.display?.config_id ?? null,
        techniqueCurrent: Boolean(
            single && single.display?.source === "technique",
        ),
    };
};

/** The rows a display can be applied to: those that write a CSV. */
export const displayTargets = (rows) =>
    rows.filter((row) => row.outcome === "csv");

const GROUP_TITLES = {
    technique: ["mfDisplayGroupTechnique", "Default display of the technique"],
    used: ["mfDisplayGroupUsed", "Used in this import"],
};

/** Heading of a `displayGroups` group; `family` names the family group. */
export const groupHeading = (group, family) => {
    if (group.key === "family") {
        return tv("mfDisplayGroupFamily", "Same family ({family})", {
            family: familyLabel(family || ""),
        });
    }
    if (group.key === "others") {
        return tv("mfDisplayGroupOthers", "Other displays ({n})", {
            n: group.total,
        });
    }
    const entry = GROUP_TITLES[group.key];
    return entry ? t(entry[0], entry[1]) : group.key;
};

/** « Display of this file » / « Display of N files ». */
export const menuHeading = (count) =>
    count === 1
        ? t("mfDisplayMenuOne", "Display of this file")
        : tv("mfDisplayMenuMany", "Display of {n} files", { n: count });

/** The `params` of `apply_display` for a menu choice: `"technique"` or a config id. */
export const applyParams = (choice) =>
    choice === "technique" ? { technique: true } : { config_id: choice };

/** The new configuration's id from what `importer-configuration` hands to `onConfigSaved`; `null` after a delete (no argument). */
export const savedConfigId = (saved) =>
    saved && saved.configid ? saved.configid : null;

/**
 * Closes the create panel once its form has been left. `importer-configuration`
 * reports `showingList` true at construction, then false when the new form
 * opens, then true again after a save, a cancel or a delete: only a `true`
 * that follows a `false` closes the panel. Call the result with each value.
 */
export const createListWatch = () => {
    let editing = false;
    return (showingList) => {
        if (!showingList) {
            editing = true;
            return false;
        }
        return editing;
    };
};

/** The box of the display menu, as `menuPosition` places it. */
export const MENU_SIZE = { width: 300, height: 360 };

/** The `apply_display` choice of an option: the technique's group applies « the technique's display », any other its configuration. */
export const optionChoice = (groupKey, option) =>
    groupKey === "technique" ? "technique" : option.configid;

/** Whether a row has something to preview: a CSV it writes, or a raw file the facts describe. */
export const canPreview = (row) =>
    row.outcome === "csv" || row.outcome === "raw_only";

/**
 * The lines of the display menu from its `groups` (`displayGroups`): heading,
 * fold state and options with their running `index` and `id` (`<prefix><n>`).
 * An option is `current` for the target's display, and every option of the
 * technique group when the target already follows its technique's display
 * (`inputs.techniqueCurrent`). The « others » group folds only without a
 * search `query`.
 */
export const menuLines = (groups, inputs, { query, idPrefix }) => {
    let index = 0;
    return groups.map((group) => ({
        key: group.key,
        heading: groupHeading(group, inputs.fileFamily),
        foldable: group.key === "others" && !query.trim(),
        folded: group.folded,
        options: group.folded
            ? []
            : group.options.map((option) => {
                  const at = index++;
                  return {
                      index: at,
                      id: `${idPrefix}${at}`,
                      name: option.name,
                      choice: optionChoice(group.key, option),
                      current:
                          group.key === "technique"
                              ? inputs.techniqueCurrent ||
                                option.configid === inputs.currentId
                              : option.configid === inputs.currentId,
                      auto: group.key === "technique",
                  };
              }),
    }));
};

/** The option the menu opens on: the current one, else the first. */
export const startIndex = (lines) =>
    Math.max(
        lines.flatMap((line) => line.options).findIndex((o) => o.current),
        0,
    );
