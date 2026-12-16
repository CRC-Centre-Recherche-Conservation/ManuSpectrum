/**
 * State that outlives a step's component. Arches destroys the component of a
 * step while `form.save` runs and builds a new one that talks to the same
 * `form` (the persistent `WorkflowComponentAbstract`): what a step must hand
 * to its next instance is kept on the form, under a key of the project's own.
 *
 * Returns `form[key]`, created by `make()` the first time; without a form
 * (a component rendered on its own) a new value each time.
 */
export const heldOn = (form, key, make) => {
    if (!form) return make();
    if (form[key] === undefined) form[key] = make();
    return form[key];
};

const drops = new WeakMap();

/**
 * `{ owner }` of *form*: the step instance that began the last drop. A step
 * that was left reports the late files of its drop only while it is still the
 * owner. Kept here, not on Arches' form object.
 */
export const dropOwnership = (form) => {
    if (!form) return { owner: null };
    if (!drops.has(form)) drops.set(form, { owner: null });
    return drops.get(form);
};

const saves = new WeakMap();

/**
 * Marks *form* as saving until the returned function is called. A component
 * Arches rebuilds during the save asks `isSaving(form)`; the mark lives here,
 * not on Arches' form object.
 */
export const beginSave = (form) => {
    if (!form) return () => {};
    saves.set(form, (saves.get(form) || 0) + 1);
    let ended = false;
    return () => {
        if (ended) return;
        ended = true;
        const left = saves.get(form) - 1;
        if (left > 0) saves.set(form, left);
        else saves.delete(form);
    };
};

/** Whether a save of *form* is running. */
export const isSaving = (form) => Boolean(form) && saves.has(form);

/** Runs *job* with *form* marked as saving, whatever way it ends. */
export const whileSaving = async (form, job) => {
    const end = beginSave(form);
    try {
        return await job();
    } finally {
        end();
    }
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

/**
 * View model of a markup-only component: the host's model (`params.model`)
 * without its `dispose`, since Knockout disposes the view model of a component
 * it unmounts and the model belongs to the host.
 */
export const hostedModel = (params) =>
    Object.create(params.model, { dispose: { value: undefined } });
