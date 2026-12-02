import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {}, urls: {} },
}));

import { createStepErrors } from "./mf-step-errors";

describe("createStepErrors", () => {
    it("shows the action's error before the poll's", () => {
        const errors = createStepErrors();
        errors.poll("poll text");
        expect(errors.error()).toBe("poll text");
        errors.action("action text");
        expect(errors.error()).toBe("action text");
        errors.action(null);
        errors.poll(null);
        expect(errors.error()).toBe(null);
    });

    it("fail shows the text of the failure", () => {
        const errors = createStepErrors();
        errors.fail({ reason: "network" });
        expect(errors.error()).toMatch(/\S/);
    });

    it("fail on a gone run calls onGone first, then shows the gone text", () => {
        const errors = createStepErrors();
        const onGone = vi.fn(() => expect(errors.error()).toBe(null));
        errors.fail({ reason: "gone" }, { onGone });
        expect(onGone).toHaveBeenCalledTimes(1);
        expect(errors.error()).toMatch(/\S/);
        const other = createStepErrors();
        other.fail({ reason: "network" }, { onGone });
        expect(onGone).toHaveBeenCalledTimes(1);
    });
});
