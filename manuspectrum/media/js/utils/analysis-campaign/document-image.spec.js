import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {}, urls: {} },
}));
vi.mock("js-cookie", () => ({ default: { get: vi.fn() } }));

import { ApiError } from "../measurement-files/api";
import { resetReference, setFields } from "../measurement-files/reference";
import {
    PACKET_BYTES,
    addForm,
    addItems,
    checkSignatures,
    hasImageSignature,
    attachedLine,
    attributionForm,
    cleanName,
    createForm,
    creditProblem,
    moveItem,
    namesProblem,
    packetsOf,
    photoFileOf,
    packetBytes,
    photoReadiness,
    requestBytes,
    sendErrorText,
    sendPhotos,
    startedLine,
    stoppedLine,
} from "./document-image";

const MIB = 1024 * 1024;
beforeEach(() => resetReference());
const file = (name, size = 10) => ({ name, size, type: "image/jpeg" });
const itemsOf = (...names) =>
    addItems(
        [],
        names.map((n) => file(n)),
    ).items;

describe("addItems", () => {
    it("keeps the accepted extensions in the order given, named after the file without its extension", () => {
        const { items, refused } = addItems(
            [],
            [file("b.JPG"), file("a.tif"), file("c.png"), file("d.jpeg")],
        );
        expect(items.map((i) => i.name)).toEqual(["b", "a", "c", "d"]);
        expect(refused).toEqual([]);
    });

    it("refuses what the route would ignore in silence, with a reason each", () => {
        const { items, refused } = addItems(
            [],
            [file("a.jpg"), file("b.jp2"), file("c.bmp"), file("noext")],
        );
        expect(items.map((i) => i.file.name)).toEqual(["a.jpg"]);
        expect(refused.map((r) => r.name)).toEqual(["b.jp2", "c.bmp", "noext"]);
        expect(refused.every((r) => r.label)).toBe(true);
    });

    it("refuses an image too large for one request and a file already listed", () => {
        const first = addItems([], [file("a.jpg", 5)]).items;
        const { items, refused } = addItems(first, [
            file("a.jpg", 5),
            file("big.jpg", requestBytes() + 1),
            file("b.jpg", 6),
        ]);
        expect(items.map((i) => i.file.name)).toEqual(["a.jpg", "b.jpg"]);
        expect(refused.map((r) => r.name)).toEqual(["a.jpg", "big.jpg"]);
    });
});

describe("moveItem", () => {
    it("moves one item to a position without touching the others", () => {
        const items = itemsOf("a.jpg", "b.jpg", "c.jpg");
        expect(moveItem(items, 0, 2).map((i) => i.name)).toEqual([
            "b",
            "c",
            "a",
        ]);
        expect(moveItem(items, 2, 1).map((i) => i.name)).toEqual([
            "a",
            "c",
            "b",
        ]);
        expect(moveItem(items, 1, 5)).toBe(items);
        expect(moveItem(items, 1, 1)).toBe(items);
    });
});

describe("names", () => {
    it("cleans a name: no path, no control character, trimmed, bounded, else the file's own", () => {
        expect(cleanName("  f. 1r / a\\b\u0007 ", "x")).toBe("f. 1r - a-b");
        expect(cleanName("   ", "x")).toBe("x");
        expect(cleanName("a".repeat(300), "x")).toHaveLength(120);
    });

    it("names the file sent after the chosen name and the extension in lower case", () => {
        const [item] = itemsOf("IMG_1.JPG");
        item.name = "Folio 1r";
        const sent = photoFileOf(item, (blob, name) => ({ blob, name }));
        expect(sent.name).toBe("Folio 1r.jpg");
        expect(sent.blob).toBe(item.file);
    });

    it("names the problem when two photos get the same name, ignoring case and spaces", () => {
        const items = itemsOf("a.jpg", "b.jpg");
        expect(namesProblem(items)).toBeNull();
        items[1].name = " A ";
        expect(namesProblem(items)).toMatch(/same name/);
    });
});

describe("packetsOf", () => {
    it("fills packets in order up to the target and never reorders", () => {
        const items = addItems(
            [],
            [
                file("a.jpg", 30 * MIB),
                file("b.jpg", 15 * MIB),
                file("c.jpg", 40 * MIB),
                file("d.jpg", 1 * MIB),
            ],
        ).items;
        const packets = packetsOf(items);
        expect(packets.map((p) => p.map((i) => i.name))).toEqual([
            ["a", "b"],
            ["c", "d"],
        ]);
        expect(PACKET_BYTES).toBeLessThan(requestBytes());
    });

    it("sends an image above the target alone", () => {
        const items = addItems(
            [],
            [file("a.jpg", 1), file("big.jpg", 80 * MIB), file("c.jpg", 1)],
        ).items;
        expect(packetsOf(items).map((p) => p.length)).toEqual([1, 1, 1]);
    });
});

