/**
 * The groups of the workflows page that are not « Manage Projects ». A plugin
 * belongs to the group that names its id, else to `projects`.
 */
export const WORKFLOW_GROUPS = [
    {
        key: "measurement",
        pluginids: [
            "aaf54d75-ec9c-48da-84d8-de3b2d13745a",
            "4063bed5-134e-4bec-89df-b3d65084d42b",
        ],
    },
];

/**
 * `{projects, <key>: …}`: each workflow in its group, the API order kept.
 * Every group of `groups` is present, empty when no workflow belongs to it.
 */
export const groupWorkflows = (workflows, groups = WORKFLOW_GROUPS) => {
    const grouped = { projects: [] };
    for (const group of groups) grouped[group.key] = [];
    for (const workflow of workflows) {
        const group = groups.find((g) =>
            g.pluginids.includes(workflow.pluginid),
        );
        grouped[group ? group.key : "projects"].push(workflow);
    }
    return grouped;
};
