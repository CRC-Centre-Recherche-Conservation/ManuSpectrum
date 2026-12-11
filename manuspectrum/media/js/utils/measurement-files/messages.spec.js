import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import {
    CLIENT_CODES,
    actionToast,
    busyText,
    deleteWarning,
    errorText,
    goneText,
    notEditableText,
    notInReviewText,
    notWrittenGroups,
    plural,
    recapLines,
    stayText,
    undoReportLines,
} from "./messages";
import { resetReference, setFields } from "./reference";

beforeEach(() => {
    resetReference();
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
});

describe("plural", () => {
    it("uses the singular for 0 in French, the plural in English", () => {
        mocked.default.activeLanguage = "fr";
        expect(plural(0, "mfX", "{n} file", "{n} files")).toBe("0 file");
        mocked.default.activeLanguage = "en";
        expect(plural(0, "mfX", "{n} file", "{n} files")).toBe("0 files");
        expect(plural(1, "mfX", "{n} file", "{n} files")).toBe("1 file");
    });

    it("reads the One twin from the catalogue and fills the other variables", () => {
        mocked.default.translations = { mfXOne: "{n} fichier ({k})" };
        expect(plural(1, "mfX", "{n} file", "{n} files", { k: "a" })).toBe(
            "1 fichier (a)",
        );
    });
});

describe("errorText", () => {
    it("prefers the server message", () => {
        expect(errorText({ reason: "network", message: "Du serveur." })).toBe(
            "Du serveur.",
        );
    });

    it("reads a row label", () => {
        expect(
            errorText({ name: "a", reason: "duplicate", label: "Déjà là" }),
        ).toBe("Déjà là");
    });

    it("words a client code, from the error or bare", () => {
        for (const code of Object.keys(CLIENT_CODES)) {
            const text = errorText(code);
            expect(text, code).not.toContain("{code}");
            expect(text.length, code).toBeGreaterThan(3);
            expect(errorText({ reason: code, message: "" }), code).toBe(text);
        }
        expect(errorText({ reason: "network" })).toBe(
            "The server could not be reached.",
        );
    });

    it("names an unknown code without message", () => {
        expect(errorText("zz")).toContain("zz");
        expect(errorText({ reason: "items_pending" })).toContain(
            "items_pending",
        );
        expect(errorText(undefined)).toContain("()");
    });

    it("does not show the message of a script error", () => {
        expect(errorText(new Error("x"))).toBe(errorText(""));
    });

    it("does not read a code from the prototype", () => {
        expect(errorText("constructor")).toContain("constructor");
    });
});

describe("texts the page raises itself", () => {
    it("words the review, the editing and the busy batch", () => {
        expect(notInReviewText()).toBe(
            "The import is not at the « Review » step.",
        );
        expect(notEditableText()).toBe("You cannot edit this analysis.");
        expect(busyText("writing")).toContain("in progress");
        expect(busyText("preparing")).toContain("being prepared");
    });
});

describe("deleteWarning", () => {
    it("says nothing was written", () => {
        const run = { summary: { written: { raw_files: 0, csv_files: 0 } } };
        expect(deleteWarning(run)).toContain("Nothing has been attached");
        expect(deleteWarning({})).toContain("Nothing has been attached");
    });

    it("counts the raw and CSV files of the batch", () => {
        const run = { summary: { written: { raw_files: 3, csv_files: 4 } } };
        const text = deleteWarning(run);
        expect(text).toContain("3 raw files");
        expect(text).toContain("4 CSV files");
        expect(text).toContain("only these will be removed");
    });

    it("keeps the singular fragment", () => {
        const run = { summary: { written: { raw_files: 1, csv_files: 0 } } };
        expect(deleteWarning(run)).toContain("1 raw file and");
        expect(deleteWarning(run)).toContain("0 CSV files");
    });
});

describe("the staging duration the server states", () => {
    it("is 30 days until the server says another, in both texts", () => {
        expect(stayText()).toBe(
            "These files are kept in the upload area for 30 days.",
        );
        expect(goneText()).toContain("deleted after 30 days");
        setFields({ staging_days: 14 });
        expect(stayText()).toBe(
            "These files are kept in the upload area for 14 days.",
        );
        expect(goneText()).toContain("deleted after 14 days");
    });
});

