import { beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import { ApiError } from "./api";
import {
    createLatest,
    DOCUMENT_QUERY_DELAY_MS,
    documentFromSearch,
    documentsAjax,
    documentsMoreHint,
    draftValue,
    initialSelection,
    labelIn,
    lockOf,
    runLanguage,
    saveDocument,
    statusCard,
} from "./document-step";

const DOC = "0b1c2d3e-0000-4000-8000-000000000001";

beforeEach(() => {
    mocked.default.activeLanguage = "en";
    mocked.default.translations = {};
});

describe("documentFromSearch and initialSelection", () => {
    it("reads a valid uuid, lower-cased, and nothing else", () => {
        expect(documentFromSearch(`?x=1&document=${DOC.toUpperCase()}`)).toBe(
            DOC,
        );
        expect(documentFromSearch("?document=not-a-uuid")).toBeNull();
        expect(documentFromSearch("")).toBeNull();
    });

    it("prefers the saved value to the URL", () => {
        const saved = {
            run_id: "r",
            document_id: "d1",
            document_name: "Name",
            project_id: "p1",
        };
        expect(initialSelection(saved, `?document=${DOC}`)).toEqual({
            documentId: "d1",
            documentName: "Name",
            projectId: "p1",
            fromSaved: true,
        });
    });

    it("prefills the document of the URL when nothing is saved", () => {
        expect(initialSelection(null, `?document=${DOC}`)).toEqual({
            documentId: DOC,
            documentName: "",
            projectId: null,
            fromSaved: false,
        });
        expect(initialSelection(null, "").documentId).toBeNull();
    });
});

describe("draftValue and runLanguage", () => {
    it("is null without a document and carries the four keys with one", () => {
        expect(draftValue({ workflowId: "w", documentId: null })).toBeNull();
        expect(
            draftValue({
                workflowId: "w",
                documentId: "d",
                documentName: "N",
                projectId: undefined,
            }),
        ).toEqual({
            run_id: "w",
            document_id: "d",
            document_name: "N",
            project_id: null,
        });
    });

    it("keeps the base of the active language", () => {
        mocked.default.activeLanguage = "fr-FR";
        expect(runLanguage()).toBe("fr");
        mocked.default.activeLanguage = "en";
        expect(runLanguage()).toBe("en");
    });
});

describe("saveDocument", () => {
    const draft = draftValue({
        workflowId: "w",
        documentId: "d",
        documentName: "N",
        projectId: "p",
    });

    it("creates the run and returns the value with the server's run id", async () => {
        const createRun = vi.fn().mockResolvedValue({ run: { id: "w" } });
        mocked.default.activeLanguage = "fr-FR";
        const result = await saveDocument({
            api: { createRun },
            workflowId: "w",
            draft,
        });
        expect(createRun).toHaveBeenCalledWith({
            workflowId: "w",
            documentId: "d",
            projectId: "p",
            language: "fr",
        });
        expect(result).toEqual({ value: { ...draft, run_id: "w" } });
    });

    it("answers with the text of a server refusal and never rejects", async () => {
        const createRun = vi
            .fn()
            .mockRejectedValue(
                new ApiError(
                    422,
                    "no_editable_analysis",
                    "No analysis of this document can be edited.",
                ),
            );
        const result = await saveDocument({
            api: { createRun },
            workflowId: "w",
            draft,
        });
        expect(result).toEqual({
            error: "No analysis of this document can be edited.",
        });
    });

    it("answers a network failure with its own text", async () => {
        const createRun = vi.fn().mockRejectedValue(new ApiError(0, "network"));
        const result = await saveDocument({
            api: { createRun },
            workflowId: "w",
            draft,
        });
        expect(result.error).toBe("The server could not be reached.");
    });

    it("asks for a document without calling the server", async () => {
        const createRun = vi.fn();
        const result = await saveDocument({
            api: { createRun },
            workflowId: "w",
            draft: null,
        });
        expect(createRun).not.toHaveBeenCalled();
        expect(result).toEqual({ error: "Choose a document." });
    });
});

describe("lockOf", () => {
    it("is open for a collecting run with no file", () => {
        expect(lockOf({ state: "collecting", counts: { total: 0 } })).toEqual({
            locked: false,
            gone: false,
        });
    });

    it("locks once a file was dropped", () => {
        expect(
            lockOf({ state: "collecting", counts: { total: 3 } }).locked,
        ).toBe(true);
    });

    it("locks a run past collecting, even with no file counted", () => {
        for (const state of ["preparing", "review", "written", "undone"]) {
            expect(lockOf({ state, counts: { total: 0 } }).locked).toBe(true);
        }
    });

    it("reports a run that is gone, and keeps an unreadable one open", () => {
        expect(lockOf(new ApiError(404, "gone"))).toEqual({
            locked: false,
            gone: true,
        });
        expect(lockOf(new ApiError(0, "network"))).toEqual({
            locked: false,
            gone: false,
        });
    });
});

describe("documentsMoreHint", () => {
    it("names the number of listed documents when more matched", () => {
        const documents = Array.from({ length: 7 }, (_, i) => ({ id: `${i}` }));
        expect(documentsMoreHint({ documents, more: true })).toBe(
            "First 7 by name: type part of the name to narrow the list",
        );
    });

    it("is null when everything is listed", () => {
        expect(documentsMoreHint({ documents: [], more: false })).toBeNull();
        expect(documentsMoreHint(null)).toBeNull();
    });

    it("reads the French text from the translations", () => {
        mocked.default.translations = {
            mfDocumentsMore:
                "Les {n} premiers par nom : tapez une partie du nom",
        };
        expect(
            documentsMoreHint({ documents: [{ id: "a" }], more: true }),
        ).toBe("Les 1 premiers par nom : tapez une partie du nom");
    });
});

describe("documentsAjax", () => {
    const setup = (answer, project = "p1") => {
        const documents = vi.fn().mockResolvedValue(answer);
        const onAnswer = vi.fn();
        const ajax = documentsAjax({
            api: { documents },
            getProject: () => project,
            onAnswer,
        });
        return { documents, onAnswer, ajax };
    };

    it("waits 300 ms between a keystroke and the request", () => {
        expect(DOCUMENT_QUERY_DELAY_MS).toBe(300);
        expect(setup({ documents: [] }).ajax.delay).toBe(300);
    });

    it("asks the server for the typed text and the project", async () => {
        const { ajax, documents, onAnswer } = setup({
            documents: [{ id: "d", name: "N" }],
            more: false,
        });
        const options = { data: ajax.data({ term: "ms 1" }) };
        const success = vi.fn();
        ajax.transport(options, success, vi.fn());
        await Promise.resolve();
        expect(documents).toHaveBeenCalledWith({ project: "p1", q: "ms 1" });
        expect(success).toHaveBeenCalledTimes(1);
        expect(onAnswer).toHaveBeenCalledTimes(1);
    });

    it("sends no project when none is chosen", () => {
        const { ajax, documents } = setup({ documents: [] }, null);
        ajax.transport({ data: ajax.data({}) }, vi.fn(), vi.fn());
        expect(documents).toHaveBeenCalledWith({ project: undefined, q: "" });
    });

    it("passes the holding it was built with", () => {
        const documents = vi.fn().mockResolvedValue({ documents: [] });
        const ajax = documentsAjax({
            api: { documents },
            getProject: () => null,
            holding: "any",
        });
        ajax.transport({ data: ajax.data({}) }, vi.fn(), vi.fn());
        expect(documents).toHaveBeenCalledWith({
            project: undefined,
            q: "",
            holding: "any",
        });
    });

    it("drops the answer of an abandoned query", async () => {
        const { ajax, onAnswer } = setup({ documents: [] });
        const success = vi.fn();
        const request = ajax.transport(
            { data: ajax.data({ term: "a" }) },
            success,
            vi.fn(),
        );
        request.abort();
        await Promise.resolve();
        await Promise.resolve();
        expect(success).not.toHaveBeenCalled();
        expect(onAnswer).not.toHaveBeenCalled();
    });

    it("hands a failure to the picker", async () => {
        const documents = vi.fn().mockRejectedValue(new ApiError(0, "network"));
        const ajax = documentsAjax({
            api: { documents },
            getProject: () => null,
        });
        const failure = vi.fn();
        ajax.transport({ data: ajax.data({}) }, vi.fn(), failure);
        await Promise.resolve();
        await Promise.resolve();
        expect(failure).toHaveBeenCalledTimes(1);
    });

    it("shapes the results as id and text", () => {
        const { ajax } = setup({});
        expect(
            ajax.processResults({ documents: [{ id: "d", name: "N" }] }),
        ).toEqual({ results: [{ id: "d", text: "N" }] });
    });
});

describe("labelIn", () => {
    it("takes the active language, then its base, English, no language, any", () => {
        const map = { en: "Fluorescence", fr: "Fluorescence X" };
        expect(labelIn(map, "fr")).toBe("Fluorescence X");
        expect(labelIn(map, "fr-FR")).toBe("Fluorescence X");
        expect(labelIn(map, "de")).toBe("Fluorescence");
        expect(labelIn({ none: "X" }, "fr")).toBe("X");
        expect(labelIn({ de: "Y" }, "fr")).toBe("Y");
        expect(labelIn({ en: ["A", "B"] }, "en")).toBe("A");
        expect(labelIn("plain", "fr")).toBe("plain");
        expect(labelIn(null, "fr")).toBe("");
    });
});

describe("statusCard", () => {
    const answer = (other_projects = []) => ({
        document_status: {
            analyses: 10,
            complete: 5,
            raw_without_csv: 3,
            without_file: 2,
            csv_only: 0,
            by_technique: [
                {
                    technique_ids: ["a"],
                    label: { en: "XRF", fr: "FRX" },
                    analyses: 6,
                    complete: 3,
                    raw_without_csv: 2,
                    without_file: 1,
                },
                {
                    technique_ids: ["b"],
                    label: { en: "FTIR" },
                    analyses: 4,
                    complete: 2,
                    raw_without_csv: 1,
                    without_file: 1,
                },
            ],
            other_projects,
        },
    });

    const one = (counts, extra = {}) => ({
        document_status: {
            analyses: 0,
            complete: 0,
            raw_without_csv: 0,
            without_file: 0,
            csv_only: 0,
            by_technique: [],
            ...counts,
            ...extra,
        },
    });
    const card = (counts, extra) =>
        statusCard(one(counts, extra), { language: "en", hasProject: true });

    it("words the counts, leaves zero parts out and picks the technique label", () => {
        const c = statusCard(answer(), { language: "fr", hasProject: true });
        expect(c).toMatchObject({
            total: 10,
            totalText: "10 analyses",
            summary: null,
            parts: [
                {
                    tone: "complete",
                    text: "5 with raw file and CSV",
                },
                { tone: "raw", text: "3 with raw file but no CSV" },
                { tone: "none", text: "2 with no file" },
            ],
            widths: { complete: "50.00%", raw: "30.00%", csv: "0.00%" },
            convertHint: true,
            studiedBy: null,
            scopeAll: false,
        });
        expect(c.techniques).toEqual([
            {
                label: "FRX",
                analyses: 6,
                stored: "3 with raw file and CSV, 2 with raw file but no CSV, 1 with no file",
            },
            {
                label: "FTIR",
                analyses: 4,
                stored: "2 with raw file and CSV, 1 with raw file but no CSV, 1 with no file",
            },
        ]);
        expect(c).not.toHaveProperty("complete");
    });

    it("words the csv-only analyses and keeps the order", () => {
        const c = card(
            {
                analyses: 169,
                complete: 20,
                raw_without_csv: 4,
                without_file: 20,
                csv_only: 125,
            },
            {
                by_technique: [
                    {
                        label: { en: "XRF" },
                        analyses: 125,
                        csv_only: 125,
                    },
                ],
            },
        );
        expect(c.summary).toBeNull();
        expect(c.parts.map((part) => [part.tone, part.text])).toEqual([
            ["complete", "20 with raw file and CSV"],
            ["raw", "4 with raw file but no CSV"],
            ["csv", "125 with CSV but no raw file"],
            ["none", "20 with no file"],
        ]);
        expect(c.widths.csv).toBe("73.96%");
        expect(c.techniques[0].stored).toBe("CSV but no raw file");
    });

    it("uses the singular for one complete analysis", () => {
        const c = card({ analyses: 1, complete: 1 });
        expect(c.parts.map((part) => part.text)).toEqual([
            "1 with raw file and CSV",
        ]);
        expect(c.convertHint).toBe(false);
    });

    it("says none of the analyses has a file, in the singular and the plural", () => {
        const none = card({ analyses: 4, without_file: 4 });
        expect(none.summary).toBe("None of the 4 analyses has a file yet.");
        expect(none.parts).toEqual([]);
        expect(none.widths).toEqual({
            complete: "0.00%",
            raw: "0.00%",
            csv: "0.00%",
        });
        expect(card({ analyses: 1, without_file: 1 }).summary).toBe(
            "The only analysis has no file yet.",
        );
    });

    it("says no analysis is proposed for a document without one", () => {
        const c = statusCard(
            { document_status: { analyses: 0 } },
            { language: "en", hasProject: false },
        );
        expect(c.summary).toBe("No analysis is proposed for this document.");
        expect(c.totalText).toBe("0 analyses");
        expect(c.techniques).toEqual([]);
        expect(c.convertHint).toBe(false);
        expect(c.scopeAll).toBe(true);
    });

    it("says « none » for a technique row without any file", () => {
        const c = card(
            { analyses: 5, complete: 3, without_file: 2 },
            {
                by_technique: [
                    { label: { en: "A" }, analyses: 2, without_file: 2 },
                    { label: { en: "B" }, analyses: 3, complete: 3 },
                ],
            },
        );
        expect(c.techniques.map((r) => r.stored)).toEqual([
            "none attached",
            "raw file and CSV",
        ]);
    });

    it("hints at the conversion only when a raw file lacks its CSV", () => {
        expect(
            card({ analyses: 2, raw_without_csv: 1, complete: 1 }).convertHint,
        ).toBe(true);
        expect(card({ analyses: 2, complete: 2 }).convertHint).toBe(false);
    });

    it("says « also studied by » with a project", () => {
        const card = statusCard(
            answer([
                { project_id: "p2", name: "Other", analyses: 1 },
                { project_id: "p3", name: "Third", analyses: 4 },
            ]),
            { language: "en", hasProject: true },
        );
        expect(card.studiedBy.text).toBe("Also studied by:");
        expect(card.others.map((o) => o.text)).toEqual([
            "Other (1 analysis)",
            "Third (4 analyses)",
        ]);
    });

    it("counts the projects without one", () => {
        const card = statusCard(
            answer([
                { project_id: "p2", name: "A", analyses: 2 },
                { project_id: "p3", name: "B", analyses: 3 },
            ]),
            { language: "en", hasProject: false },
        );
        expect(card.studiedBy.text).toBe("Studied by 2 projects:");
    });

    it("uses the singular for one project", () => {
        const card = statusCard(
            answer([{ project_id: "p2", name: "A", analyses: 2 }]),
            { language: "en", hasProject: false },
        );
        expect(card.studiedBy.text).toBe("Studied by 1 project:");
    });
});

describe("createLatest", () => {
    it("keeps only the newest request current", () => {
        const next = createLatest();
        const first = next();
        const second = next();
        expect(first()).toBe(false);
        expect(second()).toBe(true);
    });
});
