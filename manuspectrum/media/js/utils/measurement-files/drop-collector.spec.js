import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Dropzone from "dropzone";

import { SILENCE_MS, createDropCollector } from "./drop-collector";

const fileEntry = (name, { fail = false } = {}) => ({
    isFile: true,
    isDirectory: false,
    name,
    file: (ok, error) =>
        setTimeout(
            () => (fail ? error(new Error("gone")) : ok(new File(["x"], name))),
            0,
        ),
});
// A batch is a list of entries, `{ after, list }` for one the browser is slow
// to give, `{ never: true }` for one it never gives, `{ error: true }` for a
// refused read.
const dirEntry = (name, batches) => ({
    isFile: false,
    isDirectory: true,
    name,
    createReader: () => {
        const queue = [...batches];
        return {
            readEntries: (ok, error) => {
                const next = queue.shift() || [];
                if (next.never) return;
                const list = Array.isArray(next) ? next : next.list;
                setTimeout(
                    () => (next.error ? error(new Error("denied")) : ok(list)),
                    next.after || 0,
                );
            },
        };
    },
});

const dropOn = (element, roots, { withItems = true } = {}) => {
    const event = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(event, "dataTransfer", {
        value: {
            types: ["Files"],
            files: roots.map((r) => new File([], r.name)),
            items: withItems
                ? roots.map((r) => ({
                      kind: "file",
                      webkitGetAsEntry: () => r,
                      getAsFile: () => new File(["xxx"], r.name),
                  }))
                : [],
        },
    });
    element.dispatchEvent(event);
};

let element;
let zone;
let log;

const make = (extra = {}) => {
    log = { batches: [], unreadable: [], reading: [], starts: 0, dragging: [] };
    const collector = createDropCollector({
        onReading: (on) => log.reading.push(on),
        onStart: () => (log.starts += 1),
        onBatch: (entries) => log.batches.push(entries),
        onUnreadable: (names) => log.unreadable.push(names),
        onDragging: (on) => log.dragging.push(on),
        ...extra,
    });
    element = document.createElement("div");
    document.body.appendChild(element);
    zone = new Dropzone(element, {
        url: "/not-used",
        autoProcessQueue: false,
        autoQueue: false,
        clickable: false,
        previewsContainer: false,
        createImageThumbnails: false,
        init() {
            collector.attach(this);
        },
    });
    return collector;
};
const names = (batch) =>
    batch.map((e) => `${e.relativeDir}|${e.file.name}`).sort();

