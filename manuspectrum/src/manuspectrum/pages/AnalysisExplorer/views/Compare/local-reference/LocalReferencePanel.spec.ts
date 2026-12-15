import { flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import LocalReferencePanel from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/LocalReferencePanel.vue";

import {
    installDialog,
    pressEscape,
} from "@/manuspectrum/pages/AnalysisExplorer/testing/dialog.ts";

import type { VueWrapper } from "@vue/test-utils";

const FORS = [
    "# Lab reference",
    "# FORS 350-2500 nm",
    "Wavelength (nm);Reflectance (%);Std",
    "350,0;8,41;0,12",
    "351,0;8,44;0,12",
    "352,0;8,46;0,11",
    "353,0;42,0;0,11",
    "354,0;72,0;0,12",
].join("\n");

const PLAIN = ["x,y", "400,0.1", "500,0.2", "600,0.3", "700,0.4"].join("\n");
const TWO_Y = ["x,a,b", "1,1,2", "2,3,4", "3,5,6"].join("\n");

const file = (
    text: string,
    name = "ref.csv",
    bytes?: Uint8Array<ArrayBuffer>,
) => new File([bytes ?? text], name);

let removeDialog: () => void;
let wrapper: VueWrapper | null = null;

beforeEach(() => {
    removeDialog = installDialog();
    // jsdom's Blob has no arrayBuffer(); browsers do.
    if (!Blob.prototype.arrayBuffer) {
        Blob.prototype.arrayBuffer = function (this: Blob) {
            return new Promise<ArrayBuffer>((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result as ArrayBuffer);
                reader.onerror = () => reject(reader.error);
                reader.readAsArrayBuffer(this);
            });
        };
    }
});
afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
    removeDialog();
});

async function open(
    source: File,
    props: Record<string, unknown> = {},
): Promise<VueWrapper> {
    wrapper = mount(LocalReferencePanel, {
        attachTo: document.body,
        props: {
            file: source,
            destination: { x: "Wavelength (nm)", y: "Reflectance (0-1)" },
            windowX: { min: 350, max: 2500, count: 100 },
            windowYMax: 0.7,
            initial: null,
            free: 5,
            numbers: [1, 2, 3, 4, 5],
            ...props,
        },
    });
    const mounted = wrapper;
    await vi.waitFor(() =>
        expect(mounted.find(".refusal, table").exists()).toBe(true),
    );
    return wrapper;
}

const chips = (w: VueWrapper) => w.findAll("button.role");
const roleOf = (w: VueWrapper) => chips(w).map((chip) => chip.text());
const add = (w: VueWrapper) => w.find("[data-action='add']");

