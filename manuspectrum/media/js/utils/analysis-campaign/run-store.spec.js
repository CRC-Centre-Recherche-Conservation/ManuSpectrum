import { describe, expect, it } from "vitest";

import { CAMPAIGN_KEYS, CAMPAIGN_RESET_ON, campaignStores } from "./run-store";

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