describe("credit and readiness", () => {
    it("asks a credit of at least a word", () => {
        expect(creditProblem("")).toBeTruthy();
        expect(creditProblem("   ")).toBeTruthy();
        expect(creditProblem("Photo: A. Name")).toBeNull();
    });

    const ready = (over = {}) => ({
        items: itemsOf("a.jpg"),
        credit: "Photo: A. Name",
        rights: true,
        started: false,
        ...over,
    });

    it("is ready with a photo, a credit and the rights box", () => {
        expect(photoReadiness(ready())).toEqual({ ok: true });
    });

    it.each([
        ["no_photo", { items: [] }],
        ["credit", { credit: " " }],
        ["rights", { rights: false }],
    ])("is blocked by %s", (reason, over) => {
        expect(photoReadiness(ready(over))).toMatchObject({
            ok: false,
            reason,
        });
    });

    it("is blocked by names that collide", () => {
        const items = itemsOf("a.jpg", "b.jpg");
        items[1].name = "a";
        expect(photoReadiness(ready({ items }))).toMatchObject({
            ok: false,
            reason: "names",
        });
    });

    it("lets a manifest this campaign started be attached with no new photo", () => {
        expect(photoReadiness(ready({ items: [], started: true }))).toEqual({
            ok: true,
        });
    });
});

describe("forms", () => {
    const named = (n) => ({ name: n });
    it("builds the create form: operation, title, transaction, files in order", () => {
        const form = createForm({
            title: "Codex",
            transactionId: "tx-1",
            files: [named("a.jpg"), named("b.jpg")],
        });
        expect(form.get("operation")).toBe("create");
        expect(form.get("manifest_title")).toBe("Codex");
        expect(form.get("transaction_id")).toBe("tx-1");
        expect(form.getAll("files").length).toBe(2);
    });

    it("builds the add form on the manifest address, with no operation", () => {
        const form = addForm({ manifest: "/manifest/m1", files: [] });
        expect(form.get("manifest")).toBe("/manifest/m1");
        expect(form.get("operation")).toBeNull();
        expect(form.get("metadata")).toBeNull();
    });

    it("builds the credit form: the manifest and its attribution only", () => {
        const form = attributionForm({
            manifest: "/manifest/m1",
            credit: " Photo: A. Name ",
        });
        expect(form.get("manifest")).toBe("/manifest/m1");
        expect(form.get("manifest_attribution")).toBe("Photo: A. Name");
        expect(form.getAll("files")).toEqual([]);
    });
});

const harness = (over = {}) => {
    const log = [];
    const api = {
        sendManifestForm: vi.fn(async (form) => {
            log.push(
                form.get("operation") === "create"
                    ? "create"
                    : form.get("manifest_attribution")
                      ? "credit"
                      : "add",
            );
            return { url: "/manifest/m1", globalid: "m1" };
        }),
        attachManifest: vi.fn(async () => {
            log.push("attach");
            return { state: "attached", manifest: "/manifest/m1", views: 3 };
        }),
        ...over,
    };
    return { api, log };
};

const three = () => {
    const items = addItems(
        [],
        [
            file("a.jpg", 20 * MIB),
            file("b.jpg", 20 * MIB),
            file("c.jpg", 20 * MIB),
        ],
    ).items;
    return items;
};
const send = (api, extra = {}) =>
    sendPhotos({
        api,
        runId: "r1",
        items: three(),
        credit: "Photo: A. Name",
        title: "Codex",
        transactionId: "tx-1",
        state: { state: "none" },
        makeFile: (blob, name) => ({ name, blob }),
        ...extra,
    });

