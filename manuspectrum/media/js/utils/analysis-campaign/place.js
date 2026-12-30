const INFO = "/info.json";

const finite = (value) => typeof value === "number" && Number.isFinite(value);
const positive = (value) => finite(value) && value > 0;
const clampTo = (value, max) => Math.min(Math.max(value, 0), max);

/**
 * The frame of a leaflet-iiif tile layer once its `info.json` answered:
 * `{image, width, height, zoom}`, `image` the image service (the layer's info
 * URL without `/info.json`), `width` and `height` the served size (`layer.x`,
 * `layer.y`) and `zoom` its `maxNativeZoom`. leaflet-iiif lays the image at
 * one Leaflet unit per `2^zoom` pixels. `null` until the layer is ready, so a
 * gesture is refused rather than measured in a frame that is not known yet.
 */
export const frameOf = (layer) => {
    const info = layer && layer._infoUrl;
    if (
        typeof info !== "string" ||
        !info.endsWith(INFO) ||
        info.length === INFO.length ||
        !positive(layer.x) ||
        !positive(layer.y) ||
        !Number.isInteger(layer.maxNativeZoom) ||
        layer.maxNativeZoom < 0
    ) {
        return null;
    }
    return {
        image: info.slice(0, -INFO.length),
        width: layer.x,
        height: layer.y,
        zoom: layer.maxNativeZoom,
    };
};

const unit = (frame) => 2 ** frame.zoom;

const single = (value) =>
    Boolean(value) &&
    typeof value === "object" &&
    !Array.isArray(value) &&
    value.shape !== "none";

/**
 * The positions a `position` cell value holds, as a list: `[value]` for a
 * point or a rectangle, its frames for `{frames: [...]}` (the rectangles of an
 * imaging row, one per page), `[]` for the decision « no position », for
 * nothing and for a value that is no object. The one reader of the two shapes (the twin of
 * the server's `placement.frames_of`).
 */
export const framesOf = (value) => {
    if (!value || typeof value !== "object") return [];
    if ("frames" in value) {
        return Array.isArray(value.frames)
            ? value.frames.filter(
                  (frame) => single(frame) && !("frames" in frame),
              )
            : [];
    }
    return single(value) ? [value] : [];
};

/**
 * The `position` value for the list *frames*: the lone frame as it is (a
 * plain point or rectangle), `{frames}` for two or more, `{shape: "none"}`
 * never (an empty list is `null`, which the server reads as no position).
 */
export const valueOf = (frames) => {
    if (!frames.length) return null;
    return frames.length === 1 ? frames[0] : { frames: [...frames] };
};

/** The `position` *value* holds plus *position*, added last. */
export const withFrame = (value, position) =>
    valueOf([...framesOf(value), position]);

/** The `position` *value* holds without its frame *index* (0-based). */
export const withoutFrame = (value, index) =>
    valueOf(framesOf(value).filter((_, at) => at !== index));

/** The `position` *value* holds with its frame *index* replaced by *position*; added last when *index* names none. */
export const movedFrame = (value, index, position) => {
    const frames = framesOf(value);
    if (!(index >= 0 && index < frames.length))
        return withFrame(value, position);
    return valueOf(
        frames.map((frame, at) => (at === index ? position : frame)),
    );
};

/** The `position` *value* holds reduced to its frame *index*. */
export const onlyFrame = (value, index) => {
    const frame = framesOf(value)[index];
    return frame ? frame : null;
};

/** The distinct images the frames of *value* sit on. */
export const imagesOf = (value) => [
    ...new Set(framesOf(value).map((frame) => frame.image)),
];

/**
 * The pixel of the served image under a Leaflet position, origin top left
 * (`x = lng * 2^zoom`, `y = -lat * 2^zoom`), or `null` outside the image.
 * With `clamp` a position outside is brought onto the nearest edge.
 */
export const pixelOf = (latlng, frame, { clamp = false } = {}) => {
    if (!frame || !latlng || !finite(latlng.lat) || !finite(latlng.lng)) {
        return null;
    }
    const x = latlng.lng * unit(frame);
    const y = 0 - latlng.lat * unit(frame);
    if (clamp) {
        return { x: clampTo(x, frame.width), y: clampTo(y, frame.height) };
    }
    if (x < 0 || x > frame.width || y < 0 || y > frame.height) return null;
    return { x, y };
};

const scales = (position, frame) => ({
    sx: positive(position.width) ? frame.width / position.width : 1,
    sy: positive(position.height) ? frame.height / position.height : 1,
});

