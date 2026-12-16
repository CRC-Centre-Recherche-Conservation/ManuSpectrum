/**
 * Moves *workflow* (Arches' `viewmodels/workflow`, which owns the `steps`
 * observable array and the `activeStep` observable) to its step called
 * `name`, as a click on its tab does. Returns false when it has none.
 */
export const goToStep = (workflow, name) => {
    const target = workflow
        .steps()
        .find(
            (step) =>
                (typeof step.name === "function" ? step.name() : step.name) ===
                name,
        );
    if (!target) return false;
    workflow.activeStep(target);
    return true;
};

/**
 * The name of the workflow step of a step key such as `review` or `run`, under
 * the workflow's prefix (`mf`: measurement files).
 */
export const stepNameOf = (key, prefix = "mf") => `${prefix}-${key}`;
