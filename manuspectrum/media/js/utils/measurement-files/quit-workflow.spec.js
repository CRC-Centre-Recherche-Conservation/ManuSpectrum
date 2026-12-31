import { describe, expect, it, vi } from "vitest";

const captured = vi.hoisted(() => ({
    options: null,
    outcome: { leave: true },
}));
vi.mock("./delete-batch", () => ({
    deleteBatch: vi.fn(async (options) => {
        captured.options = options;
        return captured.outcome;
    }),
}));

import { quitSequence } from "./quit-workflow";

const setup = (outcome) => {
    captured.outcome = outcome;
    const calls = {
        alertOf: vi.fn(async () => true),
        loading: vi.fn(),
        leave: vi.fn(),
    };
    const run = (extra = {}) =>
        quitSequence({
            api: { name: "api" },
            runId: "r1",
            created: () => true,
            alertOf: calls.alertOf,
            loading: calls.loading,
            leave: calls.leave,
            showReport: vi.fn(async () => {}),
            ...extra,
        });
    return { calls, run };
};

describe("quitSequence", () => {
    it("hands the sequence its run, its read object and its confirmation", async () => {
        const { calls, run } = setup({ leave: true });
        const read = { run: () => {} };
        await run({ read });
        expect(captured.options.api).toEqual({ name: "api" });
        expect(captured.options.runId).toBe("r1");
        expect(captured.options.read).toBe(read);
        await captured.options.confirm("Sure?");
        expect(calls.alertOf).toHaveBeenCalledWith(
            "ep-alert-red",
            "Sure?",
            true,
        );
        captured.options.onWait("Waiting");
        expect(calls.loading).toHaveBeenCalledWith("Waiting");
    });

    it("closes the loading mask before it shows the report", async () => {
        const { calls, run } = setup({ leave: true });
        const showReport = vi.fn(async () => {});
        await run({ showReport });
        await captured.options.onReport(["a"]);
        expect(calls.loading).toHaveBeenCalledWith(false);
        expect(showReport).toHaveBeenCalledWith(calls.alertOf, ["a"]);
    });

    it("leaves once the history is gone, and says nothing", async () => {
        const { calls, run } = setup({ leave: true });
        await run();
        expect(calls.leave).toHaveBeenCalledTimes(1);
        expect(calls.loading).not.toHaveBeenCalled();
    });

    it("stays and tells why when the history is kept", async () => {
        const { calls, run } = setup({ leave: false, message: "Busy" });
        await run();
        expect(calls.leave).not.toHaveBeenCalled();
        expect(calls.loading).toHaveBeenCalledWith(false);
        expect(calls.alertOf).toHaveBeenCalledWith(
            "ep-alert-red",
            "Busy",
            false,
        );
    });

    it("stays without a word when the person declined", async () => {
        const { calls, run } = setup({ leave: false });
        await run();
        expect(calls.loading).toHaveBeenCalledWith(false);
        expect(calls.alertOf).not.toHaveBeenCalled();
    });
});
