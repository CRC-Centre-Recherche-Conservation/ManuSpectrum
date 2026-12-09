import { t } from "../i18n";
import {
    coordinateGesture,
    placeable,
    refusalText,
    zoneGesture,
} from "./gestures";
import { boundsOf, framesOf, parseCoordinates } from "./place";

/** The width of the private preview laid on the page: the preview route's larger size. */
export const OVERLAY_WIDTH = 1024;
export const DEFAULT_OPACITY = 0.6;

const cellOf = (row, field) => (row && row.cells && row.cells[field]) || null;

/** The images of *row* the preview route can show: `[{id, name}]`, in the row's order. */
export const imagesOfRow = (row) =>
    ((row && row.files) || [])
        .filter((file) => file && file.nature === "image" && file.id)
        .map((file) => ({ id: file.id, name: file.name || "" }));

/** Whether « Place the map » is offered for *row*: an imaging row that can be placed and holds an image. */
export const mapOffered = (row) =>
    Boolean(row) &&
    row.kind === "imaging" &&
    placeable(row) &&
    imagesOfRow(row).length > 0;

/** The id of the image to lay: *choice* when it is one of the row's images, else the first, `null` without any. */
export const chosenImage = (row, choice) => {
    const images = imagesOfRow(row);
    if (!images.length) return null;
    return images.some((image) => image.id === choice) ? choice : images[0].id;
};

/** *value* as an opacity within 0..1, the default for anything that is not a number. */
export const clampOpacity = (value) => {
    const number = typeof value === "string" ? Number(value) : value;
    if (typeof number !== "number" || !Number.isFinite(number)) {
        return DEFAULT_OPACITY;
    }
    return Math.min(Math.max(number, 0), 1);
};

/**
 * What to lay on the page of *frame* for *row*: `{url, bounds}`, the chosen
 * image's private preview (*urlOf* is `api.imageUrl` of the run, the only
 * source) in the rectangle the row holds on this page (`place.boundsOf`).
 * `null` without a frame on this page, an image or a measured page.
 */
export const overlayOf = ({ row, frame, choice, urlOf }) => {
    const id = chosenImage(row, choice);
    if (!id || !frame) return null;
    const position = framesOf(
        cellOf(row, "position") && row.cells.position.value,
    )
        .filter((one) => one.shape === "rect")
        .find((one) => one.image === frame.image);
    const bounds = position && boundsOf(position, frame);
    return bounds ? { url: urlOf(id, OVERLAY_WIDTH), bounds } : null;
};

const NO_IMAGE = { refusal: "no_image" };

/**
 * A rectangle dragged between the Leaflet positions *a* and *b* as the frame
 * of *row* on the page shown: `zoneGesture` of a row that offers the map
 * (`{kind: "zone", items}` with one rectangle per page), `{refusal}` otherwise
 * (`no_image`, and those of the zone).
 */
export const frameGesture = (context) => {
    if (!context.row) return zoneGesture(context);
    return mapOffered(context.row) ? zoneGesture(context) : NO_IMAGE;
};

/**
 * A frame typed as `x y width height` in pixels of the served image, for the
 * keyboard: `coordinateGesture` of a row that offers the map; a point is
 * refused (`bad_coordinates`).
 */
export const frameCoordinateGesture = (context) => {
    if (!context.row) return coordinateGesture(context);
    if (!mapOffered(context.row)) return NO_IMAGE;
    const parsed = parseCoordinates(context.text);
    if (!parsed || parsed.w === undefined) {
        return { refusal: "bad_coordinates" };
    }
    return coordinateGesture(context);
};

/** The sentence for a refusal of the map tool, falling back to the gestures'. */
export const mapRefusalText = (code) =>
    code === "no_image"
        ? t("acMapNoImage", "This measurement has no image to lay on the page.")
        : refusalText(code);
