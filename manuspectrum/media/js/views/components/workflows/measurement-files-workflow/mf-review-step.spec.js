import { beforeEach, describe, expect, it, vi } from "vitest";

/**
 * Binds the real Review step, picker and dictionary templates (Django tags
 * stripped to their English text) to the real view models over a fake
 * `fetch`: what the step shows and sends, not the pure rules (those have
 * their specs in `utils/measurement-files/`).
 */
const tpl = vi.hoisted(async () => {
    const fs = await import("fs");
    const read = (name) =>
        fs
            .readFileSync(
                `manuspectrum/templates/views/components/workflows/measurement-files-workflow/${name}.htm`,
                "utf8",
            )
            .replace("{% load i18n %}", "")
            .replace(/\{#.*?#\}/gs, "")
            .replace(
                /\{%\s*trans\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*%\}/g,
                (m, a, b) => a || b,
            );
    return {
        "mf-review-step": read("mf-review-step"),
        "mf-analysis-picker": read("mf-analysis-picker"),
        "mf-codes-dialog": read("mf-codes-dialog"),
    };
});
vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        translations: {},
        urls: { transaction_reverse: (id) => "/tx/" + id },
    },
}));

vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-review-step.htm",
    async () => ({ default: (await tpl)["mf-review-step"] }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-analysis-picker.htm",
    async () => ({ default: (await tpl)["mf-analysis-picker"] }),
);
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-codes-dialog.htm",
    async () => ({ default: (await tpl)["mf-codes-dialog"] }),
);

import ko from "knockout";
import "views/components/workflows/measurement-files-workflow/mf-review-step";

const row = (id, over = {}) => ({
    id,
    origin: "upload",
    name: id + ".asd",
    relative_dir: "",
    format: "asd",
    outcome: "csv",
    state: "prepared",
    decision: "pending",
    cause: "near_name",
    cause_label: "Near name",
    reason: "",
    reason_label: "",
    error: "",
    error_label: "",
    content_family: "fors",
    analysis: { id: "a1", label: "Analysis 1" },
    proposed_analysis_id: "a1",
    technique: { preset: "fors", label: "FORS" },
    display: { config_id: null, name: "Auto", source: "technique", auto: true },
    tokens: [
        { piece: "f1r", meaning: "folio", source: "name" },
        { piece: "Q9", meaning: "unknown_code", source: "name" },
    ],
    paired_item_id: null,
    group_folio: "f1r",
    group: "",
    ...over,
});

const ROWS = [
    row("r1", { decision: "ready", cause: "" }),
    row("r2"),
    row("r3", { cause: "unknown_codes", cause_label: "Unknown codes" }),
    row("r4", {
        cause: "no_analysis",
        analysis: null,
        cause_label: "No analysis",
    }),
];

