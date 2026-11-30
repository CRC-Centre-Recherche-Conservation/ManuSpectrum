import { describe, expect, it } from "vitest";
import { alertHtml, createAlertOf, showReport } from "./alerts";

// The shape of Arches' `viewmodels/alert` (8.2): `ok` and `cancel` call
// `close` first, then their callback; the × calls `close` alone.
class FakeAlert {
    constructor(type, title, text, cancel, ok) {
        this.type = type;
        this.title = title;
        this.text = text;
        this.active = true;
        this.close = () => {
            this.active = false;
        };
        this.ok = false;
        this.cancel = false;
        if (typeof ok === "function") {
            this.ok = () => {
                this.close();
                ok();
            };
        }
        if (typeof cancel === "function") {
            this.cancel = () => {
                this.close();
                cancel();
            };
        }
    }
}

const HOSTILE = '<img src=x onerror="alert(1)">';

describe("alertHtml", () => {
    it("escapes markup and turns line breaks into <br>", () => {
        expect(alertHtml(`a & ${HOSTILE}\nb 'c'`)).toBe(
            "a &amp; &lt;img src=x onerror=&quot;alert(1)&quot;&gt;<br>b &#39;c&#39;",
        );
    });
    it("reads nothing as an empty text", () => {
        expect(alertHtml(null)).toBe("");
        expect(alertHtml(undefined)).toBe("");
    });
});

describe("createAlertOf", () => {
    const setup = () => {
        const shown = [];
        const alertOf = createAlertOf({
            AlertViewModel: FakeAlert,
            show: (alert) => shown.push(alert),
            title: "Delete",
        });
        return { shown, alertOf };
    };

    it("hands the alert an escaped text", () => {
        const { shown, alertOf } = setup();
        alertOf("ep-alert-red", `${HOSTILE} (${HOSTILE})`, false);
        expect(shown[0].text).not.toContain("<img");
        expect(shown[0].text).toContain("&lt;img");
        expect(shown[0].title).toBe("Delete");
    });

    it("resolves true on OK and false on Cancel", async () => {
        const { shown, alertOf } = setup();
        const ok = alertOf("a", "x", true);
        shown[0].ok();
        expect(await ok).toBe(true);
        const cancel = alertOf("a", "x", true);
        shown[1].cancel();
        expect(await cancel).toBe(false);
    });

    it("settles a question closed with the ×: false, so nothing stays pending", async () => {
        const { shown, alertOf } = setup();
        const answer = alertOf("a", "x", true);
        shown[0].close();
        expect(await answer).toBe(false);
    });

    it("settles a notice closed with the ×: true", async () => {
        const { shown, alertOf } = setup();
        const answer = alertOf("a", "x", false);
        shown[0].close();
        expect(await answer).toBe(true);
        expect(shown[0].cancel).toBe(false);
    });

    it("keeps the answer of OK when it closes first", async () => {
        const { shown, alertOf } = setup();
        const answer = alertOf("a", "x", true);
        shown[0].ok();
        expect(await answer).toBe(true);
    });
});

describe("showReport", () => {
    it("writes names as text, never as markup, and closes on the button", async () => {
        document.body.innerHTML = '<button id="opener">x</button>';
        const opener = document.getElementById("opener");
        opener.focus();
        const closed = showReport({
            title: "Report",
            lines: [`1 kept: ${HOSTILE}`, "second"],
            closeLabel: "Close",
        });
        const panel = document.querySelector(".mf-report");
        expect(panel.querySelector("img")).toBeNull();
        expect(
            [...panel.querySelectorAll("li")].map((l) => l.textContent),
        ).toEqual([`1 kept: ${HOSTILE}`, "second"]);
        expect(panel.querySelector("h4").textContent).toBe("Report");
        expect(document.activeElement.textContent).toBe("Close");
        panel.querySelector("button").click();
        expect(await closed).toBe(true);
        expect(document.querySelector(".mf-report")).toBeNull();
        expect(document.activeElement).toBe(opener);
    });

    it("closes on Escape and on a click outside, and keeps Tab inside", async () => {
        document.body.innerHTML = "";
        const first = showReport({ title: "t", lines: ["a"], closeLabel: "c" });
        const tab = new KeyboardEvent("keydown", {
            key: "Tab",
            bubbles: true,
            cancelable: true,
        });
        document.dispatchEvent(tab);
        expect(tab.defaultPrevented).toBe(true);
        expect(document.activeElement.textContent).toBe("c");
        document.dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
        );
        expect(await first).toBe(true);
        const second = showReport({
            title: "t",
            lines: ["a"],
            closeLabel: "c",
        });
        document.querySelector(".mf-report").click();
        expect(document.querySelector(".mf-report")).not.toBeNull();
        document.querySelector(".mf-report-back").click();
        expect(await second).toBe(true);
        document.dispatchEvent(
            new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
        );
    });

    it("ignores other keys", async () => {
        document.body.innerHTML = "";
        const done = showReport({ title: "t", lines: [], closeLabel: "c" });
        document.dispatchEvent(
            new KeyboardEvent("keydown", { key: "a", bubbles: true }),
        );
        expect(document.querySelector(".mf-report")).not.toBeNull();
        document.querySelector("button").click();
        await done;
    });
});
