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
        if (method === "POST") return reply(200, { changed: 1, skipped: [] });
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

    it("puts back a file set aside for an alert word, then re-reads the page and tells the step", async () => {
        const { el, onChanged } = await mount({
            files: [file({ alert: true })],
        });
        calls.length = 0;
        const keep = [...el.querySelectorAll("button")].find(
            (b) => b.textContent.trim() === "Put back",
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

    it("offers no action once the run is no longer in review", async () => {
        const { el } = await mount({ state: "written" });
        const labels = [...el.querySelectorAll(".list-group-item button")].map(
            (b) => b.textContent.trim(),
        );
        expect(labels).not.toContain("Set aside");
        expect(labels).not.toContain("Put back");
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
                .find((b) => b.textContent.trim() === "Put back")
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
            expect(el.querySelector("[role=alert]").textContent).toBe("");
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
