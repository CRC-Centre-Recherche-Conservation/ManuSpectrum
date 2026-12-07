/**
 * The technique pencil of the Review step: who gets it, what the picker lists
 * and what the screen says. The right is the server's (`technique_editable`
 * of the analyses answer); nothing here decides it.
 */
import { t, tv } from "utils/i18n";
import { foldText } from "utils/measurement-files/displays";

/** The ids of the analyses whose technique the person may change now. */
export const editableIds = (answer) =>
    new Set(
        ((answer && answer.analyses) || [])
            .filter((analysis) => analysis.technique_editable === true)
            .map((analysis) => analysis.id),
    );

/** Whether a table row (of an unlocked review) carries the pencil: its analysis is one of `ids`. */
export const showsPencil = (row, ids, locked) =>
    !locked && Boolean(row.analysis) && ids.has(row.analysis.id);

/** The accessible name of the pencil. */
export const pencilLabel = (name) =>
    tv("mfTechniqueChangeOf", "Change the technique of {name}", { name });

/** What the picker opens on: the analysis and the technique ids it holds now. */
export const techniqueTarget = (card) => ({
    id: card.id,
    name: card.name,
    current: (card.technique && card.technique.ids) || [],
});

/** The items of the list holding every word of `query`, each marked `current` when the analysis holds it. */
export const techniqueOptions = (techniques, query, current) => {
    const words = foldText(query).split(/\s+/).filter(Boolean);
    return (techniques || [])
        .filter((item) => {
            const hay = foldText(item.label);
            return words.every((word) => hay.includes(word));
        })
        .map((item) => ({ ...item, current: current.includes(item.id) }));
};

export const techniqueTitle = (name) =>
    tv("mfTechniqueTitle", "Technique of {name}", { name });

export const techniqueNote = () =>
    t(
        "mfTechniqueNote",
        "The technique changes for the whole analysis, here and everywhere on the site. To go back, choose the previous technique again; the decisions made before this change can no longer be removed.",
    );

export const techniqueToast = (name, label) =>
    tv("mfTechniqueToast", "Technique changed: {name} → {label}", {
        name,
        label,
    });
