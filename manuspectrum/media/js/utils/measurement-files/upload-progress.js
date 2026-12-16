/**
 * Byte progress of a deposit: what the bar and its line say, from the sizes of
 * the packets and the part of the current one the browser has sent.
 */
import { tv } from "utils/i18n";

const KIB = 1024;
const MIB = KIB * KIB;
const GIB = MIB * KIB;

/** The packet in flight never counts whole before the server has answered. */
const IN_FLIGHT_MAX = 0.99;

/**
 * Bytes sent of `sizes` (file bytes of each packet): the `done` first packets
 * whole, plus `fraction` (0..1, from the request's upload events) of the next.
 */
export const byteProgress = (sizes, done, fraction = 0) => {
    const totalBytes = sizes.reduce((n, size) => n + size, 0);
    const finished = sizes.slice(0, done).reduce((n, size) => n + size, 0);
    const part = Math.min(Math.max(fraction, 0), IN_FLIGHT_MAX);
    const next = done < sizes.length ? sizes[done] : 0;
    return { sentBytes: Math.round(finished + next * part), totalBytes };
};

/** Whole percent sent; 100 only when every byte is sent. */
export const percentOf = (bytes) =>
    bytes && bytes.totalBytes
        ? Math.floor((bytes.sentBytes * 100) / bytes.totalBytes)
        : 0;

const number = (value) => {
    const rounded =
        value < 10 ? Math.round(value * 10) / 10 : Math.round(value);
    try {
        return rounded.toLocaleString(document.documentElement.lang || "en");
    } catch {
        return String(rounded);
    }
};

/** « 120 MB »: KB under 1 MB, GB from 1 GB; one decimal under 10. */
export const sizeText = (bytes) => {
    if (bytes >= GIB) {
        return tv("mfSizeGb", "{n} GB", { n: number(bytes / GIB) });
    }
    if (bytes >= MIB) {
        return tv("mfSizeMb", "{n} MB", { n: number(bytes / MIB) });
    }
    return tv("mfSizeKb", "{n} KB", { n: Math.ceil(bytes / KIB) });
};

/** « 1:05 », « 1:02:05 ». */
export const elapsedText = (ms) => {
    const total = Math.max(0, Math.floor(ms / 1000));
    const seconds = String(total % 60).padStart(2, "0");
    const minutes = Math.floor(total / 60) % 60;
    const hours = Math.floor(total / 3600);
    return hours
        ? `${hours}:${String(minutes).padStart(2, "0")}:${seconds}`
        : `${minutes}:${seconds}`;
};

/** « 120 MB / 640 MB · 19 % · 1:05 ». */
export const bytesLine = (bytes, elapsedMs) =>
    tv("mfBytesLine", "{sent} / {total} · {pct} % · {time}", {
        sent: sizeText(bytes.sentBytes),
        total: sizeText(bytes.totalBytes),
        pct: percentOf(bytes),
        time: elapsedText(elapsedMs),
    });

/**
 * What a screen reader hears: the start, each 25 % and the end; the same text
 * in between, so the live region stays silent.
 */
export const bytesAnnouncement = (bytes) => {
    if (!bytes || !bytes.totalBytes) return "";
    const percent = percentOf(bytes);
    return tv("mfSendAnnounce", "Sending: {pct} percent", {
        pct: percent >= 100 ? 100 : Math.floor(percent / 25) * 25,
    });
};
