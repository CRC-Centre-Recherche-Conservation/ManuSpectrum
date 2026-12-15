import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { FEEDBACK_MS, init } from "./iiif-report-menu.js";

const URL_V3 = "https://x/iiif/v3/manifest/1";

const MARKUP = `<details class="ms-iiif-menu" data-ms-iiif-menu data-copied="Link copied" data-failed="Copy failed">
  <summary class="ms-iiif-menu__toggle">IIIF</summary>
  <div>
    <button type="button" data-ms-copy-url="${URL_V3}"><i class="fa fa-clipboard"></i></button>
    <p role="status" data-ms-iiif-status></p>
  </div>
</details>
<button id="outside" type="button">outside</button>`;

let root;
let destroy;

function icon() {
    return root.querySelector("[data-ms-copy-url] i");
}

function status() {
    return root.querySelector("[data-ms-iiif-status]");
}

function setClipboard(value) {
    Object.defineProperty(navigator, "clipboard", {
        value,
        configurable: true,
    });
}

async function flush() {
    await Promise.resolve();
    await Promise.resolve();
    await new Promise((resolve) => setTimeout(resolve, 40));
}

beforeEach(async () => {
    document.body.innerHTML = MARKUP;
    root = document.querySelector("[data-ms-iiif-menu]");
    root.open = true;
    await new Promise((resolve) => setTimeout(resolve, 0));
    destroy = init(root);
});

afterEach(() => {
    destroy();
    setClipboard(undefined);
    vi.restoreAllMocks();
});

describe("iiif-report-menu", () => {
    it("copies the url and reports success", async () => {
        const writeText = vi.fn().mockResolvedValue();
        setClipboard({ writeText });
        root.querySelector("[data-ms-copy-url]").click();
        await flush();
        expect(writeText).toHaveBeenCalledWith(URL_V3);
        expect(status().textContent).toBe("Link copied");
        expect(icon().classList).toContain("fa-check");
        expect(icon().classList).not.toContain("fa-clipboard");
    });

    it("puts the clipboard icon back after the feedback delay", async () => {
        setClipboard({ writeText: vi.fn().mockResolvedValue() });
        root.querySelector("[data-ms-copy-url]").click();
        await flush();
        vi.useFakeTimers();
        try {
            root.querySelector("[data-ms-copy-url]").click();
            await vi.advanceTimersByTimeAsync(FEEDBACK_MS);
        } finally {
            vi.useRealTimers();
        }
        expect(icon().classList).toContain("fa-clipboard");
        expect(icon().classList).not.toContain("fa-check");
    });

    it("reports failure when writeText rejects", async () => {
        setClipboard({ writeText: vi.fn().mockRejectedValue(new Error("no")) });
        root.querySelector("[data-ms-copy-url]").click();
        await flush();
        expect(status().textContent).toBe("Copy failed");
        expect(icon().classList).toContain("fa-exclamation-triangle");
    });

    it("reports failure when the clipboard API is missing", async () => {
        setClipboard(undefined);
        expect(() =>
            root.querySelector("[data-ms-copy-url]").click(),
        ).not.toThrow();
        await flush();
        expect(status().textContent).toBe("Copy failed");
    });

    it("announces the same message twice by clearing it first", async () => {
        setClipboard({ writeText: vi.fn().mockResolvedValue() });
        const seen = [];
        new MutationObserver(() => seen.push(status().textContent)).observe(
            status(),
            { childList: true, characterData: true, subtree: true },
        );
        root.querySelector("[data-ms-copy-url]").click();
        await flush();
        root.querySelector("[data-ms-copy-url]").click();
        await flush();
        await Promise.resolve();
        expect(seen.filter((text) => text === "Link copied")).toHaveLength(2);
        expect(seen).toContain("");
    });

    it("closes on Escape and focuses the summary", () => {
        root.querySelector("[data-ms-copy-url]").focus();
        root.querySelector("[data-ms-copy-url]").dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
        );
        expect(root.open).toBe(false);
        expect(document.activeElement).toBe(root.querySelector("summary"));
    });

    it("closes on a click outside the menu", () => {
        document.getElementById("outside").click();
        expect(root.open).toBe(false);
    });

    it("keeps the menu open on a click inside", () => {
        root.querySelector("p").click();
        expect(root.open).toBe(true);
    });

    it("clears the status when the menu is reopened", async () => {
        setClipboard({ writeText: vi.fn().mockResolvedValue() });
        root.querySelector("[data-ms-copy-url]").click();
        await flush();
        root.open = false;
        root.dispatchEvent(new Event("toggle"));
        root.open = true;
        root.dispatchEvent(new Event("toggle"));
        expect(status().textContent).toBe("");
    });

    it("removes its listeners on destroy", async () => {
        const writeText = vi.fn().mockResolvedValue();
        setClipboard({ writeText });
        destroy();
        root.querySelector("[data-ms-copy-url]").click();
        document.getElementById("outside").click();
        await flush();
        expect(writeText).not.toHaveBeenCalled();
        expect(root.open).toBe(true);
    });

    it("wires every menu already in the page when it is loaded", async () => {
        destroy();
        vi.resetModules();
        await import("./iiif-report-menu.js");

        root.dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
        );

        expect(root.open).toBe(false);
        expect(document.activeElement).toBe(root.querySelector("summary"));
    });
});
