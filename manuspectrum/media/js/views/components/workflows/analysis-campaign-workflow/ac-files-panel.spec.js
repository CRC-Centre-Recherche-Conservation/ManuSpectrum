import { afterEach, describe, expect, it, vi } from "vitest";

const read = vi.hoisted(() => async (path) => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            `manuspectrum/templates/views/components/workflows/${path}`,
            "utf8",
        )
        .replace("{% load i18n %}", "")
        .replace(
            /\{%\s*trans\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*%\}/g,
            (m, a, b) => a || b,
        );
});
vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        translations: {},
        urls: {
            transaction_reverse: (id) => "/tx/" + id,
            analysis_runs: "/api/analysis-batches/runs",
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
            analysis_fields: "/f",
            analysis_techniques: "/t",
            analysis_settings: "/s",
        },
    },
}));
vi.mock("js-cookie", () => ({ default: { get: vi.fn() } }));
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-files-panel.htm",
    async () => ({
        default: await read("analysis-campaign-workflow/ac-files-panel.htm"),
    }),
);
vi.mock("utils/renderer-cache", () => ({
    getRendererConfig: async () => ({ configs: [] }),
    invalidate: () => {},
}));
vi.mock("views/components/plugins/importer-configuration", () => ({
    XY_RENDERER_ID: "xy",
}));
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-display-create",
    () => ({ default: {} }),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-display-menu",
    () => ({ default: {} }),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-file-preview",
    () => ({ default: {} }),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-modal-binding",
    () => ({ default: {} }),
);

import ko from "knockout";
import { createCampaignApi } from "utils/analysis-campaign/api";
import { campaignStores } from "utils/analysis-campaign/run-store";
import "./ac-files-panel";