/**
 * The Leaflet position of a stored point (the top left corner of a
 * rectangle). A position carrying its own `width` and `height` is scaled to
 * the served frame (a pixel of the annotated image lands on the same place
 * of the served one); one without is read in the served frame.
 */
export const latLngOf = (position, frame) => {
    if (!frame || !position || !finite(position.x) || !finite(position.y)) {
        return null;
    }
    const { sx, sy } = scales(position, frame);
    return {
        lat: 0 - (position.y * sy) / unit(frame),
        lng: (position.x * sx) / unit(frame),
    };
};

/** `[[south, west], [north, east]]` of a stored rectangle, by the arithmetic of `latLngOf`. */
export const boundsOf = (position, frame) => {
    if (!position || !finite(position.w) || !finite(position.h)) return null;
    const corner = latLngOf(position, frame);
    const far = latLngOf(
        { ...position, x: position.x + position.w, y: position.y + position.h },
        frame,
    );
    if (!corner || !far) return null;
    return [
        [far.lat, corner.lng],
        [corner.lat, far.lng],
    ];
};

/** The point sent to the server: the frame it was measured in and the pixel. `null` without a pixel. */
export const positionOf = (frame, pixel) => {
    if (!frame || !pixel || !finite(pixel.x) || !finite(pixel.y)) return null;
    return {
        image: frame.image,
        width: frame.width,
        height: frame.height,
        shape: "point",
        x: pixel.x,
        y: pixel.y,
    };
};

/**
 * The rectangle sent to the server from two corner pixels dragged in any
 * direction: normalised (`x`, `y` the top left, `w`, `h` positive) and clamped
 * to the image. `null` when it has no area: a click is not a zone.
 */
export const rectOf = (frame, a, b) => {
    if (!frame || !a || !b) return null;
    if (![a.x, a.y, b.x, b.y].every(finite)) return null;
    const x1 = clampTo(a.x, frame.width);
    const x2 = clampTo(b.x, frame.width);
    const y1 = clampTo(a.y, frame.height);
    const y2 = clampTo(b.y, frame.height);
    const w = Math.abs(x2 - x1);
    const h = Math.abs(y2 - y1);
    if (!(w > 0 && h > 0)) return null;
    return {
        image: frame.image,
        width: frame.width,
        height: frame.height,
        shape: "rect",
        x: Math.min(x1, x2),
        y: Math.min(y1, y2),
        w,
        h,
    };
};

/**
 * The id of the point nearest to *pixel* within *tolerance* (inclusive),
 * `null` when none. *positions* is `[{id, position}]`; only points of the
 * pixel's image count, each read in the pixel's frame when it carries its own
 * `width` and `height`. *pixel* is `{x, y}` with the `image`, `width` and
 * `height` of its frame (a `positionOf`).
 */
export const hitSpot = (positions, pixel, tolerance) => {
    if (
        !Array.isArray(positions) ||
        !pixel ||
        !finite(pixel.x) ||
        !finite(pixel.y) ||
        !finite(tolerance)
    ) {
        return null;
    }
    let best = null;
    let bestDistance = Infinity;
    for (const { id, position } of positions) {
        if (!position || position.shape !== "point") continue;
        if (!finite(position.x) || !finite(position.y)) continue;
        if (pixel.image && position.image && position.image !== pixel.image) {
            continue;
        }
        const sx =
            positive(position.width) && positive(pixel.width)
                ? pixel.width / position.width
                : 1;
        const sy =
            positive(position.height) && positive(pixel.height)
                ? pixel.height / position.height
                : 1;
        const distance = Math.hypot(
            position.x * sx - pixel.x,
            position.y * sy - pixel.y,
        );
        if (distance <= tolerance && distance < bestDistance) {
            best = id;
            bestDistance = distance;
        }
    }
    return best;
};

/**
 * What a person types for a place: `x y` or `x y w h`, separated by spaces,
 * commas or semicolons, pixels of the served image with a dot for decimals.
 * `{x, y}` or `{x, y, w, h}`; `null` for anything else (a missing, negative,
 * non-numeric or non-finite number, a zero size, a count other than 2 or 4).
 */
export const parseCoordinates = (text) => {
    if (typeof text !== "string") return null;
    const parts = text.trim().split(/[\s;,]+/);
    if (parts.length !== 2 && parts.length !== 4) return null;
    const numbers = parts.map((part) =>
        /^\d+(\.\d+)?$/.test(part) ? Number(part) : NaN,
    );
    if (!numbers.every(finite)) return null;
    const [x, y, w, h] = numbers;
    if (numbers.length === 2) return { x, y };
    return w > 0 && h > 0 ? { x, y, w, h } : null;
};
