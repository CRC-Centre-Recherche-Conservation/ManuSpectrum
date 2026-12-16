import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        translations: {},
        urls: { iiif_manifest_v3: (id) => `/iiif/v3/manifest/${id}` },
    },
}));

vi.mock("js-cookie", () => ({ default: { get: vi.fn() } }));

import { ApiError } from "../measurement-files/api";
import {
    changedOptions,
    DATE_FORMAT,
    formOf,
    imageText,
    loadImageText,
    lockedText,
    optionsOf,
    saveDocument,
    datesProblem,
    spanError,
} from "./document";

const DRAFT = {
    run_id: "r1",
    document_id: "d1",
    document_name: "Doc",
    project_id: null,
};

const BODY = {
    date_start: null,
    date_end: null,
    operators: [],
    place: null,
    embargo: false,
};

describe("optionsOf", () => {
    it("sends days as they are, ids, and the embargo as a boolean", () => {
        expect(
            optionsOf({
                dateStart: "2026-02-11",
                dateEnd: "2026-02-12",
                operators: ["a", "b"],
                place: "p1",
                embargo: true,
            }),
        ).toEqual({
            date_start: "2026-02-11",
            date_end: "2026-02-12",
            operators: ["a", "b"],
            place: "p1",
            embargo: true,
        });
    });

    it("sends null for an empty, cleared or unreadable day and place", () => {
        expect(
            optionsOf({
                dateStart: "",
                dateEnd: "11/02/2026",
                operators: null,
                place: "",
                embargo: undefined,
            }),
        ).toEqual(BODY);
    });

    it("sends each operator once and drops what is not an id", () => {
        expect(
            optionsOf({ operators: ["a", "a", "", null, "b"] }).operators,
        ).toEqual(["a", "b"]);
    });

    it("sends include_existing only when the form holds it", () => {
        expect("include_existing" in optionsOf({})).toBe(false);
        expect(optionsOf({ includeExisting: true }).include_existing).toBe(
            true,
        );
        expect(optionsOf({ includeExisting: false }).include_existing).toBe(
            false,
        );
    });

    it("uses the day format of the Arches date picker", () => {
        expect(DATE_FORMAT).toBe("YYYY-MM-DD");
    });
});

describe("formOf", () => {
    it("reads the options a run shows, with defaults for the missing ones", () => {
        expect(
            formOf({
                date_start: "2026-02-11",
                operators: ["a"],
                place: "p1",
                embargo: true,
            }),
        ).toEqual({
            dateStart: "2026-02-11",
            dateEnd: null,
            operators: ["a"],
            place: "p1",
            embargo: true,
        });
        expect(formOf(undefined)).toEqual({
            dateStart: null,
            dateEnd: null,
            operators: [],
            place: null,
            embargo: false,
        });
    });
});

describe("spanError", () => {
    it("is null for an empty or ordered span", () => {
        expect(spanError(null, null)).toBeNull();
        expect(spanError("2026-02-11", null)).toBeNull();
        expect(spanError(null, "2026-02-11")).toBeNull();
        expect(spanError("2026-02-11", "2026-02-11")).toBeNull();
        expect(spanError("2026-02-11", "2026-02-12")).toBeNull();
    });

    it("says the end precedes the start", () => {
        expect(spanError("2026-02-12", "2026-02-11")).toBe(
            "The end date is before the start date.",
        );
    });
});

describe("changedOptions", () => {
    it("is null when the run shows what the form holds, a missing key standing for its default", () => {
        expect(changedOptions({}, BODY)).toBeNull();
        expect(changedOptions(undefined, BODY)).toBeNull();
        expect(
            changedOptions(
                { operators: ["a"], embargo: true },
                {
                    ...BODY,
                    operators: ["a"],
                    embargo: true,
                },
            ),
        ).toBeNull();
    });

    it("holds only the keys that differ", () => {
        expect(
            changedOptions(
                { date_start: "2026-02-11", place: "p1" },
                {
                    ...BODY,
                    date_start: "2026-02-11",
                    place: "p2",
                    embargo: true,
                },
            ),
        ).toEqual({ place: "p2", embargo: true });
    });

    it("sees a cleared value as a change", () => {
        expect(changedOptions({ date_start: "2026-02-11" }, BODY)).toEqual({
            date_start: null,
        });
    });
});

