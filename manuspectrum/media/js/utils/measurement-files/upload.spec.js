import { describe, expect, it, vi } from "vitest";

import { ApiError } from "./api";
import {
    entriesFromDrop,
    entriesFromInput,
    planChunks,
    sendChunks,
} from "./upload";

const TOO_LARGE = "The file is too large.";

const LIMITS = {
    request_files: 50,
    request_bytes: 26214400,
    zip_bytes: 104857600,
    file_bytes: 10485760,
};

const entry = (name, size = 10, relativeDir = "") => ({
    file: { name, size },
    relativeDir,
});
const many = (count, size, prefix = "f") =>
    Array.from({ length: count }, (_, i) => entry(`${prefix}${i}.0`, size));

describe("entriesFromInput", () => {
    it("drops the file name from webkitRelativePath", () => {
        const file = { name: "a.asd", webkitRelativePath: "MS/f2/a.asd" };
        expect(entriesFromInput([file])).toEqual([
            { file, relativeDir: "MS/f2" },
        ]);
    });

    it("gives an empty folder without a relative path", () => {
        const file = { name: "a.asd", webkitRelativePath: "" };
        expect(entriesFromInput([file])[0].relativeDir).toBe("");
    });
});

const fileEntry = (name) => ({
    isFile: true,
    isDirectory: false,
    name,
    file: (ok) => ok({ name, size: 1 }),
});
const dirEntry = (name, batches) => ({
    isFile: false,
    isDirectory: true,
    name,
    createReader: () => {
        const queue = [...batches];
        return { readEntries: (ok) => ok(queue.shift() || []) };
    },
});
const item = (value) => ({ webkitGetAsEntry: () => value });

describe("entriesFromDrop", () => {
    it("takes every entry before the first await", async () => {
        const list = [
            item(fileEntry("a.csv")),
            item(fileEntry("b.csv")),
            item(fileEntry("c.csv")),
        ];
        const promise = entriesFromDrop(list);
        list.length = 0;
        const out = await promise;
        expect(out.map((e) => e.file.name)).toEqual([
            "a.csv",
            "b.csv",
            "c.csv",
        ]);
    });

    it("reads a directory until readEntries returns []", async () => {
        const batch = (n, from) =>
            Array.from({ length: n }, (_, i) => fileEntry(`x${from + i}.0`));
        const out = await entriesFromDrop([
            item(
                dirEntry("campagne", [
                    batch(100, 0),
                    batch(100, 100),
                    batch(37, 200),
                ]),
            ),
        ]);
        expect(out).toHaveLength(237);
        expect(out.every((e) => e.relativeDir === "campagne")).toBe(true);
    });

    it("joins nested paths with a slash", async () => {
        const out = await entriesFromDrop([
            item(
                dirEntry("campagne", [[dirEntry("f1", [[fileEntry("x.0")]])]]),
            ),
        ]);
        expect(out[0].relativeDir).toBe("campagne/f1");
    });

    it("leaves a root file with an empty directory", async () => {
        const out = await entriesFromDrop([item(fileEntry("r.csv"))]);
        expect(out[0].relativeDir).toBe("");
    });
});

describe("planChunks", () => {
    const sizes = (plan) => plan.chunks.map((c) => c.length);

    it("cuts at request_files", () => {
        expect(sizes(planChunks(many(120, 100000), LIMITS))).toEqual([
            50, 50, 20,
        ]);
    });

    it("keeps the multipart margin under request_bytes", () => {
        const plan = planChunks(many(30, 1000000), LIMITS);
        expect(sizes(plan)).toEqual([26, 4]);
    });

    it("does not fill a chunk to request_bytes with the margin spent", () => {
        const plan = planChunks(many(11, 1000000), {
            ...LIMITS,
            request_bytes: 10000000,
        });
        expect(sizes(plan)).toEqual([9, 2]);
    });

    it("never fills a chunk to the limit once framing is added", () => {
        const plan = planChunks(many(100, 262144), LIMITS);
        for (const chunk of plan.chunks) {
            const raw = chunk.reduce((n, e) => n + e.file.size, 0);
            expect(raw + chunk.length * 1024 + 65536).toBeLessThanOrEqual(
                LIMITS.request_bytes,
            );
        }
    });

    it("puts a ZIP, whatever its case, in a chunk of its own", () => {
        const plan = planChunks(
            [entry("a.csv"), entry("x.ZIP", 60000000), entry("b.csv")],
            LIMITS,
        );
        expect(plan.chunks.map((c) => c.map((e) => e.file.name))).toEqual([
            ["a.csv"],
            ["x.ZIP"],
            ["b.csv"],
        ]);
    });

    it("refuses a ZIP over zip_bytes, and one of exactly zip_bytes", () => {
        const plan = planChunks(
            [entry("y.zip", 120000000), entry("z.zip", LIMITS.zip_bytes)],
            LIMITS,
        );
        expect(plan.chunks).toEqual([]);
        expect(plan.refused).toEqual([
            { name: "y.zip", reason: "too_large", label: TOO_LARGE },
            { name: "z.zip", reason: "too_large", label: TOO_LARGE },
        ]);
    });

    it("refuses a file over file_bytes", () => {
        const plan = planChunks([entry("big.0", 11000000)], LIMITS);
        expect(plan.refused).toEqual([
            { name: "big.0", reason: "too_large", label: TOO_LARGE },
        ]);
    });

    it("refuses a non-ZIP over request_bytes even under file_bytes", () => {
        const plan = planChunks([entry("big.0", 30000000)], {
            ...LIMITS,
            file_bytes: 52428800,
        });
        expect(plan.chunks).toEqual([]);
        expect(plan.refused).toHaveLength(1);
    });
});

