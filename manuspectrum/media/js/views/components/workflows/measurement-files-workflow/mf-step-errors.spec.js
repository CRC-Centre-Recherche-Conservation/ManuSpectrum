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

    it("an action's error can be dismissed, except a run that is gone and a poll's error", () => {
        const errors = createStepErrors();
        expect(errors.canDismiss()).toBe(false);
        errors.fail({ reason: "network" });
        expect(errors.canDismiss()).toBe(true);
        errors.fail({ reason: "gone" });
        expect(errors.canDismiss()).toBe(false);
        errors.action(null);
        errors.poll("poll text");
        expect(errors.canDismiss()).toBe(false);
    });

    it("dismiss clears the action's error and gives the focus back to the step", () => {
        const errors = createStepErrors();
        document.body.innerHTML =
            '<div class="mf-col"><button class="close">x</button><input id="first"></div>';
        const close = document.querySelector(".close");
        errors.error.subscribe((text) => text || close.remove());
        errors.fail({ reason: "network" });
        close.focus();
        errors.dismiss(null, { target: close });
        expect(errors.error()).toBe(null);
        expect(document.activeElement).toBe(document.getElementById("first"));
        document.body.innerHTML = "";
    });
});
