/**
 * Whether « Vérifier » is in its single-scroll layout. Mirrors the container
 * query on `mf-review` in `_measurement-files-workflow.scss` ("Too small for
 * three regions"): change both together. A frame with no size yet (not laid
 * out) counts as wide.
 */
export const isSingleScroll = (width, height) =>
    width > 0 &&
    height > 0 &&
    (width < 760 || (width < 1024 && height < 460) || height < 320);

/** Reads the size of the element with id *frameId* and applies `isSingleScroll`. */
export const frameIsSingleScroll = (frameId, doc = document) => {
    const frame = doc.getElementById(frameId);
    return frame
        ? isSingleScroll(frame.clientWidth, frame.clientHeight)
        : false;
};
