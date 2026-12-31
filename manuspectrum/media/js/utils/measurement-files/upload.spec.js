import { describe, expect, it, vi } from "vitest";

import { ApiError } from "./api";
import {
    entriesFromInput,
    entryOfDropped,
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

    it("skips a hidden file of a folder, as a drop does", () => {
        const files = [
            { name: ".DS_Store", webkitRelativePath: "MS/.DS_Store" },
            { name: "a.asd", webkitRelativePath: "MS/a.asd" },
        ];
        expect(entriesFromInput(files).map((e) => e.file.name)).toEqual([
            "a.asd",
        ]);
    });

    it("keeps a hidden file that has no relative path", () => {
        const file = { name: ".hidden.asd", webkitRelativePath: "" };
        expect(entriesFromInput([file])).toHaveLength(1);
    });
});

describe("entryOfDropped", () => {
    it("takes the folder part of the path Dropzone gives a file read in a folder", () => {
        const file = { name: "x.0", fullPath: "campagne/f1/x.0" };
        expect(entryOfDropped(file)).toEqual({
            file,
            relativeDir: "campagne/f1",
        });
    });

    it("leaves a file dropped at the root with an empty folder", () => {
        const file = { name: "r.csv" };
        expect(entryOfDropped(file).relativeDir).toBe("");
        expect(entryOfDropped({ name: "r.csv", fullPath: "r.csv" })).toEqual({
            file: { name: "r.csv", fullPath: "r.csv" },
            relativeDir: "",
        });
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

    describe("a network failure caused by a file the browser cannot read", () => {
        const readable = (name) => ({
            name,
            size: 1,
            slice: () => ({ arrayBuffer: async () => new ArrayBuffer(1) }),
        });
        const refused = (name) => ({
            name,
            size: 1,
            slice: () => ({
                arrayBuffer: async () => {
                    throw new DOMException("denied", "NotReadableError");
                },
            }),
        });
        const net = () => new ApiError(0, "network");
        const row = (file) => ({ file, relativeDir: "" });

        it("sets the unreadable file apart and sends the rest of the packet once more", async () => {
            const api = {
                uploadFiles: vi
                    .fn()
                    .mockRejectedValueOnce(net())
                    .mockResolvedValueOnce(answer(["good"])),
            };
            const out = await sendChunks(api, "r", [
                [row(readable("good.mca")), row(refused("bad.mca"))],
            ]);
            expect(api.uploadFiles).toHaveBeenCalledTimes(2);
            expect(
                api.uploadFiles.mock.calls[1][1].map((f) => f.file.name),
            ).toEqual(["good.mca"]);
            expect(out.unreadable).toEqual(["bad.mca"]);
            expect(out.accepted).toHaveLength(1);
            expect(out.stopped).toBeNull();
        });

        it("goes on with the next packet when every file of one is unreadable", async () => {
            const api = {
                uploadFiles: vi
                    .fn()
                    .mockRejectedValueOnce(net())
                    .mockResolvedValueOnce(answer(["b"])),
            };
            const out = await sendChunks(api, "r", [
                [row(refused("x.mca"))],
                [row(readable("b.mca"))],
            ]);
            expect(api.uploadFiles).toHaveBeenCalledTimes(2);
            expect(out.unreadable).toEqual(["x.mca"]);
            expect(out.stopped).toBeNull();
        });

        it("keeps a second network failure as a stop and does not list the unreadable file twice", async () => {
            const api = {
                uploadFiles: vi.fn().mockRejectedValue(net()),
            };
            const out = await sendChunks(api, "r", [
                [row(readable("good.mca")), row(refused("bad.mca"))],
                [row(readable("next.mca"))],
            ]);
            expect(api.uploadFiles).toHaveBeenCalledTimes(2);
            expect(out.stopped).toBe("network");
            expect(out.unreadable).toEqual(["bad.mca"]);
            expect(out.unsent).toEqual(["good.mca", "next.mca"]);
        });

        it("changes nothing when every file can be read", async () => {
            const api = { uploadFiles: vi.fn().mockRejectedValue(net()) };
            const out = await sendChunks(api, "r", [[row(readable("a.mca"))]]);
            expect(api.uploadFiles).toHaveBeenCalledTimes(1);
            expect(out.stopped).toBe("network");
            expect(out.unreadable).toEqual([]);
            expect(out.unsent).toEqual(["a.mca"]);
        });

        it("takes a file that cannot be sliced as readable", async () => {
            const api = { uploadFiles: vi.fn().mockRejectedValue(net()) };
            const out = await sendChunks(api, "r", [[entry("a.0")]]);
            expect(api.uploadFiles).toHaveBeenCalledTimes(1);
            expect(out.unreadable).toEqual([]);
        });

        it("does not probe after any other failure", async () => {
            const slice = vi.fn();
            const api = {
                uploadFiles: vi
                    .fn()
                    .mockRejectedValue(
                        new ApiError(400, "paths_mismatch", "x"),
                    ),
            };
            await sendChunks(api, "r", [
                [{ file: { name: "a", size: 1, slice }, relativeDir: "" }],
            ]);
            expect(slice).not.toHaveBeenCalled();
        });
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

describe("sendChunks byte progress", () => {
    it("asks the client for packet progress only when bytes are followed", async () => {
        const api = { uploadFiles: vi.fn().mockResolvedValue(answer([])) };
        await sendChunks(api, "r", chunksOf(1));
        expect(api.uploadFiles.mock.calls[0][2].onProgress).toBeUndefined();
        await sendChunks(api, "r", chunksOf(1), { onBytes: vi.fn() });
        expect(api.uploadFiles.mock.calls[1][2].onProgress).toBeTypeOf(
            "function",
        );
    });

    it("reports the bytes of the packets done and of the packet in flight", async () => {
        const api = {
            uploadFiles: vi.fn(async (runId, entries, options) => {
                options.onProgress({ loaded: 50, total: 100 });
                return answer([]);
            }),
        };
        const seen = [];
        const chunks = [[entry("a.0", 100)], [entry("b.0", 300)]];
        await sendChunks(api, "r", chunks, {
            onBytes: (b) => seen.push([b.sentBytes, b.totalBytes]),
        });
        expect(seen).toEqual([
            [0, 400],
            [50, 400],
            [100, 400],
            [250, 400],
            [400, 400],
        ]);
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