describe("LocalReferencePanel", () => {
    it("shows the detected reading and the destination", async () => {
        const w = await open(file(FORS, "outremer.csv"));
        expect(w.find("dialog").attributes("open")).toBeDefined();
        expect(w.text()).toContain("outremer.csv");
        expect(w.text()).toContain(
            "This window plots Reflectance (0-1) against Wavelength (nm).",
        );
        expect(w.find(".detect").text()).toContain("semicolon");
        expect(w.find(".detect").text()).toContain("decimal comma");
        expect(w.find(".detect").text()).toContain("2 comment lines");
        expect(roleOf(w)).toEqual(["X", "Y", "–"]);
        expect(w.text()).toContain("Wavelength (nm)");
    });

    it("omits the zero and absent parts of the detected reading", async () => {
        const w = await open(file(PLAIN));
        expect(w.find(".detect").text()).not.toContain("comment");
        expect(w.find(".detect").text()).toContain("1 header line");
        w.unmount();
        const bare = await open(file("1,2\n2,3\n3,4\n4,5"));
        expect(bare.find(".detect").text()).not.toContain("header");
        expect(bare.find(".detect").text()).not.toContain("comment");
    });

    it("formats the preview values in the page language", async () => {
        document.documentElement.lang = "fr";
        try {
            const w = await open(file(FORS));
            const cells = w.findAll("table td").map((cell) => cell.text());
            expect(cells).toContain("8,41");
            expect(cells).not.toContain("8.41");
        } finally {
            document.documentElement.lang = "";
        }
    });

    it("rounds the values of the % suggestion to 3 significant digits", async () => {
        const w = await open(file(FORS), { windowYMax: 0.75183 });
        expect(w.find(".reason").text()).toContain("0.752");
        expect(w.find(".reason").text()).not.toContain("0.75183");
    });

    it("never interprets the file name or the axis titles as HTML", async () => {
        const w = await open(file(PLAIN, "<b>x</b>.csv"), {
            destination: { x: "<i>x</i>", y: "<u>y</u>" },
        });
        expect(w.find("dialog b, dialog i, dialog u").exists()).toBe(false);
        expect(w.text()).toContain("<b>x</b>.csv");
        expect(w.text()).toContain("<u>y</u>");
    });

    it("cycles a column role and keeps one X", async () => {
        const w = await open(file(FORS));
        await chips(w)[2].trigger("click");
        expect(roleOf(w)).toEqual(["X", "Y", "Y"]);
        expect(chips(w)[2].attributes("aria-pressed")).toBe("true");
        await chips(w)[2].trigger("click");
        expect(roleOf(w)).toEqual(["–", "Y", "X"]);
        await chips(w)[2].trigger("click");
        expect(roleOf(w)).toEqual(["–", "Y", "X"]);
        await chips(w)[1].trigger("click");
        expect(roleOf(w)).toEqual(["–", "X", "–"]);
        expect(add(w).attributes("disabled")).toBeDefined();
        expect(w.findAll("tbody tr")).toHaveLength(5);
    });

    it("names the Y unit choice « fraction (0–1) / percent (%) »", async () => {
        const w = await open(file(FORS));
        expect(w.find(".percent").text()).toContain("Y unit");
        expect(w.find("[data-percent='off']").text()).toBe("Fraction (0–1)");
        expect(w.find("[data-percent='on']").text()).toBe("Percent (%)");
    });

    it("pre-sets Percent (%) when the file tops out near 100", async () => {
        const w = await open(file(FORS));
        const on = w.find("[data-percent='on']");
        expect(on.attributes("aria-pressed")).toBe("true");
        expect(w.find(".reason").text()).toContain("72");
        expect(w.find(".reason").text()).toContain("0.7");
        await w.find("[data-percent='off']").trigger("click");
        expect(on.attributes("aria-pressed")).toBe("false");
    });

    it("does not suggest Percent (%) when the file is already 0-1", async () => {
        const w = await open(file(PLAIN));
        expect(w.find("[data-percent='off']").attributes("aria-pressed")).toBe(
            "true",
        );
        expect(w.find(".reason").exists()).toBe(false);
    });

    it("is silent when the file covers the window", async () => {
        const w = await open(file(PLAIN), {
            windowX: { min: 450, max: 650, count: 10 },
        });
        expect(w.find(".range").exists()).toBe(false);
        expect(add(w).text()).toBe("Add R1");
    });

    it("says partial", async () => {
        const w = await open(file(PLAIN), {
            windowX: { min: 300, max: 650, count: 10 },
        });
        expect(w.find(".range").text()).toBe(
            "This reference covers 400–700; the window's curves 300–650.",
        );
        expect(add(w).text()).toBe("Add R1");
    });

    it("says none and offers Add anyway", async () => {
        const w = await open(file(PLAIN), {
            windowX: { min: 1000, max: 2000, count: 10 },
        });
        expect(w.find(".range").text()).toContain(
            "No X value in common with the window's curves (file 400–700, window 1,000–2,000)",
        );
        expect(add(w).text()).toBe("Add anyway");
    });

    const reading = (over: Record<string, unknown> = {}) => ({
        separator: ",",
        decimalComma: false,
        skipLines: 0,
        xColumn: 0,
        yColumns: [1],
        percent: false,
        ...over,
    });

    async function added(w: VueWrapper) {
        await add(w).trigger("click");
        return w.emitted("add")![0] as [
            { x: number[]; y: number[] }[],
            { separator: string; skipLines: number; percent: boolean },
        ];
    }

    it("reads a new file by its own sniff, not by the last file's separator", async () => {
        const w = await open(file("x,y\n1,0.1\n2,0.2\n3,0.3\n"), {
            remembered: reading({ separator: ";", decimalComma: true }),
        });
        const [series, used] = await added(w);
        expect(used.separator).toBe(",");
        expect(series[0].x).toEqual([1, 2, 3]);
    });

    it("takes the lines to skip from the new file, not from the last one", async () => {
        const w = await open(file("1,2\n2,3\n3,4\n4,5"), {
            remembered: reading({ skipLines: 3 }),
        });
        const [series] = await added(w);
        expect(series[0].x).toEqual([1, 2, 3, 4]);
    });

    it("does not divide a 0–1 file by 100 because the last one was in %", async () => {
        const w = await open(file("x,y\n1,0.1\n2,0.2\n3,0.3\n"), {
            remembered: reading({ percent: true }),
        });
        const [series, used] = await added(w);
        expect(used.percent).toBe(false);
        expect(series[0].y).toEqual([0.1, 0.2, 0.3]);
    });

    it("keeps the remembered column roles when they fit the new file", async () => {
        const w = await open(file("x,a,b\n1,10,20\n2,11,21\n3,12,22\n"), {
            remembered: reading({ yColumns: [2] }),
        });
        const [series] = await added(w);
        expect(series[0].y).toEqual([20, 21, 22].map((v) => v / 100));
    });

    it("applies a reference's full reading on « Reading… »", async () => {
        const w = await open(file(FORS), {
            initial: reading({
                separator: ";",
                decimalComma: true,
                skipLines: 2,
                percent: false,
            }),
        });
        const [series, used] = await added(w);
        expect(used).toMatchObject({
            separator: ";",
            skipLines: 2,
            percent: false,
        });
        expect(series[0].y[0]).toBeCloseTo(8.41, 6);
    });

    it("applies the stored reading whole on « Reading… », even when the sniff sees fewer columns", async () => {
        const text = "x;a;b\n1;1,5;2,5\n2;1,6;2,6\n3;1,7;2,7\n";
        const w = await open(file(text), {
            initial: reading({
                separator: ";",
                decimalComma: true,
                skipLines: 1,
                yColumns: [2],
            }),
            replacing: true,
            windowX: null,
            free: 1,
            numbers: [1],
        });
        const [series, used] = await added(w);
        expect(used.separator).toBe(";");
        expect(series[0].y).toEqual([2.5, 2.6, 2.7]);
    });

    it("says Update and never the places-left notice when replacing", async () => {
        const w = await open(file("x,a,b\n1,1,2\n2,3,4\n3,5,6\n"), {
            initial: reading({ yColumns: [1, 2] }),
            replacing: true,
            windowX: null,
            free: 1,
            numbers: [2],
        });
        expect(add(w).text()).toBe("Update R2");
        expect(w.find(".notice").exists()).toBe(false);
    });

    it("emits the series and the reading on Add", async () => {
        const w = await open(file(FORS), { numbers: [3] });
        expect(add(w).text()).toBe("Add R3");
        await add(w).trigger("click");
        const [series, reading] = w.emitted("add")![0] as [
            { name: string; x: number[]; y: number[] }[],
            { percent: boolean; xColumn: number; yColumns: number[] },
        ];
        expect(series).toHaveLength(1);
        expect(series[0].name).toBe("Reflectance (%)");
        expect(series[0].x).toEqual([350, 351, 352, 353, 354]);
        expect(series[0].y[0]).toBeCloseTo(0.0841, 6);
        expect(reading).toMatchObject({
            percent: true,
            xColumn: 0,
            yColumns: [1],
        });
        expect(w.emitted("cancel")).toBeUndefined();
    });

    it("emits the values as supplied when Percent (%) is switched off", async () => {
        const w = await open(file(FORS));
        await w.find("[data-percent='off']").trigger("click");
        await add(w).trigger("click");
        const [series] = w.emitted("add")![0] as [{ y: number[] }[]];
        expect(series[0].y[0]).toBeCloseTo(8.41, 6);
    });

    it("re-reads when a reading option changes", async () => {
        const w = await open(file(TWO_Y));
        await w.find(".link").trigger("click");
        await w.find("[data-field='separator']").setValue(";");
        expect(w.find(".refusal").exists()).toBe(true);
        expect(add(w).attributes("disabled")).toBeDefined();
        await w.find("[data-field='separator']").setValue(",");
        expect(w.find(".refusal").exists()).toBe(false);
    });

    it("refuses Y columns beyond the places left", async () => {
        const w = await open(file(TWO_Y), { free: 1, numbers: [4] });
        await chips(w)[2].trigger("click");
        expect(roleOf(w)).toEqual(["X", "Y", "Y"]);
        expect(w.find(".notice").text()).toContain("Only 1 place is left");
        await add(w).trigger("click");
        const [series] = w.emitted("add")![0] as [unknown[]];
        expect(series).toHaveLength(1);
    });

    it("names every number it assigns", async () => {
        const w = await open(file(TWO_Y), {
            numbers: [2, 4],
            windowX: { min: 1, max: 3, count: 3 },
        });
        await chips(w)[2].trigger("click");
        expect(add(w).text()).toBe("Add R2, R4");
    });

    it("shows an explained refusal for a binary file", async () => {
        const bytes = new Uint8Array([0x4f, 0x50, 0x00, 0x01, 0x02]);
        const w = await open(file("", "scan.0", bytes));
        expect(w.find(".refusal").text()).toContain("binary file");
        expect(w.find("table").exists()).toBe(false);
        expect(add(w).exists()).toBe(false);
        expect(w.find("[data-action='cancel']").exists()).toBe(true);
    });

    it("shows an explained refusal for a file that is too large", async () => {
        const big = new File([new Uint8Array(5 * 1024 * 1024 + 1)], "big.csv");
        const w = await open(big);
        expect(w.find(".refusal").text()).toContain("larger than 5 MB");
        expect(w.find("table").exists()).toBe(false);
        expect(add(w).exists()).toBe(false);
    });

    it("is usable with the keyboard", async () => {
        const w = await open(file(FORS));
        for (const chip of chips(w)) {
            expect(chip.element.tagName).toBe("BUTTON");
            expect(chip.attributes("tabindex")).toBeUndefined();
        }
        const third = chips(w)[2].element as HTMLButtonElement;
        third.focus();
        third.click();
        await flushPromises();
        expect(roleOf(w)).toEqual(["X", "Y", "Y"]);
        pressEscape(w.find("dialog").element as HTMLDialogElement);
        await flushPromises();
        expect(w.emitted("cancel")).toHaveLength(1);
        expect(w.emitted("add")).toBeUndefined();
    });

    it("emits cancel once from the Cancel button", async () => {
        const w = await open(file(PLAIN));
        await w.find("[data-action='cancel']").trigger("click");
        await flushPromises();
        expect(w.emitted("cancel")).toHaveLength(1);
    });

    it("names the columns after the reading when an option changes", async () => {
        const w = await open(
            file(["A;B", "H1;H2", "1;2", "3;4", "5;6"].join("\n")),
        );
        expect(w.findAll(".names th").map((th) => th.text())).toEqual([
            "H1",
            "H2",
        ]);
        await w.find(".link").trigger("click");
        await w.find("[data-field='skip']").setValue("3");
        expect(w.findAll(".names th").map((th) => th.text())).toEqual([
            "Column 1",
            "Column 2",
        ]);
    });

    it("emphasises the axis titles with elements, not markup", async () => {
        const w = await open(file(PLAIN), {
            destination: { x: "<i>x</i>", y: "Reflectance" },
        });
        expect(w.findAll(".destination strong").map((el) => el.text())).toEqual(
            ["Reflectance", "<i>x</i>"],
        );
        expect(w.find(".destination i").exists()).toBe(false);
    });
});
