import { describe, expect, it, vi } from "vitest";

import {
    CAMPAIGN_KEYS,
    CAMPAIGN_RESET_ON,
    FILES_PREFIX,
    campaignStoreFor,
    campaignStores,
} from "./run-store";

const keyStrings = () =>
    Object.values(CAMPAIGN_KEYS).map((key) =>
        typeof key === "function" ? key("a", "b") : key,
    );

const resets = (key) => CAMPAIGN_RESET_ON.some((p) => key.startsWith(p));

describe("CAMPAIGN_KEYS", () => {
    it("names every memo once", () => {
        const keys = keyStrings();
        expect(new Set(keys).size).toBe(keys.length);
    });

    it("makes the keys of a document or a query carry their arguments", () => {
        expect(CAMPAIGN_KEYS.status("d1", "p1")).not.toBe(
            CAMPAIGN_KEYS.status("d1", "p2"),
        );
        expect(CAMPAIGN_KEYS.rows("q1")).not.toBe(CAMPAIGN_KEYS.rows("q2"));
        expect(CAMPAIGN_KEYS.files("r1", 1)).not.toBe(
            CAMPAIGN_KEYS.files("r1", 2),
        );
    });

    it("keys each list of files and each page apart under one prefix", () => {
        expect(CAMPAIGN_KEYS.files("aside", 2)).toBe("files:aside:2");
        expect(CAMPAIGN_KEYS.files("all", 1)).not.toBe(
            CAMPAIGN_KEYS.files("unplaced", 1),
        );
        expect(CAMPAIGN_KEYS.files("all", "all")).not.toBe(
            CAMPAIGN_KEYS.files("all", 1),
        );
        expect(CAMPAIGN_KEYS.files("aside", 2).startsWith(FILES_PREFIX)).toBe(
            true,
        );
    });

    it("drops what a new run state changes and keeps what it does not", () => {
        for (const name of [
            "uploads",
            "stored",
            "toDecide",
            "tables",
            "targets",
            "plan",
            "report",
        ]) {
            expect(resets(CAMPAIGN_KEYS[name])).toBe(true);
        }
        expect(resets(CAMPAIGN_KEYS.status("d", "p"))).toBe(true);
        expect(resets(CAMPAIGN_KEYS.rows("q"))).toBe(true);
        expect(resets(CAMPAIGN_KEYS.files("r", 1))).toBe(true);
        for (const name of [
            "limits",
            "codes",
            "fields",
            "techniques",
            "settings",
        ]) {
            expect(resets(CAMPAIGN_KEYS[name])).toBe(false);
        }
        expect(resets(CAMPAIGN_KEYS.manifest("d"))).toBe(false);
        expect(resets(CAMPAIGN_KEYS.pages("d"))).toBe(false);
    });

    it("keys the pages of each Document apart from its manifest", () => {
        expect(CAMPAIGN_KEYS.pages("d1")).not.toBe(CAMPAIGN_KEYS.pages("d2"));
        expect(CAMPAIGN_KEYS.pages("d1")).not.toBe(
            CAMPAIGN_KEYS.manifest("d1"),
        );
    });
});

const RUN_READS = [
    "uploads",
    "stored",
    "status",
    "toDecide",
    "tables",
    "rows",
    "files",
    "plan",
    "report",
];
const STALE = {
    createRun: [...RUN_READS, "targets"],
    setOptions: RUN_READS,
    uploadFiles: RUN_READS,
    prepare: RUN_READS,
    decideFiles: RUN_READS,
    addRow: RUN_READS,
    setCell: RUN_READS,
    setCells: RUN_READS,
    deleteRow: RUN_READS,
    place: RUN_READS,
    attachManifest: ["manifest", "pages"],
    decide: [...RUN_READS, "settings"],
    write: [...RUN_READS, "targets"],
    retry: [...RUN_READS, "targets"],
    undo: [...RUN_READS, "targets"],
    stop: [...RUN_READS, "targets"],
    publish: RUN_READS,
    saveCode: [...RUN_READS, "codes"],
    deleteCode: [...RUN_READS, "codes"],
    forgetSetting: ["settings"],
    forgetWorkflow: [...RUN_READS, "targets"],
};
const MEMOS = {
    limits: CAMPAIGN_KEYS.limits,
    codes: CAMPAIGN_KEYS.codes,
    fields: CAMPAIGN_KEYS.fields,
    techniques: CAMPAIGN_KEYS.techniques,
    settings: CAMPAIGN_KEYS.settings,
    manifest: CAMPAIGN_KEYS.manifest("d1"),
    pages: CAMPAIGN_KEYS.pages("d1"),
    uploads: CAMPAIGN_KEYS.uploads,
    stored: CAMPAIGN_KEYS.stored,
    status: CAMPAIGN_KEYS.status("d1", "p1"),
    toDecide: CAMPAIGN_KEYS.toDecide,
    tables: CAMPAIGN_KEYS.tables,
    targets: CAMPAIGN_KEYS.targets,
    rows: CAMPAIGN_KEYS.rows("all"),
    files: CAMPAIGN_KEYS.files("all", 1),
    plan: CAMPAIGN_KEYS.plan,
    report: CAMPAIGN_KEYS.report,
};