const apiOf = ({ created, moved } = {}) => ({
    createRun: vi.fn(async () => created || { id: "r1", state: "collecting" }),
    setOptions: vi.fn(async () => moved || { id: "r1", state: "collecting" }),
});

describe("saveDocument", () => {
    it("creates the run with the options and sets none again when the run shows them", async () => {
        const body = { ...BODY, place: "p1" };
        const api = apiOf({
            created: { id: "r1", state: "collecting", options: body },
        });
        const result = await saveDocument({
            api,
            workflowId: "w1",
            draft: { ...DRAFT, run_id: "w1" },
            options: body,
        });
        expect(api.createRun).toHaveBeenCalledWith({
            workflowId: "w1",
            documentId: "d1",
            projectId: null,
            language: "en",
            options: body,
        });
        expect(api.setOptions).not.toHaveBeenCalled();
        expect(result.value).toEqual({ ...DRAFT, run_id: "r1" });
        expect(result.run.id).toBe("r1");
    });

    it("sets the options a repeated create left, once, on an editable run", async () => {
        const api = apiOf({
            created: { id: "r1", state: "review", options: { place: "p0" } },
        });
        await saveDocument({
            api,
            workflowId: "r1",
            draft: DRAFT,
            options: { ...BODY, place: "p1" },
        });
        expect(api.setOptions).toHaveBeenCalledOnce();
        expect(api.setOptions).toHaveBeenCalledWith("r1", { place: "p1" });
    });

    it("moves the run through the create call and never asks for a second run", async () => {
        const api = apiOf({
            created: { id: "r1", state: "collecting", options: BODY },
        });
        const result = await saveDocument({
            api,
            workflowId: "r1",
            draft: { ...DRAFT, document_id: "d2", project_id: "p9" },
            options: BODY,
        });
        expect(api.createRun).toHaveBeenCalledOnce();
        expect(api.createRun.mock.calls[0][0]).toMatchObject({
            workflowId: "r1",
            documentId: "d2",
            projectId: "p9",
        });
        expect(result.value.run_id).toBe("r1");
    });

    it("leaves the options of a run that is no longer editable", async () => {
        const api = apiOf({
            created: {
                id: "r1",
                state: "written",
                options: { embargo: false },
            },
        });
        const result = await saveDocument({
            api,
            workflowId: "r1",
            draft: DRAFT,
            options: { ...BODY, embargo: true },
        });
        expect(api.setOptions).not.toHaveBeenCalled();
        expect(result.value.run_id).toBe("r1");
    });

    it("asks for a document first", async () => {
        const api = apiOf();
        const result = await saveDocument({
            api,
            workflowId: "w1",
            draft: null,
            options: BODY,
        });
        expect(result).toEqual({ error: "Choose a document." });
        expect(api.createRun).not.toHaveBeenCalled();
    });

    it("refuses a span that ends before it starts without a request", async () => {
        const api = apiOf();
        const result = await saveDocument({
            api,
            workflowId: "w1",
            draft: DRAFT,
            options: {
                ...BODY,
                date_start: "2026-02-12",
                date_end: "2026-02-11",
            },
        });
        expect(result.error).toBe("The end date is before the start date.");
        expect(api.createRun).not.toHaveBeenCalled();
    });

    it("says the document is fixed on run_document_mismatch", async () => {
        const api = apiOf();
        api.createRun.mockRejectedValue(
            new ApiError(409, "run_document_mismatch", "server text"),
        );
        const result = await saveDocument({
            api,
            workflowId: "r1",
            draft: DRAFT,
            options: BODY,
        });
        expect(result).toEqual({ error: lockedText() });
        expect(lockedText()).toBe(
            "The document can no longer be changed: files have been uploaded. « Delete » deletes this campaign.",
        );
    });

    it("gives the server's text for any other refusal, from either call", async () => {
        const api = apiOf({
            created: { id: "r1", state: "review", options: {} },
        });
        api.setOptions.mockRejectedValue(
            new ApiError(409, "busy", "The batch is busy."),
        );
        expect(
            await saveDocument({
                api,
                workflowId: "r1",
                draft: DRAFT,
                options: { ...BODY, embargo: true },
            }),
        ).toEqual({ error: "The batch is busy." });
        api.createRun.mockRejectedValue(
            new ApiError(404, "document_unavailable", "No such document."),
        );
        expect(
            await saveDocument({
                api,
                workflowId: "r1",
                draft: DRAFT,
                options: BODY,
            }),
        ).toEqual({ error: "No such document." });
    });
});

