import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocked = vi.hoisted(() => ({
    default: { activeLanguage: "en", translations: {} },
}));
vi.mock("arches", () => mocked);

import { ApiError } from "./api";
import { createWriteDriver } from "./write-driver";

let phase;
let busyFlag;
let log;
let store;
let driver;

const make = (overrides = {}) => {
    store = {
        runId: "r1",
        run: vi.fn(async () => ({ state: phase })),
        forgetRun: vi.fn(),
    };
    driver = createWriteDriver({
        store,
        current: () => phase,
        busy: (value) => {
            if (value === undefined) return busyFlag;
            busyFlag = value;
            return undefined;
        },
        applyRun: (run) => {
            log.push(["apply", run.state]);
            phase = run.state;
        },
        setError: (text, step) => log.push(["error", text, step ?? null]),
        hint: (error, now) => ({ text: `${error.reason}@${now}`, step: "x" }),
        fail: (error) => log.push(["fail", error.reason]),
        pollError: (text) => log.push(["poll", text]),
        accepted: (answer, restart) => {
            log.push(["accepted", answer.state, restart ?? null]);
            phase = answer.state;
        },
        ...overrides,
    });
};

const settle = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => {
    vi.useFakeTimers();
    phase = "review";
    busyFlag = false;
    log = [];
});
afterEach(() => {
    if (driver) driver.poller.stop();
    vi.useRealTimers();
});

describe("send", () => {
    it("calls the request with the run id, hands the answer on and sends nothing while one is pending", async () => {
        make();
        let release;
        const call = vi.fn(
            () =>
                new Promise(
                    (resolve) => (release = () => resolve({ state: "review" })),
                ),
        );
        const first = driver.send(call, { restart: "keep" });
        await settle();
        const second = driver.send(call, { restart: "keep" });
        await settle();
        expect(call).toHaveBeenCalledTimes(1);
        expect(call).toHaveBeenCalledWith("r1");
        expect(busyFlag).toBe(true);
        release();
        await first;
        await second;
        expect(busyFlag).toBe(false);
        expect(store.forgetRun).toHaveBeenCalledTimes(1);
        expect(log).toEqual([
            ["error", null, null],
            ["accepted", "review", "keep"],
        ]);
        expect(store.run).not.toHaveBeenCalled();
    });

    it("follows the run with its poller once it is writing", async () => {
        make();
        await driver.send(async () => ({ state: "writing" }));
        await settle();
        expect(store.run).toHaveBeenCalledWith({ fresh: true });
        expect(log).toContainEqual(["poll", null]);
    });

    it("shows the refusal after re-reading the run, and follows a run found writing", async () => {
        make();
        store.run = vi.fn(async () => ({ state: "writing" }));
        await driver.send(async () => {
            throw new ApiError(409, "busy");
        });
        await settle();
        expect(log.slice(0, 3)).toEqual([
            ["error", null, null],
            ["apply", "writing"],
            ["error", "busy@writing", "x"],
        ]);
        expect(busyFlag).toBe(false);
        expect(store.run).toHaveBeenCalledWith({ fresh: true });
        expect(store.run.mock.calls.length).toBeGreaterThan(1);
    });

    it("hands a run that is gone to `fail` without a hint, and shows a refusal even when the re-read fails", async () => {
        make();
        await driver.send(async () => {
            throw new ApiError(404, "gone");
        });
        expect(log).toEqual([
            ["error", null, null],
            ["fail", "gone"],
        ]);
        log = [];
        store.run = vi.fn(async () => {
            throw new ApiError(500, "boom");
        });
        await driver.send(async () => {
            throw new ApiError(409, "busy");
        });
        expect(log).toEqual([
            ["error", null, null],
            ["error", "busy@review", "x"],
        ]);
    });
});
