import { t, tv } from "../i18n";
import { plural } from "../measurement-files/messages";

/** The width of the thumbnail the files panel asks the preview route for. */
export const THUMBNAIL_WIDTH = 256;

/**
 * The address of the thumbnail of an image of the files panel, `""` for a
 * file that is no image or carries no id. *urlOf* is `api.imageUrl` of the
 * run: the preview route is the only source, never the staged original.
 */
export const thumbnailOf = (file, urlOf) =>
    file && file.nature === "image" && file.id
        ? urlOf(file.id, THUMBNAIL_WIDTH)
        : "";

/**
 * What an isolated image (`closeup` of `GET files`) is: the macro/micro view
 * of the measurement its name codes, or its own macro/micro analysis. Null
 * for any other file.
 */
export const closeupLine = (file) => {
    const closeup = file && file.closeup;
    if (!closeup) return null;
    if (closeup.mode === "attach") {
        return closeup.target
            ? tv(
                  "acCloseupAttached",
                  "Macro/micro view of the measurement {target}",
                  { target: closeup.target },
              )
            : t("acCloseupAttachedAny", "Macro/micro view of a measurement");
    }
    return t("acCloseupOwn", "Separate macro/micro analysis");
};

const REFUSED_CAUSES = ["closeup_format", "closeup_too_large"];

/**
 * The switch an isolated image offers while the run is in `review`: the mode
 * it is not in (`attach`, `own`). An image whose name codes no measurement
 * cannot be attached; one the micro-imaging card refuses (format or size,
 * set aside with that cause) offers nothing.
 */
export const closeupActions = (file, run) => {
    const closeup = file && file.closeup;
    if (!closeup || !file.id || !run || run.state !== "review") return [];
    if (file.cause && REFUSED_CAUSES.includes(file.cause.code)) return [];
    if (closeup.mode === "attach") return ["own"];
    return closeup.target ? ["attach"] : [];
};

/** How many frames the `position` cell of *row* holds: a list of frames, one single position, or none. */
export const frameCount = (row) => {
    const cell = row && row.cells && row.cells.position;
    const value = cell && cell.value;
    if (!value || typeof value !== "object") return 0;
    if (Array.isArray(value.frames)) return value.frames.length;
    return value.shape && value.shape !== "none" ? 1 : 0;
};

/**
 * The files cell of a row of the table: the count of its files, and for an
 * imaging row that holds images, « N images, M frames » (the frames only when
 * some).
 */
export const rowFilesText = (row) => {
    const files = (row && row.files) || [];
    const images = files.filter((file) => file.nature === "image").length;
    if (!row || row.kind !== "imaging" || images === 0) {
        return String(files.length);
    }
    const frames = frameCount(row);
    const text = plural(images, "acImagesCount", "{n} image", "{n} images");
    return frames > 0
        ? `${text}, ${plural(frames, "acFramesCount", "{n} frame", "{n} frames")}`
        : text;
};