const answer = (names) => ({
    accepted: names.map((name) => ({ name })),
    rejected: [],
});
const chunksOf = (...counts) =>
    counts.map((n, c) =>
        Array.from({ length: n }, (_, i) => entry(`c${c}f${i}.0`)),
    );

describe("sendChunks", () => {
    it("rejects the chunk of a 413 and sends the next", async () => {
        const api = {
            uploadFiles: vi
                .fn()
                .mockResolvedValueOnce(answer(["a"]))
                .mockRejectedValueOnce(
                    new ApiError(413, "request_too_large", "Too big."),
                )
                .mockResolvedValueOnce(answer(["c"])),
        };
        const out = await sendChunks(api, "r", chunksOf(2, 2, 2));
        expect(api.uploadFiles).toHaveBeenCalledTimes(3);
        expect(out.rejected).toEqual([
            { name: "c1f0.0", reason: "request_too_large", label: "Too big." },
            { name: "c1f1.0", reason: "request_too_large", label: "Too big." },
        ]);
        expect(out.stopped).toBeNull();
        expect(out.unsent).toEqual([]);
    });

    it("stops before the next chunk once the step that sends was left", async () => {
        let left = false;
        const api = {
            uploadFiles: vi.fn(async () => {
                left = true;
                return answer(["a"]);
            }),
        };
        const out = await sendChunks(api, "r", chunksOf(1, 1, 1), {
            shouldStop: () => left,
        });
        expect(api.uploadFiles).toHaveBeenCalledTimes(1);
        expect(out.stopped).toBe("step_left");
        expect(out.stoppedError).toBeNull();
        expect(out.unsent).toEqual(["c1f0.0", "c2f0.0"]);
    });

    it("rejects a bad ZIP with its code and goes on", async () => {
        const api = {
            uploadFiles: vi
                .fn()
                .mockRejectedValueOnce(
                    new ApiError(400, "zip_corrupt", "Bad ZIP."),
                )
                .mockResolvedValueOnce(answer(["b"])),
        };
        const out = await sendChunks(api, "r", [
            [entry("a.zip")],
            [entry("b.csv")],
        ]);
        expect(out.rejected).toEqual([
            { name: "a.zip", reason: "zip_corrupt", label: "Bad ZIP." },
        ]);
        expect(out.accepted).toHaveLength(1);
        expect(out.stopped).toBeNull();
    });

    it("stops on paths_mismatch and lists chunks 2 and 3 as unsent", async () => {
        const api = {
            uploadFiles: vi
                .fn()
                .mockResolvedValueOnce(answer(["a"]))
                .mockRejectedValueOnce(
                    new ApiError(400, "paths_mismatch", "Paths differ."),
                ),
        };
        const out = await sendChunks(api, "r", chunksOf(1, 1, 1));
        expect(out.stopped).toBe("paths_mismatch");
        expect(out.stoppedError).toMatchObject({ message: "Paths differ." });
        expect(out.unsent).toEqual(["c1f0.0", "c2f0.0"]);
        expect(api.uploadFiles).toHaveBeenCalledTimes(2);
    });

    it("sends a ZIP chunk with zip: true", async () => {
        const api = { uploadFiles: vi.fn().mockResolvedValue(answer([])) };
        await sendChunks(api, "r", [[entry("a.zip")], [entry("b.csv")]]);
        expect(api.uploadFiles.mock.calls[0][2]).toEqual({ zip: true });
        expect(api.uploadFiles.mock.calls[1][2]).toEqual({ zip: false });
    });

    it("passes each file with its relative directory as its path", async () => {
        const api = { uploadFiles: vi.fn().mockResolvedValue(answer([])) };
        await sendChunks(api, "r", [[entry("a.0", 1, "m/f1")]]);
        expect(api.uploadFiles.mock.calls[0][1]).toEqual([
            { file: { name: "a.0", size: 1 }, path: "m/f1" },
        ]);
    });

    it("stops on a network failure", async () => {
        const api = {
            uploadFiles: vi
                .fn()
                .mockResolvedValueOnce(answer(["a"]))
                .mockRejectedValueOnce(new ApiError(0, "network")),
        };
        const out = await sendChunks(api, "r", chunksOf(1, 1, 1));
        expect(out.stopped).toBe("network");
        expect(out.unsent).toEqual(["c1f0.0", "c2f0.0"]);
    });

    it("stops at once when the run is no longer collecting", async () => {
        const api = {
            uploadFiles: vi
                .fn()
                .mockRejectedValueOnce(new ApiError(409, "run_not_collecting")),
        };
        const out = await sendChunks(api, "r", chunksOf(1, 1));
        expect(out.accepted).toEqual([]);
        expect(out.stopped).toBe("run_not_collecting");
        expect(out.unsent).toHaveLength(2);
    });

    it("reports progress after each chunk", async () => {
        const api = { uploadFiles: vi.fn().mockResolvedValue(answer([])) };
        const onProgress = vi.fn();
        await sendChunks(api, "r", chunksOf(50, 50, 20), { onProgress });
        expect(onProgress.mock.calls[0][0]).toEqual({
            sentFiles: 50,
            totalFiles: 120,
            chunksDone: 1,
            chunks: 3,
        });
        expect(onProgress).toHaveBeenCalledTimes(3);
    });
});

