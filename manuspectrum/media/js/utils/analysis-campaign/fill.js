import { inputOf, valueToSend } from "./cells";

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
    valueToSend(field, inputOf(field, view.row.cells[field]));

/**
 * What « Fill down » does with a selection: `{source, targets}`, or null when
 * there is nothing to fill. *selected* are the selected row views and *ordered*
 * every row view in the order the table shows them. With several rows
 * selected, the first one is the source and the others the targets; with one,
 * the row above it is the source. A row that cannot change (`fixed`) is never
 * a target.
 */
export const fillPlan = (selected, ordered) => {
    const chosen = selected || [];
    let source = null;
    let rest = [];
    if (chosen.length > 1) {
        [source, ...rest] = chosen;
    } else if (chosen.length === 1) {
        const index = ordered.findIndex((view) => view.id === chosen[0].id);
        source = index > 0 ? ordered[index - 1] : null;
        rest = chosen;
    }
    const targets = rest.filter((view) => !view.fixed);
    return source && targets.length ? { source, targets } : null;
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
        const cell = view.row.cells[field];
        return (
            cell &&
            REPLACED_DEGREES.includes(cell.degree) &&
            fillValue(field, view) !== null
        );
    }).length;
    return { value, changing, same, replaced };
};

/** What « Fill down » of *field* would do from *source* to *targets* (`valueChanges` of the source's value). */
export const fillChanges = (field, source, targets) =>
    valueChanges(field, source ? fillValue(field, source) : null, targets);