describe("imageText", () => {
    it("counts the views, singular or plural", () => {
        expect(imageText([{ label: "a", canvas: "c1" }])).toBe(
            "Document image: 1 view",
        );
        expect(
            imageText([
                { label: "a", canvas: "c1" },
                { label: "b", canvas: "c2" },
            ]),
        ).toBe("Document image: 2 views");
    });

    it("says the measurements will have no position when there is no view", () => {
        expect(imageText([])).toBe(
            "This document has no image: the measurements will be created without a position.",
        );
    });
});

describe("loadImageText", () => {
    const store = {
        keys: { manifest: (id) => `document:manifest:${id}` },
        memo: vi.fn((key, load) => load()),
    };

    it("reads the image state of the document, never the public manifest, before the first save", async () => {
        const fetchImpl = vi.fn();
        const api = {
            documentImage: vi.fn(async () => ({ state: "attached", views: 3 })),
        };
        expect(
            await loadImageText({ store, documentId: "d1", api, fetchImpl }),
        ).toBe("Document image: 3 views");
        expect(api.documentImage).toHaveBeenCalledWith("d1");
        expect(fetchImpl).not.toHaveBeenCalled();
        expect(store.memo.mock.calls.at(-1)[0]).toBe("document:manifest:d1");
    });

    it("says the document has an image when its facsimile is not a manifest", async () => {
        const api = {
            documentImage: async () => ({ state: "attached", views: null }),
        };
        expect(await loadImageText({ store, documentId: "d1", api })).toBe(
            "This document has an image.",
        );
    });

    it("says there is no image when the state is none", async () => {
        const api = {
            documentImage: async () => ({ state: "none", views: null }),
        };
        expect(await loadImageText({ store, documentId: "d1", api })).toMatch(
            /has no image/,
        );
    });

    it("says nothing when the image state cannot be read", async () => {
        const api = {
            documentImage: async () => {
                throw new Error("down");
            },
        };
        expect(
            await loadImageText({ store, documentId: "d1", api }),
        ).toBeNull();
    });

    it("counts the canvases the run's document-manifest answer holds and never reads the public manifest", async () => {
        const fetchImpl = vi.fn();
        const api = {
            documentManifest: vi.fn(async () => ({
                state: "attached",
                views: 527,
            })),
        };
        expect(
            await loadImageText({
                store,
                documentId: "d1",
                runId: "r1",
                api,
                fetchImpl,
            }),
        ).toBe("Document image: 527 views");
        expect(api.documentManifest).toHaveBeenCalledWith("r1");
        expect(fetchImpl).not.toHaveBeenCalled();
    });

    it("says there is no image, without a request, when the run's answer says none", async () => {
        const fetchImpl = vi.fn();
        const api = { documentManifest: async () => ({ state: "none" }) };
        expect(
            await loadImageText({
                store,
                documentId: "d1",
                runId: "r1",
                api,
                fetchImpl,
            }),
        ).toMatch(/has no image/);
        expect(fetchImpl).not.toHaveBeenCalled();
    });

    it("says nothing when the run's answer fails", async () => {
        const api = {
            documentManifest: async () => {
                throw new Error("down");
            },
        };
        expect(
            await loadImageText({ store, documentId: "d1", runId: "r1", api }),
        ).toBeNull();
    });
});

describe("datesProblem", () => {
    it("is null for no day, a real day or a span in order", () => {
        expect(datesProblem({})).toBeNull();
        expect(datesProblem({ start: "2026-02-28" })).toBeNull();
        expect(
            datesProblem({ start: "2026-02-01", end: "2026-02-02" }),
        ).toBeNull();
    });

    it("refuses text the browser could not read, an impossible day and a span reversed", () => {
        const invalid = "Type the date as YYYY-MM-DD, for example 2026-05-01.";
        expect(datesProblem({ badEnd: true })).toBe(invalid);
        expect(datesProblem({ start: "2026-02-30" })).toBe(invalid);
        expect(datesProblem({ start: "2026-02-02", end: "2026-02-01" })).toBe(
            "The end date is before the start date.",
        );
    });
});
