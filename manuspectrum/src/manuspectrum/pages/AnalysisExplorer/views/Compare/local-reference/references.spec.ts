import { afterEach, describe, expect, it, vi } from "vitest";

import {
    MAX_REFERENCES,
    clearLocalReferences,
    mountedWindows,
    offeredFiles,
    referenceFiles,
    useLocalReferences,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/references.ts";
import type {
    Reading,
    ReadSeries,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/read.ts";

const reading = (over: Partial<Reading> = {}): Reading => ({
    separator: ",",
    decimalComma: false,
    skipLines: 0,
    xColumn: 0,
    yColumns: [1],
    percent: false,
    ...over,
});
const one = (name = "Y"): ReadSeries => ({
    name,
    column: 1,
    x: [1, 2],
    y: [0.1, 0.2],
});
const A = "auto:xy:a";
const B = "auto:xy:b";

afterEach(() => {
    clearLocalReferences();
    vi.restoreAllMocks();
});

describe("local references", () => {
    it("clears the file, mounted-window and offer registries with the references", () => {
        referenceFiles.set("id", new File(["x"], "a.csv"));
        mountedWindows.set(A, () => true);
        offeredFiles.set(A, [new File(["x"], "b.csv")]);
        clearLocalReferences();
        expect(referenceFiles.size).toBe(0);
        expect(mountedWindows.size).toBe(0);
        expect(offeredFiles.size).toBe(0);
    });

    it("numbers references R1 to R5 and reuses a freed number", () => {
        const refs = useLocalReferences(() => A);
        const { added } = refs.add([one(), one(), one()], "f.csv", reading());
        refs.remove(added[0].id);
        refs.add([one()], "g.csv", reading());
        expect(refs.references.value.map((r) => r.number)).toEqual([2, 3, 1]);
    });

    it("refuses beyond 5 references per window", () => {
        const refs = useLocalReferences(() => A);
        const result = refs.add(
            Array.from({ length: 7 }, () => one()),
            "f.csv",
            reading(),
        );
        expect(result.added).toHaveLength(MAX_REFERENCES);
        expect(result.refused).toBe(2);
        expect(refs.references.value).toHaveLength(5);
    });

    it("keeps references of a window that is gone", () => {
        useLocalReferences(() => A).add([one()], "f.csv", reading());
        useLocalReferences(() => B);
        expect(useLocalReferences(() => A).references.value).toHaveLength(1);
        expect(useLocalReferences(() => B).references.value).toHaveLength(0);
    });

    it("names a reference after its file, cleaned and bounded", () => {
        const refs = useLocalReferences(() => A);
        refs.add([one()], "cobalt\u0007 blue.csv", reading());
        refs.add([one()], `${"a".repeat(120)}.csv`, reading());
        refs.add([one("R"), one("G")], "multi.csv", reading());
        expect(refs.references.value.map((r) => r.name)).toEqual([
            "cobalt blue",
            "a".repeat(80),
            "multi · R",
            "multi · G",
        ]);
    });

    it("removes bidi controls from a name", () => {
        const refs = useLocalReferences(() => A);
        refs.add([one()], "ab\u202ecd\u2066ef\u200fgh.csv", reading());
        expect(refs.references.value[0].name).toBe("abcdefgh");
    });

    it("never splits a surrogate pair when bounding a name", () => {
        const refs = useLocalReferences(() => A);
        refs.add([one()], `${"a".repeat(79)}\u{1F600}b.csv`, reading());
        const name = refs.references.value[0].name;
        expect(Array.from(name)).toHaveLength(80);
        expect(name.endsWith("\u{1F600}")).toBe(true);
    });

    it("keeps the previous name when renamed to nothing", () => {
        const refs = useLocalReferences(() => A);
        const id = refs.add([one()], "blue.csv", reading()).added[0].id;
        refs.rename(id, "   ");
        refs.rename(id, "\u0001");
        expect(refs.references.value[0].name).toBe("blue");
    });

    it("remembers the last reading per window", () => {
        const refs = useLocalReferences(() => A);
        expect(refs.lastReading.value).toBeNull();
        const r = reading({ separator: ";", percent: true });
        refs.add([one()], "f.csv", r);
        expect(refs.lastReading.value).toEqual(r);
        expect(useLocalReferences(() => B).lastReading.value).toBeNull();
    });

    it("does not divide again and records percent", () => {
        const refs = useLocalReferences(() => A);
        refs.add([one()], "f.csv", reading({ percent: true }));
        expect(refs.references.value[0].y).toEqual([0.1, 0.2]);
        expect(refs.references.value[0].percent).toBe(true);
    });

    it("renames, toggles and replaces in place", () => {
        const refs = useLocalReferences(() => A);
        const id = refs.add([one()], "f.csv", reading()).added[0].id;
        refs.rename(id, "Blue\u0001 ref");
        refs.toggle(id);
        refs.replace(
            id,
            { name: "Y", column: 1, x: [5], y: [6] },
            reading({ skipLines: 2 }),
        );
        const r = refs.references.value[0];
        expect(r).toMatchObject({
            name: "Blue ref",
            hidden: true,
            x: [5],
            number: 1,
        });
        expect(r.reading.skipLines).toBe(2);
    });

    it("writes nothing to storage and sends nothing", () => {
        if (!("sendBeacon" in navigator)) {
            Object.defineProperty(navigator, "sendBeacon", {
                value: () => true,
                configurable: true,
            });
        }
        const spies = [
            vi.spyOn(Object.getPrototypeOf(window.localStorage), "setItem"),
            vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response()),
            vi.spyOn(XMLHttpRequest.prototype, "open"),
            vi.spyOn(navigator, "sendBeacon"),
        ];
        const refs = useLocalReferences(() => A);
        const id = refs.add([one()], "f.csv", reading()).added[0].id;
        refs.rename(id, "x");
        refs.toggle(id);
        refs.replace(id, one(), reading());
        refs.remove(id);
        for (const spy of spies) expect(spy).not.toHaveBeenCalled();
    });
});
