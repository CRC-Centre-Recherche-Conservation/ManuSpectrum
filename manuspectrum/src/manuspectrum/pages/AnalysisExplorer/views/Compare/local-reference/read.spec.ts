import { describe, expect, it } from "vitest";

import {
    MAX_FILE_BYTES,
    decodeFile,
    readReference,
    sniff,
    type Reading,
    type Sniffed,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/read.ts";
import { PISTACHIO_COBALT_BLUE } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/fixtures/pistachio-cobalt-blue.ts";

const label = (i: number) => `Column ${i + 1}`;
const encode = (text: string) => new TextEncoder().encode(text).buffer;

const sniffed = (text: string): Sniffed => {
    const result = sniff(text, label);
    if ("failure" in result) throw new Error(result.failure);
    return result;
};

const reading = (over: Partial<Reading> = {}): Reading => ({
    separator: ",",
    decimalComma: false,
    skipLines: 0,
    xColumn: 0,
    yColumns: [1],
    percent: false,
    ...over,
});

const series = (text: string, r: Reading) => {
    const result = readReference(text, r, label);
    if ("failure" in result) throw new Error(result.failure);
    return result.series;
};

describe("decodeFile", () => {
    it("strips a UTF-8 BOM", () => {
        const bytes = new Uint8Array([0xef, 0xbb, 0xbf, 0x78, 0x2c, 0x79]);
        expect(decodeFile(bytes.buffer)).toEqual({ text: "x,y" });
    });

    it("decodes UTF-16 LE with its BOM", () => {
        const bytes = new Uint8Array([
            0xff, 0xfe, 0x31, 0x00, 0x2c, 0x00, 0x32, 0x00,
        ]);
        expect(decodeFile(bytes.buffer)).toEqual({ text: "1,2" });
    });

    it("decodes UTF-16 BE with its BOM", () => {
        const bytes = new Uint8Array([
            0xfe, 0xff, 0x00, 0x31, 0x00, 0x2c, 0x00, 0x32,
        ]);
        expect(decodeFile(bytes.buffer)).toEqual({ text: "1,2" });
    });

    it("refuses a file with a NUL byte as binary", () => {
        const bytes = new Uint8Array([0x31, 0x2c, 0x00, 0x32]);
        expect(decodeFile(bytes.buffer)).toEqual({ failure: "binary" });
    });

    it("refuses a file over 5 MB", () => {
        expect(decodeFile(new ArrayBuffer(MAX_FILE_BYTES + 1))).toEqual({
            failure: "too-large",
        });
    });

    it("refuses an empty file", () => {
        expect(decodeFile(new ArrayBuffer(0))).toEqual({ failure: "empty" });
    });
});

describe("sniff", () => {
    it("sniffs the PISTACHIO sample", () => {
        const s = sniffed(PISTACHIO_COBALT_BLUE);
        expect(s.reading.separator).toBe(",");
        expect(s.reading.decimalComma).toBe(false);
        expect(s.headerLine).toBe(false);
        expect(s.commentLines).toBe(0);
        expect(s.reading.xColumn).toBe(0);
        expect(s.reading.yColumns).toEqual([1]);
        expect(s.preview[0]).toEqual([399.2094, 0]);
        expect(s.preview).toHaveLength(6);
    });

    it("sniffs a lab export with comments, a header, semicolons and decimal commas", () => {
        const s = sniffed(
            "# Lab reference\n# FORS 350-2500 nm\nWavelength (nm);Reflectance (%);Std\n350,0;8,41;0,12\n351,0;8,44;0,12\n",
        );
        expect(s.reading.separator).toBe(";");
        expect(s.reading.decimalComma).toBe(true);
        expect(s.commentLines).toBe(2);
        expect(s.headerLine).toBe(true);
        expect(s.reading.skipLines).toBe(3);
        expect(s.columns).toEqual([
            "Wavelength (nm)",
            "Reflectance (%)",
            "Std",
        ]);
        expect(s.reading.yColumns).toEqual([1]);
        expect(s.preview[0]).toEqual([350, 8.41, 0.12]);
    });

    it("reads a BOM file with a header row", () => {
        const decoded = decodeFile(encode("﻿x,y\n1,2\n3,4\n"));
        if (!("text" in decoded)) throw new Error(decoded.failure);
        const s = sniffed(decoded.text);
        expect(s.columns).toEqual(["x", "y"]);
        expect(s.preview).toEqual([
            [1, 2],
            [3, 4],
        ]);
    });

    it("reads whitespace-separated columns", () => {
        const s = sniffed("708.23   0.90\n716.37   0.95\n");
        expect(s.reading.separator).toBe("whitespace");
        expect(s.preview).toEqual([
            [708.23, 0.9],
            [716.37, 0.95],
        ]);
    });

    it("never assumes a decimal comma when the separator is a comma", () => {
        const s = sniffed("350,0,8,41\n351,0,8,44\n");
        expect(s.reading.separator).toBe(",");
        expect(s.reading.decimalComma).toBe(false);
        expect(s.columns).toHaveLength(4);
    });

    it("reads tab-separated values", () => {
        const s = sniffed("350\t0.1\n351\t0.2\n");
        expect(s.reading.separator).toBe("\t");
        expect(s.preview).toEqual([
            [350, 0.1],
            [351, 0.2],
        ]);
    });

    it("names columns through the caller when there is no header", () => {
        expect(sniffed("1,2\n3,4\n").columns).toEqual(["Column 1", "Column 2"]);
    });

    it("refuses a file with no numeric row", () => {
        expect(sniff("a,b\nc,d\n", label)).toEqual({ failure: "no-numbers" });
    });

    it("refuses an empty text", () => {
        expect(sniff("  \n\n", label)).toEqual({ failure: "empty" });
    });
});

describe("readReference", () => {
    it("reads the PISTACHIO sample through its sniffed reading", () => {
        const s = sniffed(PISTACHIO_COBALT_BLUE);
        const [one] = series(PISTACHIO_COBALT_BLUE, s.reading);
        expect(one.x).toHaveLength(60);
        expect(one.x[0]).toBeCloseTo(399.2094, 4);
    });

    it("reads a lab export with its decimal commas", () => {
        const text =
            "# c\nWavelength;Reflectance (%)\n350,0;8,41\n351,0;8,44\n";
        const s = sniffed(text);
        const [one] = series(text, s.reading);
        expect(one.name).toBe("Reflectance (%)");
        expect(one.x).toEqual([350, 351]);
        expect(one.y).toEqual([8.41, 8.44]);
    });

    it("reads several Y columns as several series", () => {
        const text = "x,a,b\n1,2,3\n4,5,6\n";
        const out = series(text, reading({ skipLines: 1, yColumns: [1, 2] }));
        expect(out.map((s) => s.name)).toEqual(["a", "b"]);
        expect(out[1].y).toEqual([3, 6]);
    });

    it("reads a Y column other than the first one", () => {
        const text = "x,a,b\n1,2,3\n4,5,6\n";
        const out = series(text, reading({ skipLines: 1, yColumns: [2] }));
        expect(out).toHaveLength(1);
        expect(out[0].y).toEqual([3, 6]);
    });

    it("ignores a Y column that is the X column", () => {
        const text = "a,x,b\n1,10,2\n3,11,4\n";
        const out = series(
            text,
            reading({ skipLines: 1, xColumn: 1, yColumns: [1, 2] }),
        );
        expect(out).toHaveLength(1);
        expect(out[0].name).toBe("b");
        expect(out[0].y).toEqual([2, 4]);
    });

    it("names whitespace columns from a multi-word header", () => {
        const text =
            "Wavelength (nm)   Reflectance (%)\n350.0   8.41\n351.0   8.44\n";
        const s = sniffed(text);
        expect(s.columns).toEqual(["Wavelength (nm)", "Reflectance (%)"]);
        const [one] = series(text, s.reading);
        expect(one.name).toBe("Reflectance (%)");
    });

    it("reads whitespace and tab files", () => {
        const w = series(
            "708.23   0.90\n716.37   0.95\n",
            reading({ separator: "whitespace" }),
        );
        expect(w[0].y).toEqual([0.9, 0.95]);
        const t = series("1\t2\n3\t4\n", reading({ separator: "\t" }));
        expect(t[0].x).toEqual([1, 3]);
    });

    it("divides by 100 when percent is set", () => {
        const [one] = series("350,8.41\n", reading({ percent: true }));
        expect(one.y[0]).toBeCloseTo(0.0841, 10);
    });

    it("drops rows whose X or Y is not a number", () => {
        const [one] = series("1,2\n2,\n3,NaN\n4,5\n", reading());
        expect(one.x).toEqual([1, 4]);
        expect(one.y).toEqual([2, 5]);
    });

    it("keeps a decreasing X as it is", () => {
        const [one] = series("3,1\n2,2\n1,3\n", reading());
        expect(one.x).toEqual([3, 2, 1]);
    });

    it("refuses a file with no numeric row", () => {
        expect(readReference("a,b\nc,d\n", reading(), label)).toEqual({
            failure: "no-numbers",
        });
    });

    it("refuses over 200 000 points", () => {
        const text = Array.from({ length: 200_001 }, (_, i) => `${i},1`).join(
            "\n",
        );
        expect(readReference(text, reading(), label)).toEqual({
            failure: "too-many-points",
        });
    });
});