describe("planChunks alone and per-entry limits", () => {
    const MB = 1048576;
    const image = (name, mb) => entry(name, mb * MB);
    const limits = (extra = {}) => ({ ...LIMITS, ...extra });

    it("refuses a file over request_bytes without alone_bytes, as today", () => {
        const { chunks, refused } = planChunks(
            [image("big.tif", 30)],
            limits({ file_bytes: 50 * MB }),
        );
        expect(chunks).toEqual([]);
        expect(refused.map((r) => r.name)).toEqual(["big.tif"]);
    });

    it("sends it alone, flagged, when alone_bytes admits it", () => {
        const { chunks, refused } = planChunks(
            [entry("a.csv"), image("big.tif", 30), entry("b.csv")],
            limits({ file_bytes: 50 * MB, alone_bytes: () => 40 * MB }),
        );
        expect(refused).toEqual([]);
        expect(chunks.map((c) => c.map((e) => e.file.name))).toEqual([
            ["a.csv"],
            ["big.tif"],
            ["b.csv"],
        ]);
        expect(chunks.map((c) => c.alone === true)).toEqual([
            false,
            true,
            false,
        ]);
    });

    it("refuses an entry over its alone_bytes, or one that may not travel alone (0)", () => {
        const none = planChunks(
            [image("big.tif", 30)],
            limits({ file_bytes: 50 * MB, alone_bytes: () => 0 }),
        );
        expect(none.refused).toHaveLength(1);
        const over = planChunks(
            [image("huge.tif", 45)],
            limits({ file_bytes: 50 * MB, alone_bytes: () => 40 * MB }),
        );
        expect(over.refused).toHaveLength(1);
    });

    it("keeps refusing an entry over its own file_bytes even when alone_bytes is larger", () => {
        const out = planChunks(
            [image("big.tif", 30)],
            limits({ file_bytes: 20 * MB, alone_bytes: () => 40 * MB }),
        );
        expect(out.chunks).toEqual([]);
        expect(out.refused).toHaveLength(1);
    });

    it("reads file_bytes as a function of the entry", () => {
        const out = planChunks(
            [entry("a.png", 5 * MB), entry("b.csv", 5 * MB)],
            limits({
                file_bytes: (e) => (e.file.name.endsWith(".png") ? 8 * MB : MB),
            }),
        );
        expect(out.refused.map((r) => r.name)).toEqual(["b.csv"]);
        expect(out.chunks[0].map((e) => e.file.name)).toEqual(["a.png"]);
    });

    it("sendChunks posts an alone chunk with {alone: true} and the others as before", async () => {
        const lone = [entry("big.tif", 30 * MB)];
        lone.alone = true;
        const api = { uploadFiles: vi.fn(async () => answer(["x"])) };
        await sendChunks(api, "r", [[entry("a.csv")], lone]);
        expect(api.uploadFiles.mock.calls.map((c) => c[2])).toEqual([
            { zip: false },
            { zip: false, alone: true },
        ]);
    });
});