describe("drop collector", () => {
    beforeEach(() => {
        vi.useFakeTimers();
    });
    afterEach(() => {
        zone?.destroy();
        zone = null;
        document.body.innerHTML = "";
        vi.useRealTimers();
    });

    it("delivers a drop of root files as soon as the drop is over", () => {
        make();
        dropOn(element, [fileEntry("a.asd"), fileEntry("b.asd")]);
        expect(log.batches).toHaveLength(1);
        expect(names(log.batches[0])).toEqual(["|a.asd", "|b.asd"]);
        expect(log.reading).toEqual([true, false]);
    });

    it("delivers files without entries (a browser with no directory support)", () => {
        make();
        dropOn(element, [fileEntry("a.asd")], { withItems: false });
        expect(names(log.batches[0])).toEqual(["|a.asd"]);
    });

    it("waits for every batch, sub-folder and file of a folder, then delivers once with no further delay", async () => {
        make();
        const tree = dirEntry("lot", [
            [fileEntry("a.asd"), dirEntry("sub", [[fileEntry("b.asd")]])],
            { after: 4000, list: [fileEntry("late.asd")] },
        ]);
        dropOn(element, [tree]);
        await vi.advanceTimersByTimeAsync(3999);
        expect(log.batches).toEqual([]);
        expect(log.reading).toEqual([true]);
        await vi.advanceTimersByTimeAsync(2);
        expect(names(log.batches[0])).toEqual([
            "lot/sub|b.asd",
            "lot|a.asd",
            "lot|late.asd",
        ]);
        expect(log.reading).toEqual([true, false]);
        expect(log.unreadable).toEqual([]);
    });

    it("tells the first file of a drop apart and starts only once", async () => {
        make();
        dropOn(element, [dirEntry("lot", [[fileEntry("a"), fileEntry("b")]])]);
        await vi.advanceTimersByTimeAsync(10);
        expect(log.starts).toBe(1);
    });

    it("does not start for a drop that holds no file", async () => {
        make();
        dropOn(element, [dirEntry("empty", [])]);
        await vi.advanceTimersByTimeAsync(10);
        expect(log.starts).toBe(0);
        expect(log.batches).toEqual([]);
        expect(log.reading).toEqual([true, false]);
    });

    it("ignores a hidden file of a folder", async () => {
        make();
        dropOn(element, [
            dirEntry("lot", [[fileEntry(".DS_Store"), fileEntry("a.asd")]]),
        ]);
        await vi.advanceTimersByTimeAsync(10);
        expect(names(log.batches[0])).toEqual(["lot|a.asd"]);
    });

    it("reports a file that cannot be read and delivers the others", async () => {
        make();
        dropOn(element, [
            dirEntry("lot", [
                [fileEntry("bad.asd", { fail: true }), fileEntry("a.asd")],
            ]),
        ]);
        await vi.advanceTimersByTimeAsync(10);
        expect(log.unreadable).toEqual([["bad.asd"]]);
        expect(names(log.batches[0])).toEqual(["lot|a.asd"]);
        expect(log.reading).toEqual([true, false]);
    });

    it("starts before it reports what it could not read when no file was read", async () => {
        const order = [];
        make({
            onStart: () => order.push("start"),
            onUnreadable: () => order.push("unreadable"),
        });
        dropOn(element, [
            dirEntry("lot", [[fileEntry("bad.asd", { fail: true })]]),
        ]);
        await vi.advanceTimersByTimeAsync(10);
        expect(order).toEqual(["start", "unreadable"]);
    });

    it("starts once when files were read and some were not", async () => {
        const order = [];
        make({
            onStart: () => order.push("start"),
            onUnreadable: () => order.push("unreadable"),
        });
        dropOn(element, [
            dirEntry("lot", [
                [fileEntry("bad.asd", { fail: true }), fileEntry("a.asd")],
            ]),
        ]);
        await vi.advanceTimersByTimeAsync(10);
        expect(order).toEqual(["start", "unreadable"]);
    });

    it("reports a folder that cannot be read and delivers the rest", async () => {
        make();
        dropOn(element, [
            dirEntry("lot", [
                [dirEntry("locked", [{ error: true }]), fileEntry("a.asd")],
            ]),
        ]);
        await vi.advanceTimersByTimeAsync(10);
        expect(log.unreadable).toEqual([["locked"]]);
        expect(names(log.batches[0])).toEqual(["lot|a.asd"]);
    });

    it("gives up on a read that never answers and reports what was pending", async () => {
        make();
        dropOn(element, [
            dirEntry("lot", [
                [fileEntry("a.asd"), dirEntry("stuck", [{ never: true }])],
            ]),
        ]);
        await vi.advanceTimersByTimeAsync(SILENCE_MS - 1000);
        expect(log.batches).toEqual([]);
        await vi.advanceTimersByTimeAsync(2000);
        expect(log.unreadable).toEqual([["stuck"]]);
        expect(names(log.batches[0])).toEqual(["lot|a.asd"]);
        expect(log.reading).toEqual([true, false]);
    });

    it("counts the silence from the last answer, not from the drop", async () => {
        make();
        dropOn(element, [
            dirEntry("lot", [
                [fileEntry("a.asd")],
                { after: SILENCE_MS - 1000, list: [fileEntry("b.asd")] },
                { after: SILENCE_MS - 1000, list: [fileEntry("c.asd")] },
            ]),
        ]);
        await vi.advanceTimersByTimeAsync(3 * SILENCE_MS);
        expect(log.unreadable).toEqual([]);
        expect(names(log.batches[0])).toHaveLength(3);
    });

    it("ignores what a read answers after it was given up", async () => {
        make();
        const slow = dirEntry("slow", [
            { after: SILENCE_MS + 5000, list: [fileEntry("x.asd")] },
        ]);
        dropOn(element, [slow]);
        await vi.advanceTimersByTimeAsync(SILENCE_MS + 10000);
        expect(log.unreadable).toEqual([["slow"]]);
        expect(log.batches).toEqual([]);
        expect(log.starts).toBe(1);
    });

    it("joins a second drop made while the first is still read", async () => {
        make();
        dropOn(element, [
            dirEntry("one", [{ after: 500, list: [fileEntry("a.asd")] }]),
        ]);
        await vi.advanceTimersByTimeAsync(100);
        dropOn(element, [fileEntry("b.asd")]);
        await vi.advanceTimersByTimeAsync(1000);
        expect(log.batches).toHaveLength(1);
        expect(names(log.batches[0])).toEqual(["one|a.asd", "|b.asd"]);
    });

    it("empties Dropzone's own list once a drop is delivered", async () => {
        make();
        dropOn(element, [fileEntry("a.asd")]);
        expect(zone.files).toEqual([]);
    });

    it("refuses drops while refusing and takes them again after", () => {
        const collector = make();
        collector.setRefusing(true);
        dropOn(element, [fileEntry("a.asd")]);
        expect(log.batches).toEqual([]);
        collector.setRefusing(false);
        dropOn(element, [fileEntry("a.asd")]);
        expect(log.batches).toHaveLength(1);
    });

    it("applies a refusal asked before Dropzone was there", () => {
        const collector = createDropCollector({
            onReading() {},
            onStart() {},
            onBatch: (e) => log.batches.push(e),
            onUnreadable() {},
            onDragging() {},
        });
        log = { batches: [] };
        collector.setRefusing(true);
        element = document.createElement("div");
        zone = new Dropzone(element, {
            url: "/not-used",
            autoProcessQueue: false,
            clickable: false,
            previewsContainer: false,
            init() {
                collector.attach(this);
            },
        });
        dropOn(element, [fileEntry("a.asd")]);
        expect(log.batches).toEqual([]);
    });

    it("follows the drag over the zone", () => {
        make();
        for (const type of ["dragenter", "dragover", "dragleave"]) {
            const event = new Event(type, { bubbles: true, cancelable: true });
            Object.defineProperty(event, "dataTransfer", {
                value: { types: ["Files"] },
            });
            element.dispatchEvent(event);
        }
        expect(log.dragging).toEqual([true, true, false]);
    });

    it("refuses to attach to a Dropzone that no longer reads folders the way it relies on", () => {
        const collector = createDropCollector({});
        const fake = { on() {}, _addFilesFromDirectory: undefined };
        expect(() => collector.attach(fake)).toThrow(/_addFilesFromDirectory/);
    });
});