describe("sendPhotos", () => {
    it("creates with the first packet, credits, attaches, then adds the rest, one request at a time", async () => {
        const { api, log } = harness();
        const result = await send(api);
        expect(log).toEqual(["create", "credit", "attach", "add"]);
        expect(result).toMatchObject({
            ok: true,
            attached: true,
            manifest: "/manifest/m1",
            sent: 3,
        });
        expect(api.attachManifest).toHaveBeenCalledWith("r1", {
            manifest: "/manifest/m1",
        });
    });

    it("sends the whole set in one create when it fits one packet", async () => {
        const { api, log } = harness();
        const items = addItems([], [file("a.jpg"), file("b.jpg")]).items;
        await send(api, { items });
        expect(log).toEqual(["create", "credit", "attach"]);
    });

    it("never starts a request before the previous answered", async () => {
        let open = 0;
        let overlap = false;
        const api = {
            sendManifestForm: vi.fn(async () => {
                open += 1;
                overlap = overlap || open > 1;
                await Promise.resolve();
                open -= 1;
                return { url: "/manifest/m1" };
            }),
            attachManifest: vi.fn(async () => ({ state: "attached" })),
        };
        await send(api);
        expect(overlap).toBe(false);
    });

    it("stops at the first refusal, says whether the document holds the manifest, and sends nothing after", async () => {
        const { api, log } = harness();
        api.attachManifest.mockRejectedValueOnce(
            new ApiError(409, "has_manifest", "Already."),
        );
        const result = await send(api);
        expect(log).toEqual(["create", "credit"]);
        expect(result).toMatchObject({
            ok: false,
            step: "attach",
            attached: false,
            sent: 2,
        });
        expect(result.error.reason).toBe("has_manifest");
    });

    it("reports a failed later packet with the manifest already attached", async () => {
        const { api } = harness();
        let calls = 0;
        const original = api.sendManifestForm;
        api.sendManifestForm = vi.fn(async (form, opts) => {
            calls += 1;
            if (calls === 3) throw new ApiError(500, "http_500");
            return original(form, opts);
        });
        const result = await send(api);
        expect(result).toMatchObject({
            ok: false,
            step: "add",
            attached: true,
            sent: 2,
        });
    });

    it("resumes a manifest this campaign started: no create, the credit, the attach, then the packets", async () => {
        const { api, log } = harness();
        const result = await send(api, {
            state: { state: "started", manifest: "/manifest/m1" },
        });
        expect(log).toEqual(["credit", "attach", "add", "add"]);
        expect(result.ok).toBe(true);
    });

    it("attaches a started manifest with no new photo", async () => {
        const { api, log } = harness();
        await send(api, {
            items: [],
            state: { state: "started", manifest: "/manifest/m1" },
        });
        expect(log).toEqual(["credit", "attach"]);
    });

    it("follows the bytes across the packets", async () => {
        const seen = [];
        const api = {
            sendManifestForm: vi.fn(async (form, { onProgress } = {}) => {
                if (onProgress) onProgress({ loaded: 5, total: 10 });
                return { url: "/manifest/m1" };
            }),
            attachManifest: vi.fn(async () => ({ state: "attached" })),
        };
        await send(api, { onBytes: (b) => seen.push(b) });
        const last = seen[seen.length - 1];
        expect(last.sentBytes).toBe(last.totalBytes);
        expect(seen[0].sentBytes).toBe(0);
        expect(
            seen.some((b) => b.sentBytes > 0 && b.sentBytes < b.totalBytes),
        ).toBe(true);
    });

    it("stops before the next request when asked", async () => {
        const { api, log } = harness();
        await send(api, { shouldStop: () => log.length >= 1 });
        expect(log).toEqual(["create"]);
    });
});

describe("the image limit the server states", () => {
    it("holds the 100 MB the edge allows until the server says another", () => {
        expect(requestBytes()).toBe(100 * MIB - 256 * 1024);
        setFields({ image_max_bytes: 40 * MIB });
        expect(requestBytes()).toBe(40 * MIB - 256 * 1024);
    });

    it("refuses an image above it and names the limit in megabytes", () => {
        setFields({ image_max_bytes: 40 * MIB });
        const { items, refused } = addItems(
            [],
            [file("a.jpg", 41 * MIB), file("b.jpg", 39 * MIB)],
        );
        expect(items.map((i) => i.file.name)).toEqual(["b.jpg"]);
        expect(refused).toEqual([
            {
                name: "a.jpg",
                label: "This image is too large to be sent (40 MB at most).",
            },
        ]);
    });

    it("accepts what the old limit refused when the server raises it", () => {
        setFields({ image_max_bytes: 200 * MIB });
        expect(addItems([], [file("big.tif", 150 * MIB)]).refused).toEqual([]);
    });

    it("never fills a packet above what one request carries", () => {
        setFields({ image_max_bytes: 30 * MIB });
        expect(packetBytes()).toBe(30 * MIB - 256 * 1024);
        resetReference();
        expect(packetBytes()).toBe(PACKET_BYTES);
    });
});

