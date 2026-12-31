/**
 * The workflows this page opened new, by id. A lab workflow plugin records its
 * id when the address named no workflow as the plugin was built (Arches writes
 * `workflow-id` into the address right after, so it tells nothing later).
 * Page memory only, never storage.
 */
const opened = new Set();

export const markNew = (id) => {
    if (id) opened.add(String(id));
};

export const isNew = (id) => Boolean(id) && opened.has(String(id));

export const forget = (id) => opened.delete(String(id));
