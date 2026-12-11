import { afterEach, describe, expect, it, vi } from "vitest";

const read = vi.hoisted(() => async (path) => {
    const fs = await import("fs");
    return fs
        .readFileSync(
            `manuspectrum/templates/views/components/workflows/${path}`,
            "utf8",
        )
        .replace("{% load i18n %}", "")
        .replace(
            /\{%\s*trans\s+(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*%\}/g,
            (m, a, b) => a || b,
        );
});
vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {}, urls: {} },
}));
vi.mock("js-cookie", () => ({ default: { get: vi.fn() } }));
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-document-image.htm",
    async () => ({
        default: await read("analysis-campaign-workflow/ac-document-image.htm"),
    }),
);

import ko from "knockout";
import { ApiError } from "utils/measurement-files/api";
import "./ac-document-image";

const settle = async () => {
    for (let i = 0; i < 25; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const photo = (name, size = 1000) => {
    const file = new File(["x"], name, { type: "image/jpeg" });
    Object.defineProperty(file, "size", { value: size });
    return file;
};

const fakeApi = ({ state = { state: "none" }, ...over } = {}) => {
    const log = [];
    return {
        log,
        documentManifest: vi.fn(async () => ({
            transaction_id: "tx-1",
            manifest: null,
            views: null,
            ...state,
        })),
        sendManifestForm: vi.fn(async (form) => {
            log.push(
                form.get("operation") === "create"
                    ? "create"
                    : form.get("manifest_attribution")
                      ? "credit"
                      : "add",
            );
            return { url: "/manifest/m1" };
        }),
        attachManifest: vi.fn(async (_run, body) => {
            log.push(body.url ? "register" : "attach");
            return {
                state: "attached",
                manifest: "/manifest/m1",
                views: 2,
                placeable: 2,
            };
        }),
        ...over,
    };
};

const mount = async ({
    api = fakeApi(),
    runId = "r1",
    lacksImage = true,
    imageMb,
} = {}) => {
    const model = {
        api,
        runId: ko.observable(runId),
        documentName: ko.observable("Codex"),
        lacksImage: ko.observable(lacksImage),
        imageMb: imageMb ? ko.observable(imageMb) : undefined,
        onPending: vi.fn(),
        onAttached: vi.fn(),
    };
    const el = document.createElement("div");
    el.innerHTML =
        '<ac-document-image params="api: api, runId: runId, documentName: documentName, lacksImage: lacksImage, imageMb: imageMb, onPending: onPending, onAttached: onAttached"></ac-document-image>';
    document.body.appendChild(el);
    ko.applyBindings(model, el);
    await settle();
    return { el, model, api };
};

const text = (el) => el.textContent.replace(/\s+/g, " ");
const click = (el, selector, index = 0) => {
    el.querySelectorAll(selector)[index].click();
};
const buttons = (el, label) =>
    [...el.querySelectorAll("button")].find((b) =>
        b.textContent.includes(label),
    );
const setValue = (el, input, value) => {
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
};
const pick = (el, files) => {
    const input = el.querySelector('input[type="file"]');
    Object.defineProperty(input, "files", { value: files, configurable: true });
    input.dispatchEvent(new Event("change", { bubbles: true }));
};

describe("the Document image panel", () => {
    afterEach(() => {
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    it("says what becomes public, final and attributed before anything is sent", async () => {
        const { el } = await mount();
        const t = text(el);
        expect(t).toContain("public as soon as they are sent");
        expect(t).toContain("GPS");
        expect(t).toContain("permanent change recorded under your name");
        expect(t).toContain("does not remove it");
    });

    it("states the image limit the step was given, not a fixed one", async () => {
        const { el } = await mount({ imageMb: 40 });
        expect(text(el)).toContain("JPEG, PNG or TIFF, 40 MB at most each.");
        expect(text(el)).not.toContain("100 MB");
    });

    it("states 100 MB when the step gave none", async () => {
        const { el } = await mount();
        expect(text(el)).toContain("JPEG, PNG or TIFF, 100 MB at most each.");
    });

    it("shows nothing before the run exists, only a hint", async () => {
        const { el, api } = await mount({ runId: null });
        expect(el.querySelector(".ac-doc-image")).toBeNull();
        expect(text(el)).toContain("once this step is saved");
        expect(api.documentManifest).not.toHaveBeenCalled();
    });

    it("keeps the hint to a Document that lacks an image", async () => {
        const held = await mount({ runId: null, lacksImage: false });
        expect(held.el.querySelector("p.help-block").style.display).toBe(
            "none",
        );
    });

    it("says what a JPEG keeps and what it loses", async () => {
        const { el } = await mount();
        expect(text(el)).toContain("serial numbers");
        expect(text(el)).toContain("author, copyright");
    });

    it("tells the step when photos are picked, and says they are not sent yet", async () => {
        const { el, model } = await mount();
        expect(model.onPending).not.toHaveBeenCalled();
        pick(el, [{ name: "a.jpg", size: 10 }]);
        await settle();
        expect(model.onPending).toHaveBeenCalled();
        expect(text(el)).toContain("1 photo is not sent yet");
    });

    it("sets a text file named .jpg aside before listing it", async () => {
        const { el } = await mount();
        const fake = {
            name: "x.jpg",
            size: 10,
            slice: () => ({
                arrayBuffer: async () =>
                    new Uint8Array([104, 101, 108, 108]).buffer,
            }),
        };
        pick(el, [fake]);
        await settle();
        expect(text(el)).toContain(
            "This file is empty or is not a readable image.",
        );
        expect(text(el)).not.toContain("1 photo is not sent yet");
    });

    it("shows nothing for a Document that already holds a manifest", async () => {
        const { el } = await mount({
            api: fakeApi({
                state: { state: "attached", manifest: "/m", views: 2 },
            }),
        });
        expect(el.querySelector(".ac-doc-image")).toBeNull();
    });

    it("keeps only accepted photos and lists the refused with a reason", async () => {
        const { el } = await mount();
        pick(el, [photo("a.jpg"), photo("b.jp2"), photo("c.png")]);
        await settle();
        expect(el.querySelectorAll(".ac-photo-row").length).toBe(2);
        expect(text(el)).toContain("b.jp2");
        expect(text(el)).toContain("Only JPEG, PNG and TIFF");
    });

    it("renames, reorders and removes before sending, and sends the chosen order and names", async () => {
        const api = fakeApi();
        const { el } = await mount({ api });
        pick(el, [photo("a.jpg"), photo("b.jpg")]);
        await settle();
        click(el, ".ac-photo-row", 0);
        const rows = () => el.querySelectorAll(".ac-photo-row");
        setValue(el, rows()[0].querySelector("input"), "Folio 1r");
        rows()[0].querySelectorAll("button")[1].click();
        await settle();
        expect([...rows()].map((r) => r.querySelector("input").value)).toEqual([
            "b",
            "Folio 1r",
        ]);
        setValue(
            el,
            el.querySelector('input[maxlength="500"]'),
            "Photo: A. Name",
        );
        el.querySelector('input[type="checkbox"]').click();
        buttons(el, "Send the photos").click();
        await settle();
        const form = api.sendManifestForm.mock.calls[0][0];
        expect(form.getAll("files").map((f) => f.name)).toEqual([
            "b.jpg",
            "Folio 1r.jpg",
        ]);
        expect(form.get("manifest_title")).toBe("Codex");
        expect(form.get("transaction_id")).toBe("tx-1");
    });

    it("sends nothing without a credit or the rights box, and says why", async () => {
        const api = fakeApi();
        const { el } = await mount({ api });
        pick(el, [photo("a.jpg")]);
        await settle();
        buttons(el, "Send the photos").click();
        await settle();
        expect(api.sendManifestForm).not.toHaveBeenCalled();
        expect(text(el)).toContain("credit");
        setValue(
            el,
            el.querySelector('input[maxlength="500"]'),
            "Photo: A. Name",
        );
        buttons(el, "Send the photos").click();
        await settle();
        expect(api.sendManifestForm).not.toHaveBeenCalled();
        expect(text(el)).toContain(
            "Confirm that you hold the right to publish",
        );
    });

    it("creates, credits, attaches, says what the Document holds and tells the step", async () => {
        const api = fakeApi({
            documentManifest: vi
                .fn()
                .mockResolvedValueOnce({
                    state: "none",
                    transaction_id: "tx-1",
                })
                .mockResolvedValue({ state: "attached", views: 1 }),
        });
        const { el, model } = await mount({ api });
        pick(el, [photo("a.jpg")]);
        await settle();
        setValue(
            el,
            el.querySelector('input[maxlength="500"]'),
            "Photo: A. Name",
        );
        el.querySelector('input[type="checkbox"]').click();
        buttons(el, "Send the photos").click();
        await settle();
        expect(api.log).toEqual(["create", "credit", "attach"]);
        expect(text(el)).toContain(
            "The document now holds a manifest of 1 view.",
        );
        expect(model.onAttached).toHaveBeenCalled();
        expect(el.querySelector(".ac-photo-list")).toBeNull();
    });

    it("resumes the manifest this campaign started: no second create", async () => {
        const api = fakeApi({
            state: { state: "started", manifest: "/manifest/m1", views: 2 },
        });
        const { el } = await mount({ api });
        expect(text(el)).toContain("A manifest of 2 views was started");
        setValue(
            el,
            el.querySelector('input[maxlength="500"]'),
            "Photo: A. Name",
        );
        el.querySelector('input[type="checkbox"]').click();
        buttons(el, "Send the photos").click();
        await settle();
        expect(api.log).toEqual(["credit", "attach"]);
    });

    it("after a failure past the attach, keeps the photos not yet sent and says the Document holds the rest", async () => {
        const api = fakeApi();
        let calls = 0;
        const original = api.sendManifestForm;
        api.sendManifestForm = vi.fn(async (form, options) => {
            calls += 1;
            if (calls === 3) throw new ApiError(500, "http_500");
            return original(form, options);
        });
        const { el } = await mount({ api });
        pick(el, [
            photo("a.jpg", 30 * 1024 * 1024),
            photo("b.jpg", 30 * 1024 * 1024),
        ]);
        await settle();
        setValue(
            el,
            el.querySelector('input[maxlength="500"]'),
            "Photo: A. Name",
        );
        el.querySelector('input[type="checkbox"]').click();
        buttons(el, "Send the photos").click();
        await settle();
        expect(el.querySelectorAll(".ac-photo-row").length).toBe(1);
        expect(text(el)).toContain(
            "1 of 2 photos were sent and the document holds them",
        );
        expect(buttons(el, "Send the photos")).toBeTruthy();
    });

    it("shows a failed send right after the Send button, and a refused address right after its button", async () => {
        const api = fakeApi({
            sendManifestForm: vi.fn(async () => {
                throw new ApiError(500, "http_500");
            }),
            attachManifest: vi.fn(async () => {
                throw new ApiError(400, "invalid_url");
            }),
        });
        const { el } = await mount({ api });
        pick(el, [photo("a.jpg")]);
        await settle();
        setValue(el, el.querySelector('input[maxlength="500"]'), "Photo: A.");
        el.querySelector('input[type="checkbox"]').click();
        const send = buttons(el, "Send the photos");
        send.click();
        await settle();
        const after = (button) => {
            let next = button.nextElementSibling;
            while (next && !next.matches(".alert-danger")) {
                next = next.nextElementSibling;
            }
            return next;
        };
        const alert = after(send);
        expect(alert).not.toBeNull();
        expect(alert.textContent).toContain("could not read one of these");
        expect(alert.getAttribute("role")).toBe("alert");
        expect(el.querySelectorAll(".alert-danger").length).toBe(1);

        buttons(el, "Use a IIIF manifest URL").click();
        await settle();
        expect(el.querySelectorAll(".alert-danger").length).toBe(0);
        setValue(el, el.querySelector('input[type="url"]'), "nope");
        const check = buttons(el, "Validate and use this manifest");
        check.click();
        await settle();
        expect(after(check)).not.toBeNull();
        expect(el.querySelectorAll(".alert-danger").length).toBe(1);
    });

    it("registers a pasted address and shows the server's wording of a refusal", async () => {
        const api = fakeApi();
        api.attachManifest
            .mockRejectedValueOnce(
                new ApiError(
                    502,
                    "unreachable",
                    "This URL could not be reached.",
                ),
            )
            .mockResolvedValue({
                state: "attached",
                manifest: "/manifest/r",
                views: 3,
                placeable: 2,
            });
        const { el, model } = await mount({ api });
        buttons(el, "Use a IIIF manifest URL").click();
        await settle();
        const input = el.querySelector('input[type="url"]');
        setValue(el, input, "https://example.test/manifest.json");
        buttons(el, "Validate and use this manifest").click();
        await settle();
        expect(text(el)).toContain("could not be reached");
        buttons(el, "Validate and use this manifest").click();
        await settle();
        expect(api.attachManifest).toHaveBeenLastCalledWith("r1", {
            url: "https://example.test/manifest.json",
        });
        expect(text(el)).toContain("manifest of 3 views");
        expect(text(el)).toContain("1 view has no image service");
        expect(model.onAttached).toHaveBeenCalled();
    });

    it("writes every text with the text binding: a photo name stays text", async () => {
        const { el } = await mount();
        pick(el, [photo("<b>x</b>.jpg")]);
        await settle();
        expect(el.querySelector(".ac-photo-row b")).toBeNull();
    });
});