describe("sendErrorText", () => {
    it("words the image manager's refusal of a file that is not an image", () => {
        expect(sendErrorText(new ApiError(400, "not_an_image"))).toBe(
            "This file is not a readable image. Nothing was added.",
        );
        expect(
            sendErrorText(new ApiError(400, "not_an_image", "Not an image.")),
        ).toBe("Not an image.");
    });

    it("keeps the server's wording and words a bare 500 as a failed read of the image", () => {
        expect(sendErrorText(new ApiError(409, "has_manifest", "Held."))).toBe(
            "Held.",
        );
        expect(sendErrorText(new ApiError(500, "http_500"))).toMatch(/image/i);
    });

    it("words the reasons the photo route sends when its message is absent", () => {
        expect(sendErrorText(new ApiError(502, "image_service"))).toMatch(
            /image server/i,
        );
        expect(sendErrorText(new ApiError(400, "bad_request"))).toMatch(
            /photos/i,
        );
        expect(sendErrorText(new ApiError(502, "image_service", "Down."))).toBe(
            "Down.",
        );
    });
});

describe("sendPhotos on a manifest the Document already holds", () => {
    it("adds the packets only: no create, credit or attach", async () => {
        const { api, log } = harness();
        await send(api, {
            state: { state: "attached", manifest: "/manifest/m1" },
        });
        expect(log).toEqual(["add", "add"]);
    });
});

describe("lines", () => {
    it("says what the Document holds after an attach, and the views without an image service", () => {
        expect(attachedLine({ views: 3, placeable: 3 }).includes("3")).toBe(
            true,
        );
        const partial = attachedLine({ views: 3, placeable: 1 });
        expect(partial).toContain("2");
        expect(attachedLine({ views: 1, placeable: 1 })).toMatch(/1 view/);
    });

    it("says how many views a started manifest holds", () => {
        expect(startedLine({ views: 4 })).toContain("4");
    });

    it("says what is public and what is not after a stop", () => {
        const before = stoppedLine({
            error: new ApiError(502, "unreachable", "Down."),
            attached: false,
            sent: 0,
            total: 3,
        });
        expect(before).toContain("Down.");
        const partial = stoppedLine({
            error: new ApiError(500, "http_500"),
            attached: false,
            sent: 2,
            total: 3,
        });
        expect(partial).toMatch(/2/);
        expect(partial).not.toBe(before);
        const held = stoppedLine({
            error: new ApiError(500, "http_500"),
            attached: true,
            sent: 2,
            total: 3,
        });
        expect(held).not.toBe(partial);
    });
});

describe("fake images", () => {
    const bytesOf = (...b) => new Uint8Array(b);

    it("refuses an empty image as unreadable, a wrong extension as a format", () => {
        const { items, refused } = addItems(
            [],
            [file("a.jpg", 0), file("b.pdf", 5)],
        );
        expect(items).toEqual([]);
        expect(refused.map((r) => r.label)).toEqual([
            "This file is empty or is not a readable image.",
            "Only JPEG, PNG and TIFF images are accepted.",
        ]);
    });

    it("knows the signatures of JPEG, PNG and TIFF", () => {
        expect(hasImageSignature(bytesOf(0xff, 0xd8, 0xff, 0xe0))).toBe(true);
        expect(hasImageSignature(bytesOf(0x89, 0x50, 0x4e, 0x47))).toBe(true);
        expect(hasImageSignature(bytesOf(0x49, 0x49, 0x2a, 0x00))).toBe(true);
        expect(hasImageSignature(bytesOf(0x4d, 0x4d, 0x00, 0x2a))).toBe(true);
        expect(hasImageSignature(bytesOf(0x68, 0x65, 0x6c, 0x6c))).toBe(false);
        expect(hasImageSignature(bytesOf(0xff))).toBe(false);
    });

    it("sets aside a text file named .jpg, keeps a real one", async () => {
        const make = (name, bytes) => ({
            name,
            size: 10,
            slice: () => ({ arrayBuffer: async () => bytes.buffer }),
        });
        const good = make("a.jpg", bytesOf(0xff, 0xd8, 0xff, 0xe0));
        const fake = make("b.jpg", bytesOf(0x68, 0x65, 0x6c, 0x6c));
        const { kept, refused } = await checkSignatures([good, fake]);
        expect(kept).toEqual([good]);
        expect(refused).toEqual([
            {
                name: "b.jpg",
                label: "This file is empty or is not a readable image.",
            },
        ]);
    });

    it("says a wrong extension with the wrong bytes is a format problem", async () => {
        const fake = {
            name: "c.pdf",
            size: 10,
            slice: () => ({
                arrayBuffer: async () => bytesOf(0x25, 0x50, 0x44, 0x46).buffer,
            }),
        };
        const { refused } = await checkSignatures([fake]);
        expect(refused[0].label).toBe(
            "Only JPEG, PNG and TIFF images are accepted.",
        );
    });
});
