import { afterEach, describe, expect, it, vi } from "vitest";

const read = vi.hoisted(() => async () => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            "manuspectrum/templates/views/components/workflows/analysis-campaign-workflow/ac-settings-dialog.htm",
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
            analysis_fields: "/f",
            analysis_techniques: "/api/analysis-batches/techniques",
            analysis_settings: "/api/analysis-batches/settings",
            measurement_runs: "/m",
            measurement_codes: "/c",
            measurement_documents: "/d",
        },
    },
}));
vi.mock("js-cookie", () => ({ default: { get: vi.fn() } }));
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-settings-dialog.htm",
    async () => ({ default: await read() }),
);
vi.mock(
    "views/components/workflows/measurement-files-workflow/mf-modal-binding",
    () => ({ default: {} }),
);

import ko from "knockout";
import { createCampaignApi } from "utils/analysis-campaign/api";
import { campaignStores } from "utils/analysis-campaign/run-store";
import "./ac-settings-dialog";

const settle = async () => {
    for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 0));
};

describe("the settings dialog", () => {
    afterEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    it("lists what is kept and forgets one line, then reads the list again", async () => {
        let held = { column: { "<b>x</b>": "word" }, word: {} };
        const calls = [];
        window.fetch = vi.fn(async (url, init = {}) => {
            calls.push(`${init.method || "GET"} ${url}`);
            if (init.method === "DELETE") {
                held = { column: {}, word: {} };
                return { ok: true, status: 204, text: async () => "" };
            }
            return {
                ok: true,
                status: 200,
                text: async () => JSON.stringify(held),
            };
        });
        const api = createCampaignApi({ transactionReverseUrl: (id) => id });
        const store = campaignStores(api)("r1");
        const el = document.createElement("div");
        el.innerHTML =
            '<!-- ko component: { name: "ac-settings-dialog", params: params } --><!-- /ko -->';
        document.body.appendChild(el);
        ko.applyBindings({ params: { api, store, onClose: vi.fn() } }, el);
        await settle();
        expect(el.textContent).toContain("<b>x</b>");
        expect(el.querySelector("b")).toBeNull();
        [...el.querySelectorAll("button")]
            .find((b) => b.textContent.trim() === "Forget")
            .click();
        await settle();
        expect(calls).toContain(
            "DELETE /api/analysis-batches/settings/column/%3Cb%3Ex%3C/b%3E",
        );
        expect(el.textContent).toContain("Nothing is kept yet.");
    });
});