describe("Dropzone 5.7.0 folder reading (pins what the collector relies on)", () => {
    beforeEach(() => {
        vi.useFakeTimers();
    });
    afterEach(() => {
        vi.restoreAllMocks();
        zone?.destroy();
        zone = null;
        document.body.innerHTML = "";
        vi.useRealTimers();
    });

    it("reads the dropped folder and each sub-folder through the instance's _addFilesFromDirectory", async () => {
        expect(typeof Dropzone.prototype._addFilesFromDirectory).toBe(
            "function",
        );
        const seen = vi.spyOn(Dropzone.prototype, "_addFilesFromDirectory");
        make();
        const tree = dirEntry("lot", [
            [fileEntry("a.asd"), dirEntry("sub", [[fileEntry("b.asd")]])],
        ]);
        dropOn(element, [tree]);
        await vi.advanceTimersByTimeAsync(10);
        expect(seen.mock.calls.map(([dir, path]) => [dir.name, path])).toEqual([
            ["lot", "lot"],
            ["sub", "lot/sub"],
        ]);
        expect(names(log.batches[0])).toEqual(["lot/sub|b.asd", "lot|a.asd"]);
    });

    it("emits addedfiles after the synchronous part of a drop, files still unread", () => {
        make();
        const order = [];
        zone.on("addedfiles", () => order.push("addedfiles"));
        zone.on("addedfile", (f) => order.push(f.name));
        dropOn(element, [
            fileEntry("a.asd"),
            dirEntry("lot", [[fileEntry("b")]]),
        ]);
        expect(order).toEqual(["a.asd", "addedfiles"]);
    });

    it("sets fullPath on a file read in a folder and not on a root file", async () => {
        make();
        const added = [];
        zone.on("addedfile", (f) => added.push([f.name, f.fullPath]));
        dropOn(element, [
            fileEntry("r.asd"),
            dirEntry("lot", [[fileEntry("a")]]),
        ]);
        await vi.advanceTimersByTimeAsync(10);
        expect(added).toEqual([
            ["r.asd", undefined],
            ["a", "lot/a"],
        ]);
    });
});
