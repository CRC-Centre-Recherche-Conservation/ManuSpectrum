import { describe, expect, it, vi } from "vitest";
import {
    KEYS,
    RUN_FRESH_MS,
    createRunStore,
    runStores,
    storeFor,
} from "utils/measurement-files/run-store";

const make = (runs = [{ state: "collecting" }]) => {
    let at = 0;
    const queue = [...runs];
    const api = {
        run: vi.fn(() =>
            Promise.resolve(queue.length > 1 ? queue.shift() : queue[0]),
        ),
    };
    const store = createRunStore({ api, runId: "r1", now: () => at });
    return { api, store, tick: (ms) => (at += ms) };
};

describe("run store", () => {
    it("memo asks once per key and shares the promise", async () => {
        const { store } = make();
        const load = vi.fn(() => Promise.resolve(7));
        const [a, b] = await Promise.all([
            store.memo("k", load),
            store.memo("k", load),
        ]);
        expect([a, b]).toEqual([7, 7]);
        expect(await store.memo("k", load)).toBe(7);
        expect(load).toHaveBeenCalledTimes(1);
    });

    it("a rejected load is forgotten", async () => {
        const { store } = make();
        const load = vi
            .fn()
            .mockRejectedValueOnce(new Error("x"))
            .mockResolvedValueOnce(1);
        await expect(store.memo("k", load)).rejects.toThrow("x");
        expect(await store.memo("k", load)).toBe(1);
        expect(load).toHaveBeenCalledTimes(2);
    });

    it("a load that throws synchronously is a rejection", async () => {
        const { store } = make();
        await expect(
            store.memo("k", () => {
                throw new Error("sync");
            }),
        ).rejects.toThrow("sync");
    });

    it("drop forgets every key with the prefix", async () => {
        const { store } = make();
        await store.memo("review:a", () => 1);
        await store.memo("review:b", () => 2);
        await store.memo("codes", () => 3);
        store.drop("review:");
        const load = vi.fn(() => 9);
        expect(await store.memo("review:a", load)).toBe(9);
        expect(await store.memo("codes", load)).toBe(3);
    });

    it("put sets a value without asking", async () => {
        const { store } = make();
        store.put(KEYS.last, { id: 1 });
        const load = vi.fn();
        expect(await store.memo(KEYS.last, load)).toEqual({ id: 1 });
        expect(load).not.toHaveBeenCalled();
    });

    it("run serves the cache for RUN_FRESH_MS and asks again after", async () => {
        const { api, store, tick } = make();
        await store.run();
        tick(RUN_FRESH_MS - 1);
        await store.run();
        expect(api.run).toHaveBeenCalledTimes(1);
        tick(2);
        await store.run();
        expect(api.run).toHaveBeenCalledTimes(2);
    });

    it("run({fresh: true}) always asks and refreshes the cache", async () => {
        const { api, store } = make([
            { state: "review", n: 1 },
            { state: "review", n: 2 },
        ]);
        await store.run();
        expect((await store.run({ fresh: true })).n).toBe(2);
        expect((await store.run()).n).toBe(2);
        expect(api.run).toHaveBeenCalledTimes(2);
    });

    it("forgetRun makes the next run ask again", async () => {
        const { api, store } = make();
        await store.run();
        store.forgetRun();
        await store.run();
        expect(api.run).toHaveBeenCalledTimes(2);
    });

    it("run dedupes concurrent calls", async () => {
        const { api, store } = make();
        const [a, b] = await Promise.all([store.run(), store.run()]);
        expect(a).toBe(b);
        expect(api.run).toHaveBeenCalledTimes(1);
    });

    it("run({fresh: true}) never joins a read sent before it", async () => {
        const { api, store } = make();
        const resolvers = [];
        api.run.mockImplementation(
            () => new Promise((resolve) => resolvers.push(resolve)),
        );
        const old = store.run();
        const fresh = store.run({ fresh: true });
        expect(api.run).toHaveBeenCalledTimes(2);
        expect(store.run()).not.toBe(old);
        resolvers[1]({ state: "preparing" });
        expect((await fresh).state).toBe("preparing");
        resolvers[0]({ state: "collecting" });
        expect((await old).state).toBe("preparing");
        expect((await store.run()).state).toBe("preparing");
    });

    it("an older answer never overwrites a run seeded after its request", async () => {
        const { api, store } = make();
        let resolve;
        api.run.mockImplementation(
            () => new Promise((done) => (resolve = done)),
        );
        const old = store.run();
        store.seed({ state: "preparing" });
        resolve({ state: "collecting" });
        await old;
        expect((await store.run()).state).toBe("preparing");
    });

    it("a seeded answer is numbered by the request it answers, not by its arrival", async () => {
        const { api, store } = make();
        const seq = store.reserve();
        const resolvers = [];
        api.run.mockImplementation(
            () => new Promise((resolve) => resolvers.push(resolve)),
        );
        const fresh = store.run({ fresh: true });
        resolvers[0]({ state: "preparing" });
        await fresh;
        store.seed({ state: "collecting" }, seq);
        expect((await store.run()).state).toBe("preparing");
    });

    it("forgetRun makes the next run start a new request, never joining one sent before", async () => {
        const { api, store } = make();
        const resolvers = [];
        api.run.mockImplementation(
            () => new Promise((resolve) => resolvers.push(resolve)),
        );
        const old = store.run();
        store.forgetRun();
        const next = store.run();
        expect(api.run).toHaveBeenCalledTimes(2);
        expect(next).not.toBe(old);
        resolvers[1]({ state: "preparing" });
        expect((await next).state).toBe("preparing");
        resolvers[0]({ state: "collecting" });
        await old;
        expect((await store.run()).state).toBe("preparing");
    });

    it("an answer landing after a forget is not cached", async () => {
        const { api, store } = make();
        let resolve;
        api.run.mockImplementation(
            () => new Promise((done) => (resolve = done)),
        );
        const old = store.run();
        store.forgetRun();
        resolve({ state: "collecting" });
        await old;
        api.run.mockResolvedValue({ state: "preparing" });
        expect((await store.run()).state).toBe("preparing");
    });

    it("an older answer landing while a newer request is in flight is not cached", async () => {
        const { api, store } = make();
        const resolvers = [];
        api.run.mockImplementation(
            () => new Promise((resolve) => resolvers.push(resolve)),
        );
        const old = store.run({ fresh: true });
        const newer = store.run({ fresh: true });
        resolvers[0]({ state: "collecting" });
        await old;
        const reader = store.run();
        expect(api.run).toHaveBeenCalledTimes(2);
        expect(reader).toBe(newer);
        resolvers[1]({ state: "preparing" });
        expect((await reader).state).toBe("preparing");
    });

    it("a failed run read is not cached", async () => {
        const { api, store } = make();
        api.run.mockRejectedValueOnce(new Error("down"));
        await expect(store.run()).rejects.toThrow("down");
        expect((await store.run()).state).toBe("collecting");
    });

    it("a new run state drops uploads, stored, status and review keys but not codes or limits", async () => {
        const { store } = make([{ state: "collecting" }, { state: "review" }]);
        await store.run();
        for (const key of [
            KEYS.uploads,
            KEYS.stored,
            KEYS.status("d", "p"),
            KEYS.causes,
            KEYS.codes,
            KEYS.limits,
        ]) {
            store.put(key, "old");
        }
        await store.run({ fresh: true });
        const load = vi.fn(() => "new");
        expect(await store.memo(KEYS.uploads, load)).toBe("new");
        expect(await store.memo(KEYS.stored, load)).toBe("new");
        expect(await store.memo(KEYS.status("d", "p"), load)).toBe("new");
        expect(await store.memo(KEYS.causes, load)).toBe("new");
        expect(await store.memo(KEYS.codes, load)).toBe("old");
        expect(await store.memo(KEYS.limits, load)).toBe("old");
    });

    it("the same state keeps every key and the first read drops nothing", async () => {
        const { store } = make();
        store.put(KEYS.uploads, "old");
        await store.run();
        await store.run({ fresh: true });
        expect(await store.memo(KEYS.uploads, () => "new")).toBe("old");
    });

    it("builds the keys of a status and a table", () => {
        expect(KEYS.status("d", null)).toBe("status:d|");
        expect(KEYS.table("q=1")).toBe("review:table:q=1");
    });
});