let calls;
let last;
const answer = (url, init) => {
    const method = (init && init.method) || "GET";
    calls.push(method + " " + url);
    const body = init && init.body ? JSON.parse(init.body) : null;
    if (/\/decisions\/undo$/.test(url)) {
        last = {
            id: 1,
            action: "set_aside",
            items: 1,
            codes: 0,
            journal: 0,
            created_at: "",
        };
        last = null;
        return { last_action: null, ready_to_write: false };
    }
    if (/\/decisions$/.test(url)) {
        last = {
            id: 10,
            action: body.action,
            items: 1,
            codes: 0,
            journal: 1,
            created_at: "",
        };
        return {
            changed: 1,
            skipped: [],
            ready_to_write: false,
            last_action: last,
        };
    }
    if (/\/causes$/.test(url))
        return [
            {
                cause: "unknown_codes",
                label: "Unknown codes",
                actions: ["validate_codes", "set_aside"],
                pending: 1,
                settled: 0,
            },
            {
                cause: "near_name",
                label: "Near name",
                actions: ["validate", "assign"],
                pending: 1,
                settled: 1,
            },
            {
                cause: "no_analysis",
                label: "No analysis",
                actions: ["assign", "set_aside"],
                pending: 1,
                settled: 0,
            },
        ];
    if (/\/analyses/.test(url))
        return {
            analyses: [
                {
                    id: "a1",
                    name: "Analysis 1",
                    technique: { preset: "fors", label: "FORS" },
                    folios: ["f1r"],
                    already: 1,
                    receives: 2,
                    proposed: true,
                    same_format: true,
                    editable: true,
                    files: [],
                    incoming: [],
                    after: "complete",
                },
            ],
            hidden: 2,
            totals: { analyses: 5, complete_before: 1, complete_after: 3 },
        };
    if (/\/items\?/.test(url))
        return {
            items: ROWS.map((r) => ({
                ...r,
                group: /group=folio/.test(url) ? r.group_folio : "",
            })),
            total: 4,
            page: 1,
            pages: 1,
            ready_to_write: false,
            last_action: last,
        };
    if (/\/codes$/.test(url))
        return {
            codes: [
                {
                    code: "F2",
                    family: "fors",
                    created_at: "2026-11-02T00:00:00",
                },
            ],
            families: ["fors", "ignore"],
            common: [{ code: "XRF", family: "xrf" }],
        };
    if (/\/runs\/r1$/.test(url))
        return {
            state: "review",
            counts: { total: 4, prepared: 4 },
            summary: {
                review: { ready: 1, to_decide: 2, no_analysis: 1, aside: 0 },
            },
            ready_to_write: false,
            recent: [],
        };
    throw new Error("unexpected " + url);
};

const tick = () => new Promise((r) => setTimeout(r, 0));
const settle = async () => {
    for (let i = 0; i < 40; i += 1) await tick();
};

const mount = async () => {
    calls = [];
    last = null;
    window.fetch = vi.fn(async (url, init) => ({
        ok: true,
        status: 200,
        text: async () => JSON.stringify(answer(url, init)),
    }));
    const form = {
        workflowId: "r1",
        complete: ko.observable(true),
        value: ko.observable(null),
        savedData: ko.observable(null),
        error: ko.observable(null),
        dirty: ko.observable(false),
        setToWorkflowHistory: vi.fn(),
    };
    const el = document.createElement("div");
    el.innerHTML = '<mf-review-step params="form: form"></mf-review-step>';
    document.body.appendChild(el);
    ko.applyBindings({ form }, el);
    await settle();
    return { el, form };
};

