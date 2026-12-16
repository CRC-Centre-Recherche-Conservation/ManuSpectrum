import { cellOf, inputOf, valueToSend } from "./cells";

/** The fields « Add a measurement like this one » carries over: never the code, never the files. */
export const LIKE_FIELDS = [
    "date",
    "folio",
    "point",
    "word",
    "technique",
    "note",
];

/**
 * The value of *field* in the row of *view*, in the shape `PATCH rows` takes,
 * or `null` when the row holds nothing to copy (an empty cell, or a date the
 * sources have not settled: sending `null` would remove the target's own
 * typed value).
 */
export const fillValue = (field, view) =>
    valueToSend(field, inputOf(field, cellOf(view.row, field)));

/**
 * What « Copy the first row to the others » does with a selection:
 * `{source, targets}`, or null when there is nothing to copy. It takes at
 * least two checked rows; the first in the order *ordered* (every row view as
 * the table shows them) is the model, read only (a created row may be one).
 * The targets are the other checked rows that are not `fixed`.
 */
export const fillPlan = (selected, ordered) => {
    const place = (view) => ordered.findIndex((other) => other.id === view.id);
    const checked = [...(selected || [])].sort((a, b) => place(a) - place(b));
    if (checked.length < 2) return null;
    const [source, ...rest] = checked;
    const targets = rest.filter((view) => !view.fixed);
    return targets.length ? { source, targets } : null;
};

/** `[{field, value}]`: the values of *view*'s row that « Add a measurement like this one » types into the new row. */
export const likeValues = (view) =>
    LIKE_FIELDS.map((field) => ({
        field,
        value: fillValue(field, view),
    })).filter((entry) => entry.value !== null);

const REPLACED_DEGREES = ["read", "deduced"];

/**
 * What writing *value* into *field* of *targets* would do:
 * `{value, changing, same, replaced}`. `value` is what is written (`null`
 * when there is none), `changing` the targets whose value differs, `same`
 * how many already hold it, `replaced` how many of the changing ones hold a
 * value read from a file (a typed value is the person's own).
 */
export const valueChanges = (field, value, targets) => {
    if (value === null) return { value, changing: [], same: 0, replaced: 0 };
    const key = JSON.stringify(value);
    const changing = [];
    let same = 0;
    for (const view of targets) {
        if (JSON.stringify(fillValue(field, view)) === key) same += 1;
        else changing.push(view);
    }
    const replaced = changing.filter((view) => {
        const cell = view.row.cells && view.row.cells[field];
        return (
            cell &&
            REPLACED_DEGREES.includes(cell.degree) &&
            fillValue(field, view) !== null
        );
    }).length;
    return { value, changing, same, replaced };
};

/** What copying the first row to the others in *field* would do from *source* to *targets* (`valueChanges` of the source's value). */
export const fillChanges = (field, source, targets) =>
    valueChanges(field, source ? fillValue(field, source) : null, targets);
