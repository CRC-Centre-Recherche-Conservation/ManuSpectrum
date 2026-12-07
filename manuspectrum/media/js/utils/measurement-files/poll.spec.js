import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createPoller, createRunPoller } from "./poll";

const fail = (reason) =>
    Object.assign(new Error(reason), { reason, status: 0 });

const fakeDoc = () => {
    const listeners = {};
    return {
        hidden: false,
        listeners,
        addEventListener: vi.fn((name, fn) => {
            listeners[name] = fn;
        }),
        removeEventListener: vi.fn((name) => {
            delete listeners[name];
        }),
    };
};

describe("createPoller", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it("ticks at 0, 2000 and 4000 ms", async () => {
        const tick = vi.fn(async () => ({}));
        const poller = createPoller({
            tick,
            onUpdate() {},
            onError() {},
            doc: fakeDoc(),
        });
        poller.start();
        await vi.advanceTimersByTimeAsync(0);
        expect(tick).toHaveBeenCalledTimes(1);
        await vi.advanceTimersByTimeAsync(1999);
        expect(tick).toHaveBeenCalledTimes(1);
        await vi.advanceTimersByTimeAsync(1);
        expect(tick).toHaveBeenCalledTimes(2);
        await vi.advanceTimersByTimeAsync(2000);
        expect(tick).toHaveBeenCalledTimes(3);
        poller.stop();
    });

    it("starts no tick before the previous one resolves", async () => {
        let release;
        const tick = vi.fn(
            () =>
                new Promise((resolve) => {
                    release = resolve;
                }),
        );
        const poller = createPoller({
            tick,
            onUpdate() {},
            onError() {},
            doc: fakeDoc(),
        });
        poller.start();
        await vi.advanceTimersByTimeAsync(5000);
        expect(tick).toHaveBeenCalledTimes(1);
        release({});
        await vi.advanceTimersByTimeAsync(1999);
        expect(tick).toHaveBeenCalledTimes(1);
        await vi.advanceTimersByTimeAsync(1);
        expect(tick).toHaveBeenCalledTimes(2);
        poller.stop();
    });

    it("hands each result to onUpdate and stops when isDone", async () => {
        const onUpdate = vi.fn();
        const tick = vi.fn(async () => ({ state: tick.mock.calls.length }));
        const poller = createPoller({
            tick,
            onUpdate,
            onError() {},
            isDone: (result) => result.state === 2,
            doc: fakeDoc(),
        });
        poller.start();
        await vi.advanceTimersByTimeAsync(20000);
        expect(tick).toHaveBeenCalledTimes(2);
        expect(onUpdate).toHaveBeenLastCalledWith({ state: 2 });
    });

    it("backs off on errors up to the maximum, then resets on success", async () => {
        const outcomes = [];
        let failing = 5;
        const tick = vi.fn(async () => {
            outcomes.push(Date.now());
            if (failing-- > 0) throw fail("network");
            return {};
        });
        const onError = vi.fn();
        const poller = createPoller({
            tick,
            onUpdate() {},
            onError,
            doc: fakeDoc(),
        });
        poller.start();
        await vi.advanceTimersByTimeAsync(0);
        for (const wait of [4000, 8000, 16000, 30000, 30000, 2000]) {
            const before = tick.mock.calls.length;
            await vi.advanceTimersByTimeAsync(wait - 1);
            expect(tick.mock.calls.length).toBe(before);
            await vi.advanceTimersByTimeAsync(1);
            expect(tick.mock.calls.length).toBe(before + 1);
        }
        expect(onError).toHaveBeenCalledTimes(5);
        expect(onError.mock.calls[0][1]).toEqual({ fatal: false });
        poller.stop();
    });

    it.each(["gone", "forbidden"])("stops on a fatal %s", async (reason) => {
        const tick = vi.fn(async () => {
            throw fail(reason);
        });
        const onError = vi.fn();
        const poller = createPoller({
            tick,
            onUpdate() {},
            onError,
            doc: fakeDoc(),
        });
        poller.start();
        await vi.advanceTimersByTimeAsync(60000);
        expect(tick).toHaveBeenCalledTimes(1);
        expect(onError).toHaveBeenCalledTimes(1);
        expect(onError.mock.calls[0][1]).toEqual({ fatal: true });
    });

    it("waits while the page is hidden and ticks at once when it shows", async () => {
        const doc = fakeDoc();
        doc.hidden = true;
        const tick = vi.fn(async () => ({}));
        const poller = createPoller({ tick, onUpdate() {}, onError() {}, doc });
        poller.start();
        await vi.advanceTimersByTimeAsync(10000);
        expect(tick).not.toHaveBeenCalled();
        doc.hidden = false;
        doc.listeners.visibilitychange();
        await vi.advanceTimersByTimeAsync(0);
        expect(tick).toHaveBeenCalledTimes(1);
        poller.stop();
    });

    it("stops for good and removes its listener", async () => {
        const doc = fakeDoc();
        const tick = vi.fn(async () => ({}));
        const poller = createPoller({ tick, onUpdate() {}, onError() {}, doc });
        poller.start();
        await vi.advanceTimersByTimeAsync(0);
        poller.stop();
        await vi.advanceTimersByTimeAsync(10000);
        expect(tick).toHaveBeenCalledTimes(1);
        expect(doc.removeEventListener).toHaveBeenCalledWith(
            "visibilitychange",
            expect.any(Function),
        );
    });

    it("ignores a result that arrives after stop()", async () => {
        let release;
        const onUpdate = vi.fn();
        const poller = createPoller({
            tick: () => new Promise((r) => (release = r)),
            onUpdate,
            onError() {},
            doc: fakeDoc(),
        });
        poller.start();
        await vi.advanceTimersByTimeAsync(0);
        poller.stop();
        release({});
        await vi.advanceTimersByTimeAsync(10000);
        expect(onUpdate).not.toHaveBeenCalled();
    });
});

describe("createRunPoller", () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it("ticks a fresh run and stops on gone", async () => {
        const run = vi
            .fn()
            .mockResolvedValueOnce({ state: "preparing" })
            .mockRejectedValueOnce(fail("gone"));
        const seen = [];
        const gone = vi.fn();
        const onError = vi.fn();
        const poller = createRunPoller({
            store: { run },
            onUpdate: (r) => seen.push(r.state),
            onGone: gone,
            onError,
            isDone: () => false,
            doc: fakeDoc(),
        });
        poller.start();
        await vi.advanceTimersByTimeAsync(0);
        await vi.advanceTimersByTimeAsync(2000);
        expect(run).toHaveBeenCalledWith({ fresh: true });
        expect(seen).toEqual(["preparing"]);
        expect(gone).toHaveBeenCalledTimes(1);
        expect(onError).not.toHaveBeenCalled();
        await vi.advanceTimersByTimeAsync(60000);
        expect(run).toHaveBeenCalledTimes(2);
    });

    it("sends any other failure to onError and keeps polling", async () => {
        const run = vi
            .fn()
            .mockRejectedValueOnce(fail("network"))
            .mockResolvedValue({ state: "done" });
        const onError = vi.fn();
        const poller = createRunPoller({
            store: { run },
            onUpdate() {},
            onGone() {},
            onError,
            isDone: (r) => r.state === "done",
            doc: fakeDoc(),
        });
        poller.start();
        await vi.advanceTimersByTimeAsync(0);
        expect(onError).toHaveBeenCalledTimes(1);
        await vi.advanceTimersByTimeAsync(4000);
        expect(run).toHaveBeenCalledTimes(2);
        poller.stop();
    });
});