describe("review step smoke", () => {
    beforeEach(() => {
        document.body.innerHTML = "";
    });

    it("renders the status, causes and table", async () => {
        const { el, form } = await mount();
        const text = el.textContent;
        expect(text).toContain("1 / 4 files ready");
        expect(text).toContain(
            "After this batch: 3 of 5 analyses complete (before: 1)",
        );
        expect(text).toContain(
            "3 files left to decide before continuing, of which 1 without an analysis",
        );
        expect(el.querySelectorAll(".mf-crow").length).toBe(3);
        expect(el.querySelectorAll("tr.mf-row").length).toBe(4);
        expect(el.querySelector(".mf-code-select")).not.toBeNull();
        expect(text).toContain("already .asd");
        expect(form.complete()).toBe(false);
        expect(form.value()).toEqual({
            run_id: "r1",
            journal: 0,
            last_id: null,
        });
    });

    it("decides a cause, shows the toast and the history value", async () => {
        const { el, form } = await mount();
        const btn = [...el.querySelectorAll(".mf-crow-acts button")].find(
            (b) =>
                b.textContent.includes("Do not add them") ||
                b.textContent.includes("Set these files aside"),
        );
        expect(btn).toBeTruthy();
        btn.click();
        await settle();
        expect(
            calls.some((c) => c.startsWith("POST") && c.endsWith("/decisions")),
        ).toBe(true);
        expect(el.querySelector(".mf-toast").textContent).toContain(
            "1 file updated",
        );
        expect(form.value().journal).toBe(1);
        expect(el.textContent).toContain("Last action: Set aside · 1 file");
    });

    it("opens the picker from a row, closes it on Escape and returns focus", async () => {
        const { el } = await mount();
        const trigger = el.querySelector(".mf-ana-btn");
        trigger.focus();
        trigger.click();
        await settle();
        const dialog = el.querySelector(".mf-modal");
        expect(dialog).not.toBeNull();
        expect(dialog.textContent).toContain("proposed");
        expect(dialog.textContent).toContain("2 others outside the filters");
        expect(document.activeElement).toBe(dialog);
        el.querySelector(".mf-modal-back").dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
        );
        await settle();
        expect(el.querySelector(".mf-modal")).toBeNull();
        expect(document.activeElement).toBe(trigger);
    });

    it("opens the dictionary with the one-letter rule", async () => {
        const { el } = await mount();
        el.querySelector(".mf-dict-link").click();
        await settle();
        const text = el.querySelector(".mf-modal").textContent;
        expect(text).toContain("followed by a number");
        expect(text).toContain("common to all");
        expect(text).toContain("F2");
    });

    it("saves with the notice while files wait, and resets", async () => {
        const { el, form } = await mount();
        const errors = [];
        form.error.subscribe((v) => v && errors.push(v));
        await form.save();
        expect(errors[0]).toBe(
            "Saved. 3 files left to decide before the next step.",
        );
        expect(form.savedData()).toEqual({
            run_id: "r1",
            journal: 0,
            last_id: null,
        });
        expect(form.complete()).toBe(false);
        await form.reset();
        expect(el.querySelector(".mf-review")).not.toBeNull();
    });

    it("selects rows into the bulk bar, groups, searches, validates codes and undoes", async () => {
        const { el } = await mount();
        const boxes = el.querySelectorAll("tr.mf-row input[type=checkbox]");
        boxes[1].checked = true;
        boxes[1].dispatchEvent(new Event("change", { bubbles: true }));
        await settle();
        expect(el.querySelector(".mf-bulk").textContent).toContain(
            "1 file selected",
        );
        const bulkLabels = [...el.querySelectorAll(".mf-bulk button")].map(
            (b) => b.textContent.trim(),
        );
        expect(bulkLabels).toContain("Change the analysis…");
        expect(bulkLabels).toContain("Validate");
        // grouping
        const select = el.querySelector(".mf-ctl-inline select");
        select.value = "folio";
        select.dispatchEvent(new Event("change", { bubbles: true }));
        await settle();
        expect(calls.some((c) => c.includes("group=folio"))).toBe(true);
        expect(el.querySelector("tr.mf-grp")).not.toBeNull();
        expect(el.querySelector("tr.mf-grp").textContent).toContain("Folio");
        // search debounce
        const search = el.querySelector(".mf-searchbox input");
        search.value = "abc";
        search.dispatchEvent(new Event("input", { bubbles: true }));
        await new Promise((r) => setTimeout(r, 400));
        await settle();
        expect(calls.some((c) => c.includes("q=abc"))).toBe(true);
        // validate codes: disabled until a family is chosen
        const validate = [...el.querySelectorAll(".mf-crow-acts button")].find(
            (b) => b.textContent.includes("Validate the codes"),
        );
        expect(validate.disabled).toBe(true);
        const sel = el.querySelector(".mf-code-select");
        sel.value = "fors";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
        await settle();
        expect(validate.disabled).toBe(false);
        validate.click();
        await settle();
        const post = calls.findIndex(
            (c) => c.startsWith("POST") && c.endsWith("/decisions"),
        );
        expect(post).toBeGreaterThan(-1);
        // footer cancel
        const cancel = [...el.querySelectorAll(".mf-last-action button")][0];
        cancel.click();
        await settle();
        expect(calls.some((c) => c.endsWith("/decisions/undo"))).toBe(true);
    });
});