const settle = async () => {
    for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const reply = (status, body) => ({
    ok: status < 400,
    status,
    text: async () => JSON.stringify(body),
});
const file = (extra) => ({
    id: "f1",
    name: "<i>a</i>.mca",
    folder: "x",
    nature: "measure",
    outcome: "csv",
    state: "prepared",
    decision: "ready",
    cause: null,
    display: { config_id: null, name: null, source: "none", auto: false },
    technique: null,
    converted: false,
    added: false,
    alert: false,
    kept: false,
    error: "",
    error_label: "",
    reason: "",
    reason_label: "",
    ...extra,
});

let calls;
const mount = async ({
    state = "review",
    files = [file()],
    gone = false,
    post = null,
    extra = {},
} = {}) => {
    calls = [];
    window.fetch = vi.fn(async (url, init = {}) => {
        const method = init.method || "GET";
        calls.push({
            url,
            method,
            body: init.body ? JSON.parse(init.body) : undefined,
        });
        if (method === "POST") {
            return post || reply(200, { changed: 1, skipped: [] });
        }
        if (gone) return reply(404, undefined);
        return reply(200, { files, total: files.length, page: 1, pages: 1 });
    });
    const api = createCampaignApi({
        transactionReverseUrl: (id) => "/tx/" + id,
    });
    const store = campaignStores(api)("r1");
    const onChanged = vi.fn(async () => {});
    const params = {
        store,
        runId: "r1",
        run: ko.observable({ id: "r1", state }),
        filter: "aside",
        onClose: vi.fn(),
        onChanged,
        ...extra,
    };
    const el = document.createElement("div");
    el.innerHTML =
        '<!-- ko component: { name: "ac-files-panel", params: params } --><!-- /ko -->';
    document.body.appendChild(el);
    ko.applyBindings({ params }, el);
    await settle();
    return { el, onChanged, store, params };
};

describe("the files panel of the analysis campaign", () => {
    afterEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    it("lists the page of the filter it opens on, with the names as text", async () => {
        const { el } = await mount();
        expect(calls[0].url).toContain("files?page=1&aside=1");
        expect(el.querySelector("i:not([class])")).toBeNull();
        expect(el.textContent).toContain("<i>a</i>.mca");
    });

    it("puts back a file excluded for an alert word, then re-reads the page and tells the step", async () => {
        const { el, onChanged } = await mount({
            files: [file({ alert: true })],
        });
        calls.length = 0;
        const keep = [...el.querySelectorAll("button")].find(
            (b) => b.textContent.trim() === "Include again",
        );
        keep.click();
        await settle();
        expect(calls[0]).toMatchObject({
            method: "POST",
            body: { items: ["f1"], action: "keep" },
        });
        expect(calls[1].method).toBe("GET");
        expect(onChanged).toHaveBeenCalledTimes(1);
        expect(el.textContent).toContain("1 file updated");
    });

    it("removes a table through the aside decision and says so", async () => {
        const { el, onChanged } = await mount({
            files: [file({ id: "t1", name: "t.xlsx", nature: "table" })],
        });
        calls.length = 0;
        const remove = [...el.querySelectorAll("button")].find(
            (b) => b.textContent.trim() === "Remove this table",
        );
        expect(remove).toBeTruthy();
        remove.click();
        await settle();
        expect(calls[0]).toMatchObject({
            method: "POST",
            body: { items: ["t1"], action: "aside" },
        });
        expect(onChanged).toHaveBeenCalledTimes(1);
        expect(el.textContent).toContain("1 file updated");
    });

    it("shows a removed table as removed and puts it back through the restore decision", async () => {
        const { el, onChanged } = await mount({
            files: [
                file({
                    id: "t1",
                    name: "t.xlsx",
                    nature: "table",
                    decision: "aside",
                    removed: true,
                }),
            ],
        });
        expect(el.textContent).toContain("Removed: not read");
        calls.length = 0;
        const back = [...el.querySelectorAll("button")].find(
            (b) => b.textContent.trim() === "Include this table again",
        );
        expect(back).toBeTruthy();
        back.click();
        await settle();
        expect(calls[0]).toMatchObject({
            method: "POST",
            body: { items: ["t1"], action: "restore" },
        });
        expect(onChanged).toHaveBeenCalledTimes(1);
    });

    it("offers no action once the run is no longer in review", async () => {
        const { el } = await mount({ state: "written" });
        const labels = [...el.querySelectorAll(".list-group-item button")].map(
            (b) => b.textContent.trim(),
        );
        expect(labels).not.toContain("Excluded");
        expect(labels).not.toContain("Include again");
    });

    describe("images", () => {
        const photo = (extra = {}) =>
            file({
                id: "i1",
                name: "<b>mac</b>.jpg",
                nature: "image",
                outcome: "",
                closeup: { mode: "own", target: "MA-12" },
                ...extra,
            });
        const button = (el, text) =>
            [...el.querySelectorAll("button")].find(
                (b) => b.textContent.trim() === text,
            );

        it("shows a lazy thumbnail from the preview route, never the file", async () => {
            const { el } = await mount({ files: [photo(), file()] });
            const pictures = el.querySelectorAll("img");
            expect(pictures).toHaveLength(1);
            expect(pictures[0].getAttribute("src")).toBe(
                "/api/analysis-batches/runs/r1/files/i1/image?w=256",
            );
            expect(pictures[0].getAttribute("loading")).toBe("lazy");
            expect(el.querySelector("b")).toBeNull();
            expect(el.textContent).toContain("<b>mac</b>.jpg");
            expect(el.textContent).toContain("Separate macro/micro analysis");
        });

        it("hides a thumbnail the server could not make", async () => {
            const { el } = await mount({ files: [photo()] });
            const picture = el.querySelector("img");
            picture.dispatchEvent(new Event("error"));
            expect(picture.hidden).toBe(true);
        });

        it("switches an isolated image to a view of its measurement", async () => {
            const { el, onChanged } = await mount({ files: [photo()] });
            calls.length = 0;
            button(el, "Attach to a measurement").click();
            await settle();
            expect(calls[0]).toMatchObject({
                method: "POST",
                body: { items: ["i1"], action: "attach" },
            });
            expect(onChanged).toHaveBeenCalledTimes(1);
        });

        it("says why an image was left as it was", async () => {
            const { el } = await mount({
                files: [photo()],
                post: reply(200, {
                    changed: 0,
                    skipped: [
                        {
                            id: "i1",
                            reason: "closeup_written",
                            label: "The measurement is already written.",
                        },
                    ],
                }),
            });
            button(el, "Attach to a measurement").click();
            await settle();
            expect(el.querySelector(".mf-toast").textContent).toContain(
                "The measurement is already written.",
            );
        });

        it("offers « Separate analysis » to an attached image and nothing once written", async () => {
            const attached = photo({
                closeup: { mode: "attach", target: "MA-12" },
            });
            const { el } = await mount({ files: [attached] });
            expect(button(el, "Separate analysis")).toBeTruthy();
            const done = await mount({ files: [attached], state: "written" });
            expect(button(done.el, "Separate analysis")).toBeUndefined();
        });
    });

    describe("what a person can close", () => {
        const putBack = (el) =>
            [...el.querySelectorAll("button")]
                .find((b) => b.textContent.trim() === "Include again")
                .click();
        const closeLine = (el) =>
            el.querySelector(".mf-note[role=alert] .close");

        it("shows « Nothing changed. » as a toast, not as an error", async () => {
            const { el } = await mount({
                files: [file({ alert: true })],
                post: reply(422, {
                    error: "nothing_changed",
                    message: "Nothing changed.",
                }),
            });
            putBack(el);
            await settle();
            expect(el.querySelector(".mf-toast").textContent).toContain(
                "Nothing changed.",
            );
            expect(el.querySelector("[role=alert]").textContent.trim()).toBe(
                "",
            );
        });

        it("keeps a failed decision's error until its Close button is used", async () => {
            const { el } = await mount({
                files: [file({ alert: true })],
                post: reply(500, { error: "boom", message: "It broke." }),
            });
            putBack(el);
            await settle();
            const line = el.querySelector("[role=alert]");
            expect(line.textContent).toContain("It broke.");
            closeLine(el).click();
            await settle();
            expect(line.textContent.trim()).toBe("");
            expect(closeLine(el)).toBeNull();
        });

        it("keeps the error of a list that could not be read, with no Close button", async () => {
            window.fetch = vi.fn(async () =>
                reply(500, { error: "boom", message: "It broke." }),
            );
            const el = document.createElement("div");
            const params = {
                store: campaignStores(
                    createCampaignApi({
                        transactionReverseUrl: (id) => "/tx/" + id,
                    }),
                )("r1"),
                runId: "r1",
                run: ko.observable({ id: "r1", state: "review" }),
                onClose: vi.fn(),
                onChanged: vi.fn(),
            };
            el.innerHTML =
                '<!-- ko component: { name: "ac-files-panel", params: params } --><!-- /ko -->';
            document.body.appendChild(el);
            ko.applyBindings({ params }, el);
            await settle();
            expect(el.querySelector("[role=alert]").textContent).toContain(
                "It broke.",
            );
            expect(closeLine(el)).toBeNull();
        });
    });

    describe("the preview", () => {
        it("has a Close button that closes it and returns the focus to the eye", async () => {
            ko.components.register("mf-file-preview", {
                template: "<div class='stub-preview'></div>",
            });
            const { el } = await mount();
            const eye = el.querySelector(".mf-pk-item [aria-expanded]");
            eye.click();
            await settle();
            expect(el.querySelector(".stub-preview")).not.toBeNull();
            const close = el.querySelector(".mf-pv-close");
            expect(close.parentElement.textContent).toContain("<i>a</i>.mca");
            close.click();
            await settle();
            expect(el.querySelector(".stub-preview")).toBeNull();
            expect(eye.getAttribute("aria-expanded")).toBe("false");
            expect(document.activeElement).toBe(eye);
            ko.components.unregister("mf-file-preview");
        });

        it("mounts no preview and asks for none for a file without an id", async () => {
            ko.components.register("mf-file-preview", {
                template: "<div class='stub-preview'></div>",
            });
            const { el } = await mount({
                files: [
                    file({ id: null, name: "doc.pdf", nature: "document" }),
                ],
            });
            expect(el.querySelector(".stub-preview")).toBeNull();
            expect(calls.filter((c) => c.url.includes("/preview"))).toEqual([]);
            ko.components.unregister("mf-file-preview");
        });
    });

    describe("opened on one row", () => {
        const row = { id: "row-1", label: "FORS1" };

        it("asks for that row alone, with its label as the title, no filter and no pager", async () => {
            const { el } = await mount({ extra: { row, filter: undefined } });
            expect(calls[0].url).toMatch(/files\?row=row-1$/);
            expect(el.querySelector(".modal-title").textContent).toContain(
                "Files of FORS1",
            );
            expect(el.querySelector(".mf-chip")).toBeNull();
            expect(el.querySelector(".mf-modal-foot")).toBeNull();
            expect(el.textContent).toContain("<i>a</i>.mca");
        });

        it("keeps the actions, and tells the step after a decision", async () => {
            const { el, onChanged } = await mount({
                files: [file({ alert: true })],
                extra: { row },
            });
            calls.length = 0;
            [...el.querySelectorAll("button")]
                .find((b) => b.textContent.trim() === "Include again")
                .click();
            await settle();
            expect(calls[0]).toMatchObject({
                method: "POST",
                body: { items: ["f1"], action: "keep" },
            });
            expect(calls[1].url).toMatch(/files\?row=row-1$/);
            expect(onChanged).toHaveBeenCalledTimes(1);
        });

        it("hands a row that is gone to the step instead of showing a refusal", async () => {
            const onGone = vi.fn();
            const { el } = await mount({ gone: true, extra: { row, onGone } });
            expect(onGone).toHaveBeenCalledTimes(1);
            expect(el.querySelector("[role=alert]").textContent.trim()).toBe(
                "",
            );
        });

        it("keeps each row's page under its own key", async () => {
            const { store } = await mount({ extra: { row } });
            let loaded = false;
            await store.memo(store.keys.files("row:row-1", 1), () => {
                loaded = true;
            });
            expect(loaded).toBe(false);
        });
    });
});
