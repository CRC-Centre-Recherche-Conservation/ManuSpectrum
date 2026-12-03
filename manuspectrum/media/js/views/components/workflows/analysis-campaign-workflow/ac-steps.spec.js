import ko from "knockout";
import { afterEach, describe, expect, it, vi } from "vitest";

// A function, called by the template mocks: an import at hoist time would resolve the setup
// file's queued mocks concurrently with this file's.
const tpl = vi.hoisted(() => async (name) => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            `manuspectrum/templates/views/components/workflows/analysis-campaign-workflow/ac-${name}-step.htm`,
            "utf8",
        )
        .replace("{% load i18n %}", "")
        .replace(
            /\{%\s*trans\s+"((?:[^"\\]|\\.)*)"\s*%\}/g,
            (match, text) => text,
        );
});
vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {}, urls: {} },
}));
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-document-step.htm",
    async () => ({ default: await tpl("document") }),
);
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-data-step.htm",
    async () => ({ default: await tpl("data") }),
);
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-table-step.htm",
    async () => ({ default: await tpl("table") }),
);
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-create-step.htm",
    async () => ({ default: await tpl("create") }),
);
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-summary-step.htm",
    async () => ({ default: await tpl("summary") }),
);

import "./ac-document-step";
import "./ac-data-step";
import "./ac-table-step";
import "./ac-create-step";
import "./ac-summary-step";

const HEADINGS = {
    document: "Document",
    data: "Your data",
    table: "The table",
    create: "Check and create",
    summary: "Summary",
};

const mount = (name) => {
    const el = document.createElement("div");
    el.innerHTML = `<ac-${name}-step params="form: form"></ac-${name}-step>`;
    document.body.appendChild(el);
    ko.applyBindings({ form: { workflowId: "r1" } }, el);
    return el;
};

describe("the step shells of the analysis campaign", () => {
    afterEach(() => {
        document.body.innerHTML = "";
    });

    for (const [name, heading] of Object.entries(HEADINGS)) {
        it(`${name}: shows its heading and nothing else, and unmounts cleanly`, async () => {
            const el = mount(name);
            await new Promise((resolve) => setTimeout(resolve, 0));
            const shown = el.querySelectorAll("h3");
            expect(shown).toHaveLength(1);
            expect(shown[0].textContent).toBe(heading);
            expect(el.textContent.trim()).toBe(heading);
            expect(() => ko.cleanNode(el)).not.toThrow();
        });
    }
});
