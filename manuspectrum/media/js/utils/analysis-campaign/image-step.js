import { t } from "../i18n";
import { stepNote } from "./grid";
import { stateOf } from "./image-list";

const WAITING = ["collecting", "preparing"];

/**
 * What to tell a reader who cannot place the measurements (`whereTo` of
 * `run.js` for the step `image`): the table's note (`stepNote`), worded for
 * this step while the files are not read. `null` when the step is shown.
 */
export const imageNote = (where) => {
    const note = stepNote(where);
    if (note && WAITING.includes(note.key)) {
        return {
            ...note,
            text: t(
                "acImageNoteWaiting",
                "Your files have not been read yet: this step opens when they are.",
            ),
        };
    }
    return note;
};

/** The value of the step in the workflow's history: the run and what its rows still need. */
export const imageValue = (runId, rows) => {
    const states = (rows || []).map(stateOf);
    return {
        run_id: runId,
        rows: states.length,
        to_place: states.filter((state) => state === "to_place").length,
        to_check: states.filter((state) => state === "to_check").length,
    };
};
