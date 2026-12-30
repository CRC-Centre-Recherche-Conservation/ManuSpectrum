import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {}, urls: {} },
}));
vi.mock(
    "templates/views/components/workflows/measurement-files-workflow/mf-deposit.htm",
    async () => {
        const fs = await import("fs");
        return {
            default: fs
                .readFileSync(
                    "manuspectrum/templates/views/components/workflows/measurement-files-workflow/mf-deposit.htm",
                    "utf8",
                )
                .replace("{% load i18n %}", "")
                .replace(
                    /\{%\s*trans\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*%\}/g,
                    (m, a, b) => a || b,
                ),
        };
    },
);

import ko from "knockout";
import { ApiError } from "utils/measurement-files/api";
import { createDeposit } from "views/components/workflows/measurement-files-workflow/mf-deposit";

const settle = async () => {
    for (let i = 0; i < 10; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const KIB = 1024;

const LIMITS = {
    run_files: 100,
    file_bytes: 5 * 1024 * 1024,
    request_bytes: 1024 * KIB,
    request_files: 1,
    zip_bytes: 10 * 1024 * KIB,
};

const entry = (name, size = 10) => ({
    file: { name, size },
    relativeDir: "",
});

const build = (options = {}) => {
    const calls = [];
    const api = {
        uploadFiles: vi.fn(async (runId, entries, opts) => {
            calls.push({ runId, names: entries.map((e) => e.file.name), opts });
            return options.answer ? options.answer(entries) : { accepted: [] };
        }),
    };
    const phase = ko.observable(options.phase || "collecting");
    const uploads = ko.observableArray([]);
    const host = {
        error: ko.observable(null),
        busy: ko.observable(false),
        onError: vi.fn(),
        onSent: vi.fn(async () => {}),
        onStopped: vi.fn(async () => {}),
    };
    const model = createDeposit({
        api,
        runId: options.runId || "r9",
        phase,
        received: () => uploads().length,
        ...host,
        fileBytes: options.fileBytes,
        aloneBytes: options.aloneBytes,
        order: options.order,
        runFullTexts: options.runFullTexts,
    });
    model.canRead = ko.pureComputed(() => false);
    model.ready = ko.observable(true);
    model.hasStored = ko.pureComputed(() => false);
    model.setLimits({ ...LIMITS, ...options.limits });
    return { model, api, calls, phase, host };
};

const mount = async (model) => {
    const el = document.createElement("div");
    el.innerHTML =
        "<!-- ko component: { name: 'mf-deposit', params: { model: model } } --><!-- /ko -->";
    document.body.appendChild(el);
    ko.applyBindings({ model }, el);
    await settle();
    return el;
};

describe("mf-deposit mounted alone on a model of the factory", () => {
    beforeEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });
    afterEach(() => vi.restoreAllMocks());

    it("renders the drop zone, the two inputs of its run and the limits line", async () => {
        const { model } = build({ runId: "other-run" });
        const el = await mount(model);
        expect(el.querySelector(".mf-drop-large")).not.toBeNull();
        expect(el.querySelector("#mf-folder-input-other-run")).not.toBeNull();
        expect(el.querySelector("#mf-zip-input-other-run")).not.toBeNull();
        expect(el.querySelector(".mf-limits").textContent).toContain(
            "Up to 100 files, 5 MB per file",
        );
        model.dispose();
    });

    it("sends the files in the order the host gives, and as dropped without one", async () => {
        const reversed = (entries) => [...entries].reverse();
        const ordered = build({ order: reversed });
        await ordered.model.send([entry("a.txt"), entry("b.txt")]);
        expect(ordered.calls.map((c) => c.names)).toEqual([
            ["b.txt"],
            ["a.txt"],
        ]);
        ordered.model.dispose();
        const plain = build();
        await plain.model.send([entry("b.txt"), entry("a.txt")]);
        expect(plain.calls.map((c) => c.names)).toEqual([["b.txt"], ["a.txt"]]);
        plain.model.dispose();
    });

    it.each([
        ["run_full_bytes", "This import has reached its size limit (500 MB)."],
        ["run_full_files", "This import has reached its limit of 100 files."],
    ])("words %s with the figure of the limits", async (reason, text) => {
        const { model } = build({
            limits: { run_bytes: 500 * 1024 * KIB },
            answer: (entries) => ({
                accepted: [],
                rejected: [
                    { name: entries[0].file.name, reason, label: "Server." },
                ],
            }),
        });
        const el = await mount(model);
        await model.send([entry("a.txt")]);
        await settle();
        expect(el.textContent).toContain(text);
        expect(el.textContent).not.toContain("Server.");
        model.dispose();
    });

    it("sends two chunks when the request holds one file, on the run it was built for", async () => {
        const { model, calls, host } = build({ runId: "r2" });
        await model.send([entry("a.txt"), entry("b.txt")]);
        expect(calls.map((c) => c.names)).toEqual([["a.txt"], ["b.txt"]]);
        expect(calls.every((c) => c.runId === "r2")).toBe(true);
        expect(host.onSent).toHaveBeenCalledOnce();
        expect(model.sending()).toBe(false);
        model.dispose();
    });

    it("takes the per-file limit and the alone limit from the caller's functions", async () => {
        const seen = [];
        const { model, calls } = build({
            fileBytes: (e) => {
                seen.push(e.file.name);
                return 3 * 1024 * KIB;
            },
            aloneBytes: () => 3 * 1024 * KIB,
        });
        await model.send([entry("big.dat", 1100 * KIB), entry("s.dat", 10)]);
        expect(seen).toContain("big.dat");
        expect(calls[0].names).toEqual(["big.dat"]);
        expect(calls[0].opts.alone).toBe(true);
        expect(model.refusals()).toEqual([]);
        model.dispose();
    });

    it("shows the byte bar, its line and the announcement while sending", async () => {
        let release;
        const { model, api } = build({ runId: "r7" });
        api.uploadFiles.mockImplementationOnce(
            (runId, entries, opts) =>
                new Promise((resolve) => {
                    opts.onProgress({ loaded: 25, total: 100 });
                    release = () => resolve({ accepted: [] });
                }),
        );
        const el = await mount(model);
        const sending = model.send([entry("a.tif", 400 * KIB)]);
        await settle();
        const bar = el.querySelector('.mf-bytes [role="progressbar"]');
        expect(bar.getAttribute("aria-valuenow")).toBe("25");
        expect(el.querySelector(".mf-bytes-line").textContent).toBe(
            "100 KB / 400 KB · 25 % · 0:00",
        );
        expect(el.querySelector('[aria-live="polite"]').textContent).toBe(
            "Sending: 25 percent",
        );
        release();
        await sending;
        await settle();
        expect(el.querySelector(".mf-bytes")).toBeNull();
        model.dispose();
    });

    it("lists a refusal under the drop zone", async () => {
        const { model } = build({
            answer: () => ({
                accepted: [],
                rejected: [
                    { name: "x.exe", reason: "type", label: "Type refused." },
                ],
            }),
        });
        const el = await mount(model);
        await model.send([entry("x.exe")]);
        await settle();
        expect(el.querySelector(".mf-refusals").textContent).toContain(
            "Type refused. (1)",
        );
        model.dispose();
    });

    it("tells the host when sending stops, and lists what was not sent", async () => {
        const { model, api, host } = build({ runId: "r3" });
        api.uploadFiles.mockRejectedValueOnce(
            new ApiError(409, "run_not_collecting"),
        );
        await model.send([entry("a.txt"), entry("b.txt")]);
        await settle();
        expect(host.onStopped).toHaveBeenCalledWith("run_not_collecting");
        expect(model.unsentLines()).toHaveLength(1);
        expect(model.unsentLines()[0]).toMatchObject({ stopped: true });
        expect(model.unsentLines()[0].names).toContain("a.txt");
        model.dispose();
    });

    it("holds a batch until the host is ready, then sends it once", async () => {
        const ready = ko.observable(false);
        const api = { uploadFiles: vi.fn(async () => ({ accepted: [] })) };
        const model = createDeposit({
            api,
            runId: "r5",
            phase: ko.observable("collecting"),
            received: () => 0,
            busy: ko.observable(false),
            error: ko.observable(null),
            onError: vi.fn(),
            onSent: vi.fn(async () => {}),
            onStopped: vi.fn(async () => {}),
            ready,
        });
        model.setLimits(LIMITS);
        model.send([entry("a.txt")]);
        expect(model.collecting()).toBe(true);
        expect(model.locked()).toBe(true);
        expect(api.uploadFiles).not.toHaveBeenCalled();
        ready(true);
        await settle();
        expect(api.uploadFiles).toHaveBeenCalledOnce();
        expect(model.collecting()).toBe(false);
        model.dispose();
    });

    it("sends nothing while the run is read-only or the host is busy", async () => {
        const { model, api, phase, host } = build();
        phase("review");
        await model.send([entry("a.txt")]);
        phase("collecting");
        host.busy(true);
        await model.send([entry("a.txt")]);
        expect(api.uploadFiles).not.toHaveBeenCalled();
        model.dispose();
    });

    it("does not dispose the model it renders, and the model removes its window listeners itself", async () => {
        const { model } = build();
        const dispose = vi.spyOn(model, "dispose");
        const removed = vi.spyOn(window, "removeEventListener");
        const el = await mount(model);
        ko.removeNode(el);
        await settle();
        expect(dispose).not.toHaveBeenCalled();
        expect(removed).not.toHaveBeenCalledWith("drop", expect.anything());
        model.dispose();
        expect(removed).toHaveBeenCalledWith("drop", expect.anything());
        expect(removed).toHaveBeenCalledWith("dragover", expect.anything());
    });
});