describe("run stores", () => {
    it("gives one store per run id and never shares one between two runs", () => {
        const stores = runStores({ run: vi.fn() });
        const a = stores("r1");
        expect(stores("r1")).toBe(a);
        const b = stores("r2");
        expect(b).not.toBe(a);
        a.put("k", 1);
        return expect(b.memo("k", () => 2)).resolves.toBe(2);
    });

    it("storeFor takes the workflow's store, else builds a private one", () => {
        const shared = { runId: "r1" };
        expect(storeFor({ runStore: () => shared }, "r1", vi.fn())).toBe(
            shared,
        );
        const makeApi = vi.fn(() => ({ run: vi.fn() }));
        const own = storeFor({}, "r1", makeApi);
        expect(makeApi).toHaveBeenCalledTimes(1);
        expect(own.runId).toBe("r1");
    });
});

describe("run store second client", () => {
    it("exposes the measurement keys by default and the keys it was given", () => {
        const api = { run: vi.fn() };
        expect(createRunStore({ api, runId: "r" }).keys).toBe(KEYS);
        const keys = { rows: "rows" };
        expect(createRunStore({ api, runId: "r", keys }).keys).toBe(keys);
    });

    it("drops the prefixes of resetOn on a new state, the measurement ones by default", async () => {
        const run = async (resetOn) => {
            const queue = [{ state: "a" }, { state: "b" }];
            const api = { run: vi.fn(() => Promise.resolve(queue.shift())) };
            const store = createRunStore({
                api,
                runId: "r",
                now: () => 0,
                ...(resetOn ? { resetOn } : {}),
            });
            await store.run();
            store.put("uploads", 1);
            store.put("rows:x", 2);
            await store.run({ fresh: true });
            return [
                await store.memo("uploads", () => "reloaded"),
                await store.memo("rows:x", () => "reloaded"),
            ];
        };
        expect(await run()).toEqual(["reloaded", 2]);
        expect(await run(["rows:"])).toEqual([1, "reloaded"]);
    });
});
