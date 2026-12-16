import arches from "arches";

import { createCaller } from "../measurement-files/api";

/**
 * The URL of a Document's IIIF v3 manifest (`arches.urls.iiif_manifest_v3`, a
 * function `templates/arches_urls.htm` publishes), below the language
 * boundary.
 */
export const manifestUrl = (documentId, source = arches.urls) => {
    const build = source && source.iiif_manifest_v3;
    if (typeof build !== "function") {
        throw new Error("arches.urls.iiif_manifest_v3 is missing");
    }
    return build(documentId);
};

const labelOf = (label, language) => {
    if (!label || typeof label !== "object") return "";
    const lists = [label[language], label.none];
    for (const [key, list] of Object.entries(label)) {
        if (key !== language && key !== "none") lists.push(list);
    }
    for (const list of lists) {
        const found = Array.isArray(list)
            ? list.find((value) => typeof value === "string" && value)
            : undefined;
        if (found) return found;
    }
    return "";
};

/**
 * The views of a IIIF v3 manifest, in order: `[{label, canvas}]`, `canvas`
 * being the canvas id. The label is a language map read in *language* (the
 * page's by default), else `none`, else the first value; empty without one.
 */
export const viewsOf = (manifest, language = arches.activeLanguage) => {
    const items =
        manifest && Array.isArray(manifest.items) ? manifest.items : [];
    return items
        .filter((item) => item && item.type === "Canvas" && item.id)
        .map((item) => ({
            label: labelOf(item.label, language),
            canvas: item.id,
        }));
};

/** What the document step says about the images: `{key: "views" | "none", count}`. */
export const imageLine = (views) => ({
    key: views.length > 0 ? "views" : "none",
    count: views.length,
});

/**
 * Reads the manifest at *url* and resolves to its views; `[]` for a 404 (no
 * canvas, or the Document unreadable). Any other failure is an `ApiError`.
 */
export const loadViews = async ({
    fetchImpl = (...args) => window.fetch(...args),
    url,
    language,
}) => {
    const call = createCaller({ fetchImpl });
    try {
        return viewsOf(await call(url), language);
    } catch (error) {
        if (error && error.reason === "gone") return [];
        throw error;
    }
};
