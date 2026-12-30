import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const tpl = vi.hoisted(() => async () => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            "manuspectrum/templates/views/components/workflows/analysis-campaign-workflow/ac-summary-step.htm",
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
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
            analysis_runs: "/api/analysis-batches/runs",
            analysis_fields: "/api/analysis-batches/fields",
            analysis_techniques: "/api/analysis-batches/techniques",
            analysis_settings: "/api/analysis-batches/settings",
            resource_report: "/en/report/",
            analysis_explorer: "/en/discover",
            plugin: (name) => "/en/plugins/" + name,
        },
    },
}));
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-summary-step.htm",
    async () => ({ default: await tpl() }),
);

import ko from "knockout";
import { createCampaignApi } from "utils/analysis-campaign/api";
import { campaignStores } from "utils/analysis-campaign/run-store";
import "views/components/workflows/analysis-campaign-workflow/ac-summary-step";

const RUN = {
    id: "r1",
    state: "written",
    drafts: 4,
    can_publish: true,
    rows: { written: 3 },
};
const REPORT = {
    created: 2,
    completed: 1,
    files: 5,
    failed: 1,
    held: 0,
    resources: [
        {
            model: "analysis",
            id: "a1",
            name: "A1",
            row: "r1",
            action: "created",
        },
        {
            model: "analysis",
            id: "a2",
            name: "A2",
            row: "r2",
            action: "created",
        },
        {
            model: "analysis",
            id: "a3",
            name: "A3",
            row: "r3",
            action: "completed",
        },
        {
            model: "component",
            id: "c1",
            name: "Folio 12r",
            row: "r1",
            action: "created",
        },
        {
            model: "component",
            id: "c2",
            name: "",
            row: "r2",
            action: "created",
        },
        {
            model: "sample",
            id: "s1",
            name: "<b>S1</b>",
            row: "r1",
            action: "created",
        },
    ],
};
const ROWS = [
    {
        id: "r1",
        state: "written",
        cells: { code: { value: "A" }, position: { value: { x: 1 } } },
    },
    {
        id: "r2",
        state: "written",
        cells: { code: { value: "B" }, position: { value: null } },
    },
    {
        id: "r9",
        state: "failed",
        error: { code: "write_failed", label: "Could not be written" },
        cells: { code: { value: "Z" } },
    },
];
const UNDO_REPORT = {
    removed: {
        analyses: 2,
        samples: 1,
        components: 0,
        tiles: 0,
        fills: 0,
        files: 0,
    },
    kept: [
        {
            kind: "component",
            id: "c1",
            name: "Folio 12r",
            reason: "kept_linked",
            label: "Component",
        },
    ],
    failed: 0,
};

let run;
let report;
let publishAnswer;
let fieldsAnswer;
let requests;