const droppedBy = async (method, { fails = false } = {}) => {
    const api = Object.fromEntries(
        Object.keys(STALE).map((name) => [
            name,
            vi.fn(async () => {
                if (fails) throw new Error("refused");
                return { ok: true };
            }),
        ]),
    );
    api.run = async () => ({ state: "review" });
    const store = campaignStores(api)("r1");
    for (const [name, key] of Object.entries(MEMOS)) {
        await store.memo(key, () => name);
    }
    try {
        await store.api[method]("r1", "x");
    } catch {
        /* the refusal is the case */
    }
    const dropped = [];
    for (const [name, key] of Object.entries(MEMOS)) {
        let loaded = false;
        await store.memo(key, () => {
            loaded = true;
            return name;
        });
        if (loaded) dropped.push(name);
    }
    return { dropped, api, store };
};

describe("the memo a write leaves stale", () => {
    for (const [method, stale] of Object.entries(STALE)) {
        it(`${method} drops ${stale.join(", ")} and nothing else`, async () => {
            const { dropped, api } = await droppedBy(method);
            expect(dropped.sort()).toEqual([...stale].sort());
            expect(api[method]).toHaveBeenCalledWith("r1", "x");
        });
    }

    it("drops them when the write is refused as well", async () => {
        const { dropped } = await droppedBy("setCell", { fails: true });
        expect(dropped.sort()).toEqual([...STALE.setCell].sort());
    });

    for (const method of Object.keys(STALE)) {
        it(`${method} ${method === "forgetSetting" ? "keeps" : "forgets"} the run it cached`, async () => {
            const run = vi.fn(async () => ({ state: "review" }));
            const api = { run, [method]: async () => ({ ok: true }) };
            const store = campaignStores(api)("r1");
            await store.run();
            await store.api[method]("r1", "x");
            await store.run();
            expect(run).toHaveBeenCalledTimes(
                method === "forgetSetting" ? 1 : 2,
            );
        });
    }

    it("forgets the run when the write is refused as well", async () => {
        const run = vi.fn(async () => ({ state: "review" }));
        const api = {
            run,
            setCell: async () => {
                throw new Error("refused");
            },
        };
        const store = campaignStores(api)("r1");
        await store.run();
        await store.api.setCell("r1").catch(() => {});
        await store.run();
        expect(run).toHaveBeenCalledTimes(2);
    });

    it("hands the answer of the write to the caller", async () => {
        const { store } = await droppedBy("addRow");
        expect(await store.api.addRow("r1")).toEqual({ ok: true });
    });

    it("leaves a read untouched", async () => {
        const api = { run: async () => ({ state: "review" }), rows: vi.fn() };
        const store = campaignStores(api)("r1");
        store.api.rows("r1");
        expect(api.rows).toHaveBeenCalledWith("r1");
    });

    it("keeps one drop table per run", async () => {
        const stores = campaignStores({
            run: async () => ({ state: "review" }),
            addRow: async () => ({}),
        });
        const [one, two] = [stores("r1"), stores("r2")];
        await two.memo(CAMPAIGN_KEYS.plan, () => 1);
        await one.api.addRow("r1");
        let loaded = false;
        await two.memo(CAMPAIGN_KEYS.plan, () => (loaded = true));
        expect(loaded).toBe(false);
    });
});

describe("campaignStores", () => {
    it("serves one store per run id that reads the campaign's table", () => {
        const stores = campaignStores({
            run: async () => ({ state: "review" }),
        });
        const store = stores("r1");
        expect(stores("r1")).toBe(store);
        expect(stores("r2")).not.toBe(store);
        expect(store.keys).toBe(CAMPAIGN_KEYS);
    });

    it("forgets the keys of the reset list when the state changes", async () => {
        let state = "review";
        const store = campaignStores({ run: async () => ({ state }) })("r1");
        await store.run();
        let loads = 0;
        const load = () => ++loads;
        await store.memo(CAMPAIGN_KEYS.plan, load);
        await store.memo(CAMPAIGN_KEYS.fields, load);
        state = "writing";
        await store.run({ fresh: true });
        await store.memo(CAMPAIGN_KEYS.plan, load);
        await store.memo(CAMPAIGN_KEYS.fields, load);
        expect(loads).toBe(3);
    });
});

describe("campaignStoreFor", () => {
    it("takes the page's store when the step is given one", () => {
        const store = { id: "page" };
        const runStore = vi.fn(() => store);
        const makeApi = vi.fn();
        expect(campaignStoreFor({ runStore }, "r1", makeApi)).toBe(store);
        expect(runStore).toHaveBeenCalledWith("r1");
        expect(makeApi).not.toHaveBeenCalled();
    });

    it("builds a store on the campaign's keys for a step on its own", () => {
        const api = { run: async () => ({ state: "review" }) };
        const store = campaignStoreFor({}, "r1", () => api);
        expect(store.keys).toBe(CAMPAIGN_KEYS);
        expect(store.runId).toBe("r1");
    });
});
