/**
 * State that outlives a step's component. Arches destroys the component of a
 * step while `form.save` runs and builds a new one that talks to the same
 * `form` (the persistent `WorkflowComponentAbstract`): what a save leaves for
 * the user (the saved mark, a notice, an error) is kept on the form, under a
 * key of the project's own, so the instance that is live when the save ends
 * is the one that shows it.
 *
 * Returns `form[key]`, created by `make()` the first time; without a form
 * (a component rendered on its own) a new value each time.
 */
export const heldOn = (form, key, make) => {
    if (!form) return make();
    if (form[key] === undefined) form[key] = make();
    return form[key];
};

/**
 * Writes a step's value: `form.value`, and, when it differs from the saved
 * one, the workflow history and `form.savedData` (whose subscription posts the
 * history itself, once). `dirty` is cleared.
 */
export const persistValue = (form, value) => {
    const before = form.savedData ? form.savedData() : null;
    form.value(value);
    if (JSON.stringify(before) !== JSON.stringify(value) && form.savedData) {
        form.savedData(value);
    }
    if (form.dirty) form.dirty(false);
};

/**
 * Runs asynchronous jobs one after the other: `run(job)` starts *job* once
 * every earlier job has settled and resolves to its result. A job that throws
 * rejects its own promise only.
 */
export const createSerial = () => {
    let tail = Promise.resolve();
    return {
        run: (job) => {
            const result = tail.then(job);
            tail = result.catch(() => {});
            return result;
        },
    };
};