const respond = (url, init = {}) => {
    const method = init.method || "GET";
    requests.push(`${method} ${url}`);
    const body = (() => {
        if (method === "POST" && /\/publish$/.test(url)) {
            if (publishAnswer.status) return publishAnswer;
            return publishAnswer.body;
        }
        if (/\/runs\/r1$/.test(url))
            return {
                run,
                counts: {},
                rows: { total: 3, ready: 0 },
                to_decide: 0,
            };
        if (/\/runs\/r1\/report\?lang=en$/.test(url)) {
            return { state: run.state, report };
        }
        if (/\/runs\/r1\/rows$/.test(url.split("?")[0])) return { rows: ROWS };
        if (/\/fields$/.test(url)) return fieldsAnswer;
        throw new Error("unexpected " + method + " " + url);
    })();
    if (body && body.status) {
        return {
            ok: false,
            status: body.status,
            text: async () => JSON.stringify(body.json),
        };
    }
    return { ok: true, status: 200, text: async () => JSON.stringify(body) };
};
const settle = async () => {
    for (let i = 0; i < 30; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const mount = async (runStore = null) => {
    window.fetch = vi.fn(async (url, init) => respond(url, init));
    requests = [];
    const form = { workflowId: "r1", complete: ko.observable(false) };
    const goToStep = vi.fn();
    const el = document.createElement("div");
    el.innerHTML =
        '<ac-summary-step params="form: form, goToStep: goToStep, documentStep: documentStep, runStore: runStore"></ac-summary-step>';
    document.body.appendChild(el);
    ko.applyBindings(
        {
            form,
            goToStep,
            runStore,
            documentStep: { document_id: "d1", document_name: "Codex 1" },
        },
        el,
    );
    await settle();
    return { el, form, goToStep };
};

describe("campaign summary step", () => {
    let el;
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        run = JSON.parse(JSON.stringify(RUN));
        report = JSON.parse(JSON.stringify(REPORT));
        publishAnswer = { body: { published: 4, left: 0 } };
        fieldsAnswer = {};
    });
    afterEach(() => {
        if (el) ko.removeNode(el);
        el = null;
    });

    it("shows the hero, the numbers, what remains and the links of a written run", async () => {
        fieldsAnswer = {
            workflows: [
                "measurement-files-workflow",
                "analysis-campaign-workflow",
            ],
        };
        const mounted = await mount();
        el = mounted.el;
        const text = el.textContent;
        expect(mounted.form.complete()).toBe(true);
        expect(text).toContain("2 analyses created, 1 analysis completed");
        expect(text).toContain("Codex 1");
        expect(el.querySelector(".bbma-summary-pill").textContent).toContain(
            "With warnings",
        );
        expect(
            el.querySelectorAll(".bbma-summary-metric--primary"),
        ).toHaveLength(1);
        expect(el.querySelectorAll(".bbma-summary-metric--alert")).toHaveLength(
            1,
        );
        expect(text).toContain("1 analysis without a position");
        expect(text).toContain(
            "1 measurement not recorded: Z (Could not be written)",
        );
        expect(text).toContain("Anything modified since is kept and listed.");
        expect(text).not.toContain("full form");
        const hrefs = [...el.querySelectorAll(".bbma-summary-cta")].map((a) =>
            a.getAttribute("href"),
        );
        expect(hrefs).toEqual([
            "/en/report/d1",
            "/en/discover?doc=d1",
            "/en/plugins/measurement-files-workflow?document=d1",
            "/en/plugins/analysis-campaign-workflow",
            "/api/analysis-batches/runs/r1/report?format=csv",
        ]);
        const csv = el.querySelector(".bbma-summary-cta[download]");
        expect(csv).not.toBeNull();
    });

    it("sends the analyses without a position to the image step", async () => {
        const mounted = await mount();
        el = mounted.el;
        const button = [...el.querySelectorAll("button")].find((b) =>
            b.textContent.includes("See them on the image"),
        );
        expect(button).toBeTruthy();
        button.click();
        expect(mounted.goToStep).toHaveBeenCalledWith("ac-image");
    });

    it("counts the notes to translate as plain text, the table being the footer's download", async () => {
        report.to_translate = 2;
        const mounted = await mount();
        el = mounted.el;
        const row = [...el.querySelectorAll(".bbma-summary-row")].find((r) =>
            r.textContent.includes("2 notes to translate"),
        );
        expect(row).toBeTruthy();
        expect(row.querySelector("a")).toBeNull();
        expect(el.querySelector(".bbma-summary-cta[download]")).not.toBeNull();
    });

    it("links the interpretations only when the server lists their workflow", async () => {
        const hrefs = (mounted) =>
            [...mounted.el.querySelectorAll(".bbma-summary-cta")].map((a) =>
                a.getAttribute("href"),
            );
        const without = await mount();
        el = without.el;
        expect(hrefs(without).join()).not.toContain("interpretations");
        ko.removeNode(el);
        fieldsAnswer = { workflows: ["interpretations-workflow"] };
        const mounted = await mount();
        el = mounted.el;
        expect(hrefs(mounted)).toContain(
            "/en/plugins/interpretations-workflow?document=d1",
        );
    });

    it("lists the created components and samples as text, with the model's word for a hidden name", async () => {
        const mounted = await mount();
        el = mounted.el;
        const anchors = [...el.querySelectorAll("a.ac-wrap")].map((a) => [
            a.textContent.trim(),
            a.getAttribute("href"),
        ]);
        expect(anchors).toEqual([
            ["Folio 12r", "/en/report/c1"],
            ["Component", "/en/report/c2"],
            ["<b>S1</b>", "/en/report/s1"],
        ]);
        expect(el.querySelector("a.ac-wrap b")).toBeNull();
        expect(el.textContent).toContain("2 components");
    });

    it("draws every link as a link and says which ones open a new tab", async () => {
        const mounted = await mount();
        el = mounted.el;
        for (const a of el.querySelectorAll("li a.ac-wrap")) {
            expect(a.classList.contains("btn-link")).toBe(true);
            expect(a.parentElement.textContent).toContain("(new tab)");
        }
        const cta = [...el.querySelectorAll(".bbma-summary-cta")];
        const external = cta.filter((a) => a.getAttribute("target"));
        expect(external.length).toBeGreaterThan(0);
        for (const a of external) expect(a.textContent).toContain("(new tab)");
        for (const a of cta.filter((a) => !a.getAttribute("target"))) {
            expect(a.textContent).not.toContain("(new tab)");
        }
    });

    it("reads the run, the report, the rows and the workflows once each", async () => {
        const mounted = await mount();
        el = mounted.el;
        expect(requests).toEqual([
            "GET /api/analysis-batches/runs/r1",
            "GET /api/analysis-batches/runs/r1/report?lang=en",
            "GET /api/analysis-batches/runs/r1/rows?lang=en",
            "GET /api/analysis-batches/fields",
        ]);
    });

    it("reads the report and the rows again after another step wrote to the run", async () => {
        const runStore = campaignStores(
            createCampaignApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const first = await mount(runStore);
        await runStore("r1").api.publish("r1");
        ko.removeNode(first.el);
        const second = await mount(runStore);
        el = second.el;
        expect(requests).toContain(
            "GET /api/analysis-batches/runs/r1/report?lang=en",
        );
        expect(requests).toContain(
            "GET /api/analysis-batches/runs/r1/rows?lang=en",
        );
    });

    it("publishes once per click, shows what moved and reads the run again", async () => {
        const mounted = await mount();
        el = mounted.el;
        const button = el.querySelector(".ac-sum-publish button");
        expect(button.textContent).toContain("Publish these 4 drafts");
        expect(el.querySelector(".ac-sum-publish").textContent).toContain(
            "2 analyses",
        );
        run.drafts = 0;
        requests.length = 0;
        button.click();
        button.click();
        await settle();
        expect(requests.filter((r) => r.startsWith("POST"))).toEqual([
            "POST /api/analysis-batches/runs/r1/publish",
        ]);
        expect(requests).toContain("GET /api/analysis-batches/runs/r1");
        expect(el.querySelector(".ac-sum-publish button")).toBeNull();
        expect(el.querySelector(".ac-sum-publish").textContent).toContain(
            "4 drafts published",
        );
    });

    it("shows the reviewer sentence to a non-reviewer, and when the server refuses", async () => {
        run.can_publish = false;
        let mounted = await mount();
        el = mounted.el;
        expect(el.querySelector(".ac-sum-publish button")).toBeNull();
        expect(el.querySelector(".ac-sum-publish").textContent).toContain(
            "Only a member of the « Resource Reviewer » group can publish these drafts.",
        );
        ko.removeNode(el);
        run.can_publish = true;
        publishAnswer = {
            status: 403,
            json: { error: "not_reviewer", message: "Not a reviewer." },
        };
        mounted = await mount();
        el = mounted.el;
        el.querySelector(".ac-sum-publish button").click();
        await settle();
        expect(el.querySelector(".ac-sum-publish button")).toBeNull();
        expect(el.querySelector(".ac-sum-publish").textContent).toContain(
            "can publish these drafts",
        );
    });

    it("closes the error of a failed publication, and keeps the one of a failed read", async () => {
        publishAnswer = {
            status: 500,
            json: { error: "boom", message: "The server broke." },
        };
        const mounted = await mount();
        el = mounted.el;
        el.querySelector(".ac-sum-publish button").click();
        await settle();
        const alert = el.querySelector(".mf-alert");
        expect(alert.textContent).toContain("The server broke.");
        alert.querySelector(".close").click();
        await settle();
        expect(alert.style.display).toBe("none");
    });

    it("points back to the creation step while the campaign is still being written", async () => {
        run.state = "writing";
        const mounted = await mount();
        el = mounted.el;
        expect(el.textContent).toContain("still being created");
        expect(el.querySelector(".bbma-summary-footer")).toBeNull();
        expect(requests).toEqual(["GET /api/analysis-batches/runs/r1"]);
        expect(mounted.form.complete()).toBe(false);
        el.querySelector(".mf-note button").click();
        expect(mounted.goToStep).toHaveBeenCalledWith("ac-create");
    });

    it("shows a deleted campaign, what it removed and what it kept, and no action", async () => {
        run.state = "undone";
        report = UNDO_REPORT;
        const mounted = await mount();
        el = mounted.el;
        const text = el.textContent;
        expect(text).toContain("This campaign has been deleted.");
        expect(text).toContain("2 analyses removed");
        expect(text).toContain("1 sample removed");
        expect(text).toContain("1 item kept: Folio 12r (Component)");
        expect(el.querySelector(".bbma-summary-footer")).toBeNull();
        expect(el.querySelector("button")).toBeNull();
        expect(mounted.form.complete()).toBe(false);
    });

    it("counts the manifests and images a written run published and says what « Delete » does to them", async () => {
        report.manifests = 2;
        report.images = 14;
        const mounted = await mount();
        el = mounted.el;
        const metrics = [...el.querySelectorAll(".bbma-summary-metric")].map(
            (m) => m.textContent.replace(/\s+/g, " ").trim(),
        );
        expect(metrics).toContain("14 images published");
        expect(metrics).toContain("2 image manifests created");
        expect(el.textContent).toContain(
            "The image server may keep a cached copy",
        );
    });

    it("shows the manifests a deleted campaign removed and the ones it kept, with why", async () => {
        run.state = "undone";
        report = {
            removed: { analyses: 1, manifests: 2 },
            kept: [
                {
                    kind: "manifest",
                    name: "<b>XRF</b>",
                    label: "A view carries an annotation.",
                },
            ],
            failed: 0,
        };
        const mounted = await mount();
        el = mounted.el;
        const text = el.textContent;
        expect(text).toContain("2 image manifests removed");
        expect(text).toContain(
            "Images of <b>XRF</b> (A view carries an annotation.)",
        );
        expect(el.querySelector("b")).toBeNull();
    });

    it("says an undo left a failure", async () => {
        run.state = "undone";
        report = { removed: { analyses: 1 }, kept: [], failed: 2 };
        const mounted = await mount();
        el = mounted.el;
        expect(el.textContent).toContain("2 additions could not be removed");
        expect(
            el.querySelector(".mf-note-warn, .alert-warning"),
        ).not.toBeNull();
    });

    it("says the run is gone when the server does not know it", async () => {
        window.fetch = vi.fn(async () => ({
            ok: false,
            status: 404,
            text: async () => "",
        }));
        const form = { workflowId: "r1", complete: ko.observable(false) };
        el = document.createElement("div");
        el.innerHTML =
            '<ac-summary-step params="form: form, documentStep: null"></ac-summary-step>';
        document.body.appendChild(el);
        ko.applyBindings({ form }, el);
        await settle();
        expect(el.textContent).toContain("no longer exists");
        expect(el.querySelector("button")).toBeNull();
    });

    it("shows a failed read as its message and keeps the page standing", async () => {
        window.fetch = vi.fn(async () => ({
            ok: false,
            status: 500,
            text: async () =>
                JSON.stringify({ error: "boom", message: "The server broke." }),
        }));
        const form = { workflowId: "r1", complete: ko.observable(false) };
        el = document.createElement("div");
        el.innerHTML =
            '<ac-summary-step params="form: form"></ac-summary-step>';
        document.body.appendChild(el);
        ko.applyBindings({ form }, el);
        await settle();
        const alert = el.querySelector(".alert-danger");
        expect(alert.textContent.trim()).toBe("The server broke.");
        expect(alert.querySelector(".close")).toBeNull();
    });

    it("shares the run store: a second visit asks nothing the store holds", async () => {
        const runStore = campaignStores(
            createCampaignApi({ transactionReverseUrl: (id) => "/tx/" + id }),
        );
        const first = await mount(runStore);
        expect(requests.length).toBeGreaterThan(0);
        document.body.removeChild(first.el);
        await mount(runStore);
        expect(window.fetch.mock.calls).toHaveLength(0);
    });
});
