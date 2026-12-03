import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createToaster } from "./toast";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("createToaster", () => {
    it("shows a value and clears it after the delay", () => {
        const shown = [];
        const toaster = createToaster((value) => shown.push(value), 7000);
        toaster.show({ text: "a" });
        expect(shown).toEqual([{ text: "a" }]);
        vi.advanceTimersByTime(6999);
        expect(shown).toHaveLength(1);
        vi.advanceTimersByTime(1);
        expect(shown).toEqual([{ text: "a" }, null]);
    });

    it("restarts the delay when a new value comes", () => {
        const shown = [];
        const toaster = createToaster((value) => shown.push(value), 7000);
        toaster.show("a");
        vi.advanceTimersByTime(5000);
        toaster.show("b");
        vi.advanceTimersByTime(5000);
        expect(shown).toEqual(["a", "b"]);
        vi.advanceTimersByTime(2000);
        expect(shown).toEqual(["a", "b", null]);
    });

    it("dismisses at once and stops without showing anything", () => {
        const shown = [];
        const toaster = createToaster((value) => shown.push(value), 7000);
        toaster.show("a");
        toaster.dismiss();
        expect(shown).toEqual(["a", null]);
        vi.advanceTimersByTime(8000);
        expect(shown).toEqual(["a", null]);
        toaster.show("b");
        toaster.stop();
        vi.advanceTimersByTime(8000);
        expect(shown).toEqual(["a", null, "b"]);
    });
});