describe("goneText", () => {
    it("says only the workflow is erased", () => {
        expect(goneText()).toContain("Only this workflow will be deleted");
    });
});

describe("undoReportLines", () => {
    it("gives one line per non-zero count and names what was kept", () => {
        const lines = undoReportLines({
            removed: 6,
            already_gone: 1,
            kept_modified: [{ name: "a.0", label: "IR09" }],
            not_editable: [],
            failed: 0,
        });
        expect(lines).toHaveLength(3);
        expect(lines[0]).toContain("6 additions removed");
        expect(lines[1]).toContain("1 addition was already gone");
        expect(lines[2]).toContain("a.0 (IR09)");
    });

    it("lists not editable and failed ones, and nothing for an empty report", () => {
        const lines = undoReportLines({
            removed: 0,
            already_gone: 0,
            kept_modified: [],
            not_editable: [{ name: "b.0", label: null }],
            failed: 2,
        });
        expect(lines).toHaveLength(2);
        expect(lines[0]).toContain("b.0");
        expect(lines[0]).not.toContain("(");
        expect(lines[1]).toContain("2 additions could not be removed");
        expect(undoReportLines({})).toEqual([]);
    });
});

describe("recapLines", () => {
    it("says nothing when there is nothing to say", () => {
        expect(recapLines({})).toEqual({ sameFormat: null, displays: "" });
    });

    it("counts the files added next to one of the same format and the displays", () => {
        const out = recapLines({
            same_format: 2,
            displays: { auto: 5, chosen: 0, none: 1 },
        });
        expect(out.sameFormat).toContain("2 files");
        expect(out.displays).toBe(
            "5 with the display of their technique, 1 without a display",
        );
    });
});

describe("actionToast", () => {
    it("gives the changed count and the skipped reasons", () => {
        const text = actionToast("validate", {
            changed: 3,
            skipped: [
                { id: "1", reason: "settled", label: "Settled." },
                { id: "2", reason: "settled", label: "Settled." },
                { id: "3", reason: "paired", label: "Paired." },
            ],
        });
        expect(text).toContain("3 files updated");
        expect(text).toContain("Settled. (2)");
        expect(text).toContain("Paired. (1)");
    });

    it("has no skipped part without skips, and counts codes for validate_codes", () => {
        expect(actionToast("assign", { changed: 1, skipped: [] })).toBe(
            "1 file updated",
        );
        expect(actionToast("validate_codes", { changed: 2 })).toBe(
            "2 codes saved",
        );
    });
});

describe("notWrittenGroups", () => {
    it("groups by cause, reason, then error label, largest group first", () => {
        const rows = [
            { name: "a", cause_label: "Too large" },
            { name: "b", reason_label: "Unreadable", cause_label: "" },
            { name: "c", cause_label: "Too large" },
            { name: "d", error_label: "Write failed" },
            { name: "e", reason_label: "Unreadable" },
            { name: "f", cause_label: "Too large" },
        ];
        expect(notWrittenGroups(rows)).toEqual([
            { label: "Too large", names: ["a", "c", "f"] },
            { label: "Unreadable", names: ["b", "e"] },
            { label: "Write failed", names: ["d"] },
        ]);
    });

    it("keeps first-appearance order for equal sizes and labels the unlabelled", () => {
        const groups = notWrittenGroups([
            { name: "a", cause_label: "B" },
            { name: "b", cause_label: "A" },
            { name: "c" },
        ]);
        expect(groups.map((g) => g.label)).toEqual(["B", "A", "Other reasons"]);
    });
});

describe("notWrittenGroups labelOf", () => {
    it("groups by the label function given, the default unchanged", () => {
        const rows = [
            { name: "a", cause: { label: "Too large" } },
            { name: "b", cause: { label: "Too large" } },
            { name: "c" },
        ];
        const labelOf = (row) => row.cause && row.cause.label;
        expect(notWrittenGroups(rows, labelOf)).toEqual([
            { label: "Too large", names: ["a", "b"] },
            { label: "Other reasons", names: ["c"] },
        ]);
        expect(notWrittenGroups(rows).map((g) => g.label)).toEqual([
            "Other reasons",
        ]);
    });
});
