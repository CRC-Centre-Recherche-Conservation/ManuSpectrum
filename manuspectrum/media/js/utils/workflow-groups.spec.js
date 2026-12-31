import { describe, expect, it } from "vitest";

import { WORKFLOW_GROUPS, groupWorkflows } from "./workflow-groups";

const MEASUREMENT = "aaf54d75-ec9c-48da-84d8-de3b2d13745a";
const CAMPAIGN = "4063bed5-134e-4bec-89df-b3d65084d42b";
const plugin = (pluginid, slug = pluginid) => ({ pluginid, slug });

describe("groupWorkflows", () => {
    it("names the measurement group by the fixed plugin ids of both lab workflows", () => {
        expect(WORKFLOW_GROUPS).toEqual([
            { key: "measurement", pluginids: [MEASUREMENT, CAMPAIGN] },
        ]);
    });

    it("puts the analysis campaign next to the measurement files", () => {
        const campaign = plugin(CAMPAIGN);
        const measurement = plugin(MEASUREMENT);
        expect(groupWorkflows([campaign, plugin("a"), measurement])).toEqual({
            projects: [plugin("a")],
            measurement: [campaign, measurement],
        });
    });

    it("puts the measurement plugin in its group and the others in projects", () => {
        const create = plugin("create");
        const biblissima = plugin("biblissima");
        const measurement = plugin(MEASUREMENT);
        expect(groupWorkflows([create, measurement, biblissima])).toEqual({
            projects: [create, biblissima],
            measurement: [measurement],
        });
    });

    it("keeps the API order inside each group", () => {
        const a = plugin("a");
        const b = plugin("b");
        const m = plugin(MEASUREMENT);
        const groups = groupWorkflows([b, m, a]);
        expect(groups.projects).toEqual([b, a]);
    });

    it("gives an empty group when no plugin belongs to it", () => {
        expect(groupWorkflows([plugin("a")]).measurement).toEqual([]);
        expect(groupWorkflows([])).toEqual({ projects: [], measurement: [] });
    });

    it("takes the groups it is given", () => {
        const a = plugin("a");
        const b = plugin("b");
        expect(
            groupWorkflows([a, b], [{ key: "later", pluginids: ["b"] }]),
        ).toEqual({ projects: [a], later: [b] });
    });
});
