import { describe, expect, it } from "vitest";

import {
    MAX_FILE_BYTES,
    columnNames,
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

    it("reads every point after Excel blank separator rows", () => {
        const text =
            "Sample;Cobalt blue;\n;;\nOperator;JD;\n;;\nWavelength;Reflectance;\n400;0,512;\n401;0,513;\n402;0,514;\n";
        const s = sniffed(text);
        expect(s.reading.skipLines).toBe(3);
        const [one] = series(text, s.reading);
        expect(one.x).toEqual([400, 401, 402]);
        expect(one.y).toEqual([0.512, 0.513, 0.514]);
    });

    it("reads every point after a comment with an unbalanced quote", () => {
        const text = '#Sample,"blue\n#note\nx,y\n400,0.5\n401,0.6\n402,0.7\n';
        const s = sniffed(text);
        expect(series(text, s.reading)[0].x).toEqual([400, 401, 402]);
    });

    it("reads fully quoted numbers", () => {
        const text = '"1.5","2.5"\n"2.5","3.5"\n';
        const s = sniffed(text);
        expect(s.preview).toEqual([
            [1.5, 2.5],
            [2.5, 3.5],
        ]);
        expect(series(text, s.reading)[0].y).toEqual([2.5, 3.5]);
    });

    it("splits a quoted header on its quotes", () => {
        const s = sniffed('"Wavelength, nm","R"\n400,0.5\n401,0.6\n');
        expect(s.columns).toEqual(["Wavelength, nm", "R"]);
    });

    it("does not start the data at a lone numeric-looking line", () => {
        const text = "Spectrum\n2048 1\nx y\n400 0.5\n401 0.6\n402 0.7\n";
        const s = sniffed(text);
        const [one] = series(text, s.reading);
        expect(one.x).toEqual([400, 401, 402]);
    });

    it("takes a first data row with a placeholder as data", () => {
        const text = "x\ty\n400\tNaN\n401\t0.5\n402\t0.6\n";
        const s = sniffed(text);
        expect(s.headerLine).toBe(true);
        expect(s.columns).toEqual(["x", "y"]);
        expect(series(text, s.reading)[0].x).toEqual([401, 402]);
    });

    it("takes a metadata line before a comma file as a comment", () => {
        const text = "Laser 785 nm\n100.0,12.5\n101.0,13.5\n";
        const s = sniffed(text);
        expect(s.headerLine).toBe(false);
        expect(s.commentLines).toBe(1);
        expect(s.columns).toEqual(["Column 1", "Column 2"]);
    });

    it("offers the width of the first data row", () => {
        const text = "400,1\n401,2,9\n402,3,9\n";
        const s = sniffed(text);
        expect(s.columns).toHaveLength(2);
        expect(series(text, s.reading)[0].y).toEqual([1, 2, 3]);
    });

    it("finds a decimal comma that first appears after row 20", () => {
        const rows = Array.from({ length: 25 }, (_, i) => `${400 + i};0`);
        const late = Array.from({ length: 5 }, (_, i) => `${425 + i};0,75`);
        const text = ["x;y", ...rows, ...late].join("\n");
        const s = sniffed(text);
        expect(s.reading.decimalComma).toBe(true);
        const [one] = series(text, s.reading);
        expect(one.y[one.y.length - 1]).toBe(0.75);
    });

    it("reads decimal-comma scientific notation", () => {
        const text =
            "Wavelength;Absorbance\n401;2,1E-04\n402;1,5E-04\n403;3,0E-04\n404;1,0E-03\n";
        const s = sniffed(text);
        expect(s.columns).toEqual(["Wavelength", "Absorbance"]);
        const [one] = series(text, s.reading);
        expect(one.x).toHaveLength(4);
        expect(one.y[0]).toBe(2.1e-4);
    });

    it("generates names when the first row is scientific data", () => {
        const text = "401;2,1E-04\n402;1,5E-04\n403;3,0E-04\n";
        const s = sniffed(text);
        expect(s.headerLine).toBe(false);
        expect(s.columns).toEqual(["Column 1", "Column 2"]);
        expect(series(text, s.reading)[0].x).toHaveLength(3);
    });

    it("decodes a Windows-1252 file", () => {
        const bytes = new Uint8Array([
            0x52, 0xe9, 0x66, 0x6c, 0x65, 0x63, 0x74, 0x61, 0x6e, 0x63, 0x65,
        ]);
        expect(decodeFile(bytes.buffer)).toEqual({ text: "Réflectance" });
    });

    it("keeps a repeated Y column once", () => {
        const out = series("1,2\n3,4\n", reading({ yColumns: [1, 1] }));
        expect(out).toHaveLength(1);
    });

    it("reads a canonical 2-column file as the server reader does", () => {
        const text =
            "# instrument export\nwavelength,reflectance\n400,0.1\n# stray\n401,0.2\nbad,row\n402,0.3\n";
        const s = sniffed(text);
        const [one] = series(text, s.reading);
        expect(one.x).toEqual([400, 401, 402]);
        expect(one.y).toEqual([0.1, 0.2, 0.3]);
    });

    it("reads whitespace rows that hold decimal commas", () => {
        const text = "350,0   8,41\n351,0   8,44\n352,0   8,47\n";
        const s = sniffed(text);
        expect(s.reading.separator).toBe("whitespace");
        expect(s.reading.decimalComma).toBe(true);
        const [one] = series(text, s.reading);
        expect(one.x).toEqual([350, 351, 352]);
        expect(one.y).toEqual([8.41, 8.44, 8.47]);
    });

    it("reads whitespace decimal-comma rows under a header line", () => {
        const text =
            "Wavelength   Reflectance\n350,5 8,41\n351,5 8,44\n352,5 8,47\n";
        const s = sniffed(text);
        expect(s.reading.separator).toBe("whitespace");
        expect(s.columns).toEqual(["Wavelength", "Reflectance"]);
        const [one] = series(text, s.reading);
        expect(one.x).toEqual([350.5, 351.5, 352.5]);
        expect(one.y).toEqual([8.41, 8.44, 8.47]);
    });

    it("finds the separator after a long metadata block", () => {
        const meta = Array.from(
            { length: 25 },
            (_, i) => `Key${i}: value ${i}`,
        );
        const text = [...meta, "400\t0.5", "401\t0.6", "402\t0.7"].join("\n");
        const s = sniffed(text);
        expect(s.reading.separator).toBe("\t");
        expect(s.commentLines).toBe(25);
        expect(series(text, s.reading)[0].x).toEqual([400, 401, 402]);
    });

    it("reads a spectrometer export with a long header and a DATA marker", () => {
        const meta = Array.from(
            { length: 60 },
            (_, i) => `Parameter ${i}   some value ${i}`,
        );
        const text = [
            "PE Data Export",
            ...meta,
            "#DATA",
            "4000\t0.12",
            "3999\t0.13",
            "3998\t0.14",
        ].join("\r\n");
        const s = sniffed(text);
        expect(s.reading.separator).toBe("\t");
        expect(series(text, s.reading)[0].y).toEqual([0.12, 0.13, 0.14]);
    });

    it("names a series from the header rule sniff uses: a metadata line gives a generated name", () => {
        const text =
            "Raman spectrum\nLaser 785 nm\n  100.0   12.5\n  101.0   13.5\n";
        const s = sniffed(text);
        expect(series(text, s.reading)[0].name).toBe("Column 2");
    });

    it("names a series by generated name when the header is wider than the data", () => {
        const text = "Wavelength;Reflectance;Std\n400;0,5\n401;0,6\n402;0,7\n";
        const s = sniffed(text);
        expect(s.columns).toEqual(["Column 1", "Column 2"]);
        expect(series(text, s.reading)[0].name).toBe("Column 2");
    });

    it("reads a decimal comma only with digits after it, in the preview and the series", () => {
        const text = "x;y\n400;2,E-04\n401;0,5\n402;0,6\n";
        const s = sniffed(text);
        const [one] = series(text, s.reading);
        expect(s.preview.map((row) => row[0])).toEqual(one.x);
        expect(s.preview.map((row) => row[1])).toEqual(one.y);
    });
});

describe("columnNames", () => {
    const text = [
        "# note",
        "Wavelength (nm);R (%);Std",
        "350;8;1",
        "351;9;1",
    ].join("\n");

    it("follows the reading: header under the right separator and skip", () => {
        const found = sniffed(text);
        expect(columnNames(text, found.reading, label)).toEqual([
            "Wavelength (nm)",
            "R (%)",
            "Std",
        ]);
        expect(
            columnNames(text, { ...found.reading, skipLines: 3 }, label),
        ).toEqual(["Column 1", "Column 2", "Column 3"]);
        expect(
            columnNames(text, { ...found.reading, separator: "\t" }, label),
        ).toEqual([]);
    });
});
