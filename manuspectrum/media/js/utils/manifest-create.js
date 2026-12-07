/**
 * Pure rules of the manifest widget's create panel and of its manifest list.
 * The widget (`views/components/widgets/manifest-widget.js`) binds them to
 * Knockout observables, jQuery and Dropzone.
 */

/** Page size of the manifest list: the `limit` sent to `iiifmanifest`. */
export const PAGE_SIZE = 20;

/**
 * Extensions `manifest_manager` accepts (Arches `acceptable_types`): the one
 * rule of the queue, of Dropzone's `acceptedFiles` and of the refusal notice.
 */
export const ACCEPTED_EXTENSIONS = ['.jpg', '.jpeg', '.tiff', '.tif', '.png'];

/** Dropzone's `acceptedFiles` value. */
export const acceptedFilesOption = ACCEPTED_EXTENSIONS.join(',');

/** True when the file name ends with an accepted extension, whatever its case. */
export const isAcceptedFile = (file) => {
    const name = String((file && file.name) || '').toLowerCase();
    return ACCEPTED_EXTENSIONS.some((extension) => name.endsWith(extension));
};

/**
 * select2 `ajax.data` for page N of the list: the core route takes an offset
 * (`start`) and a `limit`, and answers `more`.
 */
export const listParams = (params) => {
    const page = Math.max(1, Number(params.page) || 1);
    return {
        query: params.term,
        start: (page - 1) * PAGE_SIZE,
        limit: PAGE_SIZE,
    };
};

/** select2 `ajax.processResults`: the options of a page and whether another follows. */
export const listResults = (data) => ({
    results: ((data && data.results) || []).map((manifest) => ({
        id: manifest.url,
        text: manifest.label || manifest.url,
        manifest: { ...manifest, url: manifest.url },
    })),
    pagination: { more: Boolean(data && data.more) },
});

/** The select2 option of a manifest `manifest_manager` has just created. */
export const createdOption = (response, fallbackLabel) => ({
    id: response.url,
    text: response.label || fallbackLabel || response.url,
});

/**
 * The queue after adding dropped or selected files: files of an accepted
 * extension only, a file already queued (same name, size and date) once.
 */
export const queueFiles = (queue, added) => {
    const next = [...queue];
    Array.from(added).forEach((file) => {
        if (!isAcceptedFile(file)) return;
        const known = next.some(
            (queued) =>
                queued.name === file.name &&
                queued.size === file.size &&
                queued.lastModified === file.lastModified,
        );
        if (!known) next.push(file);
    });
    return next;
};

/** True when a manifest can be created: a non-blank title, one file, nothing in flight. */
export const canCreate = ({ title, files, busy }) =>
    !busy && String(title || '').trim() !== '' && files.length > 0;

/**
 * The `manifest_manager` POST body, or null when the panel may not post
 * (blank title, no file, a post already in flight). The title is trimmed and
 * never replaced by a default.
 */
export const buildCreateForm = ({
    title,
    description,
    files,
    transactionId,
    busy,
}) => {
    if (!canCreate({ title, files, busy })) return null;
    const form = new window.FormData();
    files.forEach((file) => form.append('files', file, file.name));
    form.append('manifest_title', title.trim());
    form.append('manifest_description', description || '');
    form.append('operation', 'create');
    form.append('transaction_id', transactionId);
    return form;
};
