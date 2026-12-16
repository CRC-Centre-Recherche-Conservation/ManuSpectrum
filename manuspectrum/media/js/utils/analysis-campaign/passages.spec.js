import { describe, expect, it, vi } from "vitest";

vi.mock("arches", () => ({
    default: { activeLanguage: "en", translations: {} },
}));

import {
    CAMPAIGN,
    INTERPRETATIONS,
    campaignLink,
    listed,
    workflowsOf,
} from "./passages";

const plugin = (slug) => `/en/plugins/${slug}`;

describe("workflowsOf", () => {
    it("reads the slugs of the fields answer, nothing when it holds none", () => {
        expect(workflowsOf({ workflows: [CAMPAIGN] })).toEqual([CAMPAIGN]);
        expect(workflowsOf({})).toEqual([]);
        expect(workflowsOf(null)).toEqual([]);
        expect(workflowsOf({ workflows: "x" })).toEqual([]);
    });
});

describe("listed", () => {
    it("is true only for a slug the server listed", () => {
        expect(listed([CAMPAIGN], CAMPAIGN)).toBe(true);
        expect(listed([CAMPAIGN], INTERPRETATIONS)).toBe(false);
        expect(listed(undefined, CAMPAIGN)).toBe(false);
    });
});

describe("campaignLink", () => {
    it("points the campaign at the document when the plugin is listed", () => {
        expect(
            campaignLink("d 1", { plugin, workflows: [CAMPAIGN] }),
        ).toMatchObject({
            key: "campaign",
            href: "/en/plugins/analysis-campaign-workflow?document=d%201",
            external: false,
        });
    });

    it("is null when the plugin is not listed, the list unknown or no document", () => {
        expect(campaignLink("d1", { plugin, workflows: [] })).toBeNull();
        expect(campaignLink("d1", { plugin })).toBeNull();
        expect(
            campaignLink(null, { plugin, workflows: [CAMPAIGN] }),
        ).toBeNull();
    });
});
