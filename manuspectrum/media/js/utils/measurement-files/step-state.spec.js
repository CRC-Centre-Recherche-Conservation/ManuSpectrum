import ko from "knockout";
import { describe, expect, it } from "vitest";
import { createSerial, heldOn, persistValue } from "./step-state";

describe("heldOn", () => {
    it("gives every instance of a step the value its predecessor made", () => {
        const form = {};
        const first = heldOn(form, "msNotice", () => ({ text: null }));
        first.text = "Saved.";
        const rebuilt = heldOn(form, "msNotice", () => ({ text: null }));
        expect(rebuilt).toBe(first);
        expect(rebuilt.text).toBe("Saved.");
    });

    it("keeps a falsy value the first instance stored", () => {
        const form = {};
        heldOn(form, "k", () => 0);
        expect(heldOn(form, "k", () => 1)).toBe(0);
    });

    it("makes a fresh value each time without a form", () => {
        expect(heldOn(undefined, "k", () => ({}))).not.toBe(
            heldOn(undefined, "k", () => ({})),
        );
    });
});

describe("persistValue", () => {
    const form = (saved) => ({
        value: ko.observable(null),
        savedData: ko.observable(saved),
        dirty: ko.observable(true),
    });

    it("saves a new value once and clears the dirty flag", () => {
        const f = form(null);
        let writes = 0;
        f.savedData.subscribe(() => (writes += 1));
        persistValue(f, { journal: 1 });
        expect(f.value()).toEqual({ journal: 1 });
        expect(f.savedData()).toEqual({ journal: 1 });
        expect(writes).toBe(1);
        expect(f.dirty()).toBe(false);
    });

    it("writes nothing to the history when the value is the saved one", () => {
        const f = form({ journal: 1 });
        let writes = 0;
        f.savedData.subscribe(() => (writes += 1));
        persistValue(f, { journal: 1 });
        expect(writes).toBe(0);
        expect(f.value()).toEqual({ journal: 1 });
    });

    it("works on a form without dirty or savedData", () => {
        const f = { value: ko.observable(null) };
        persistValue(f, { a: 1 });
        expect(f.value()).toEqual({ a: 1 });
    });
});

describe("createSerial", () => {
    it("starts a job only once the earlier ones have settled", async () => {
        const serial = createSerial();
        const log = [];
        let release;
        const first = serial.run(
            () =>
                new Promise((resolve) => {
                    log.push("first start");
                    release = () => {
                        log.push("first end");
                        resolve("one");
                    };
                }),
        );
        const second = serial.run(async () => {
            log.push("second");
            return "two";
        });
        await Promise.resolve();
        expect(log).toEqual(["first start"]);
        release();
        expect([await first, await second]).toEqual(["one", "two"]);
        expect(log).toEqual(["first start", "first end", "second"]);
    });

    it("keeps going after a job that threw, and rejects only that job", async () => {
        const serial = createSerial();
        const failing = serial.run(async () => {
            throw new Error("boom");
        });
        const next = serial.run(async () => "after");
        await expect(failing).rejects.toThrow("boom");
        expect(await next).toBe("after");
    });
});
