import ko from "knockout";
import { describe, expect, it } from "vitest";
import { goToStep, stepNameOf } from "./steps";

// Arches' `viewmodels/workflow`: `steps` is an observable array, `activeStep`
// an observable, a step's `name` the plain string of its configuration.
const workflow = () => {
    const w = {
        steps: ko.observableArray(),
        activeStep: ko.observable(),
    };
    w.steps(["mf-document", "mf-files", "mf-review"].map((name) => ({ name })));
    w.activeStep(w.steps()[2]);
    return w;
};

describe("goToStep", () => {
    it("activates the step of that name", () => {
        const w = workflow();
        expect(goToStep(w, "mf-files")).toBe(true);
        expect(w.activeStep()).toBe(w.steps()[1]);
    });

    it("reads a name held in an observable", () => {
        const w = workflow();
        w.steps()[0].name = ko.observable("mf-document");
        expect(goToStep(w, "mf-document")).toBe(true);
        expect(w.activeStep()).toBe(w.steps()[0]);
    });

    it("leaves the active step alone when there is none of that name", () => {
        const w = workflow();
        const before = w.activeStep();
        expect(goToStep(w, "mf-zzz")).toBe(false);
        expect(w.activeStep()).toBe(before);
    });
});

describe("stepNameOf", () => {
    it("prefixes the key", () => {
        expect(stepNameOf("review")).toBe("mf-review");
    });
});

describe("stepNameOf prefix", () => {
    it("defaults to mf and takes another workflow's prefix", () => {
        expect(stepNameOf("review")).toBe("mf-review");
        expect(stepNameOf("table", "ac")).toBe("ac-table");
    });
});
