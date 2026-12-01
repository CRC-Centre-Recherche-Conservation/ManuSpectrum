import { describe, expect, it, vi } from "vitest";
import {
    createAlertOf,
    savedAlert,
    saveFailedAlert,
    showUndoReport,
} from "./alerts";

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

describe("showUndoReport", () => {
    const setup = () => {
        const shown = [];
        const alertOf = createAlertOf({
            AlertViewModel: FakeAlert,
            show: (alert) => shown.push(alert),
            title: "Delete",
        });
        return { shown, alertOf };
    };

    it("is a blue alert with one line per report line, names escaped", () => {
        const { shown, alertOf } = setup();
        showUndoReport(alertOf, [`1 kept: ${HOSTILE}`, "second"]);
        expect(shown[0].type).toBe("ep-alert-blue mf-alert-report");
        expect(shown[0].title).toBe("Delete");
        expect(shown[0].text).toBe(
            "1 kept: &lt;img src=x onerror=&quot;alert(1)&quot;&gt;<br>second",
        );
        expect(shown[0].text).not.toContain("<img");
        expect(shown[0].cancel).toBe(false);
    });

    it("resolves when the alert is closed, by its button or its ×", async () => {
        const { shown, alertOf } = setup();
        const byButton = showUndoReport(alertOf, ["a"]);
        shown[0].ok();
        expect(await byButton).toBe(true);
        const byCross = showUndoReport(alertOf, ["a"]);
        shown[1].close();
        expect(await byCross).toBe(true);
    });
});

describe("page alerts for a save", () => {
    const params = () => {
        const pageVm = { alert: vi.fn() };
        const form = { AlertViewModel: FakeAlert };
        return { pageVm, form };
    };

    it("a failed save is a red alert titled « The step was not saved », text escaped", () => {
        const p = params();
        saveFailedAlert(p, `bad ${HOSTILE}\nsecond`);
        const alert = p.pageVm.alert.mock.calls[0][0];
        expect(alert.type).toBe("ep-alert-red");
        expect(alert.title).toBe("The step was not saved");
        expect(alert.text).toContain("&lt;img");
        expect(alert.text).toContain("<br>second");
    });

    it("a saved step with work left is a blue alert titled « Step saved »", () => {
        const p = params();
        savedAlert(p, "3 left");
        const alert = p.pageVm.alert.mock.calls[0][0];
        expect(alert.type).toBe("ep-alert-blue");
        expect(alert.title).toBe("Step saved");
        expect(alert.text).toBe("3 left");
    });

    it.each([
        ["no params", () => undefined],
        ["no page", () => ({ form: { AlertViewModel: FakeAlert } })],
        [
            "a page without alert",
            () => ({ pageVm: {}, form: { AlertViewModel: FakeAlert } }),
        ],
    ])("shows nothing, and does not throw, with %s", (name, make) => {
        expect(() => saveFailedAlert(make(), "x")).not.toThrow();
    });

    it("shows nothing without the form's AlertViewModel", () => {
        const p = { pageVm: { alert: vi.fn() }, form: {} };
        saveFailedAlert(p, "x");
        expect(p.pageVm.alert).not.toHaveBeenCalled();
    });
});
