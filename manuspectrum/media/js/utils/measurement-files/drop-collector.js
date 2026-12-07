import { entryOfDropped } from "./upload";

/** Without any answer from the browser for this long, a read is given up. */
export const SILENCE_MS = 30000;

/**
 * Collects the files of a drop read by a Dropzone 5.7.0 instance, which never
 * uploads them: the caller creates it with `autoProcessQueue: false` and
 * `autoQueue: false`, and passes `attach` as its `init`.
 *
 * Dropzone has no event for the end of a folder read. Everything it still has
 * to ask the browser is known at the end of `drop()` (its `addedfiles` event,
 * emitted after the synchronous part of `_addFilesFromItems`), if every call
 * of `_addFilesFromDirectory` is watched: `attach` wraps that instance method,
 * which is also the one Dropzone calls for each sub-folder, so each
 * `readEntries` and each `file()` still pending is counted, an error callback
 * is added to both (Dropzone passes none to `file()` and only logs the one of
 * `readEntries`), and a name that could not be read is reported. The read is
 * over when the drop is over and nothing is pending: `onBatch` then gets all
 * its entries at once, after `onUnreadable` when some could not be read.
 *
 * A read the browser never answers is given up `silenceMs` after the last
 * activity: what was pending is reported as unreadable, what was read is
 * delivered, and a later answer is ignored. A drop made while another is read
 * joins its batch.
 *
 * Hooks: `onReading(bool)`, `onStart()` (first file of a drop, or the first
 * report of unreadable names when no file was read),
 * `onBatch(entries)`, `onUnreadable(names)`, `onDragging(bool)`.
 */
export const createDropCollector = ({
    onReading,
    onStart,
    onBatch,
    onUnreadable,
    onDragging,
    silenceMs = SILENCE_MS,
}) => {
    let zone = null;
    let refusing = false;
    let reading = false;
    let open = false;
    let started = false;
    let epoch = 0;
    let nextKey = 0;
    let pending = new Map();
    let entries = [];
    let unreadable = [];
    let timer = null;

    const finish = () => {
        clearTimeout(timer);
        timer = null;
        const batch = entries;
        const bad = unreadable;
        const began = started;
        entries = [];
        unreadable = [];
        pending = new Map();
        open = false;
        started = false;
        reading = false;
        epoch += 1;
        if (zone) zone.files = [];
        if (bad.length) {
            if (!began) onStart();
            onUnreadable(bad);
        }
        if (batch.length) onBatch(batch);
        onReading(false);
    };

    const giveUp = () => {
        unreadable.push(...pending.values());
        finish();
    };

    const touch = () => {
        clearTimeout(timer);
        timer = reading ? setTimeout(giveUp, silenceMs) : null;
    };

    const settle = () => {
        if (reading && !open && pending.size === 0) finish();
        else touch();
    };

    const begin = () => {
        if (reading) return;
        reading = true;
        onReading(true);
        touch();
    };

    const track = (name) => {
        const key = nextKey;
        const mine = epoch;
        nextKey += 1;
        pending.set(key, name);
        return {
            live: () => mine === epoch,
            end: () => pending.delete(key),
            fail: () => {
                pending.delete(key);
                unreadable.push(name);
            },
        };
    };

    const watchedFile = (entry) => ({
        isFile: true,
        isDirectory: false,
        name: entry.name,
        file: (ok, fail) => {
            const job = track(entry.name);
            entry.file(
                (file) => {
                    if (!job.live()) return;
                    try {
                        ok(file);
                    } finally {
                        job.end();
                        settle();
                    }
                },
                (error) => {
                    if (!job.live()) return;
                    job.fail();
                    if (fail) fail(error);
                    settle();
                },
            );
        },
    });

    const watchedDirectory = (directory) => ({
        isFile: false,
        isDirectory: true,
        name: directory.name,
        createReader: () => {
            const reader = directory.createReader();
            return {
                readEntries: (ok, fail) => {
                    const job = track(directory.name);
                    reader.readEntries(
                        (found) => {
                            if (!job.live()) return;
                            try {
                                ok(
                                    found.map((entry) =>
                                        entry.isFile
                                            ? watchedFile(entry)
                                            : entry,
                                    ),
                                );
                            } finally {
                                job.end();
                                settle();
                            }
                        },
                        (error) => {
                            if (!job.live()) return;
                            job.fail();
                            if (fail) fail(error);
                            settle();
                        },
                    );
                },
            };
        },
    });

    const attach = (instance) => {
        const original = instance._addFilesFromDirectory;
        if (typeof original !== "function") {
            throw new Error(
                "Dropzone no longer has _addFilesFromDirectory: the drop collector must be rewritten.",
            );
        }
        zone = instance;
        instance._addFilesFromDirectory = function (directory, path) {
            return original.call(this, watchedDirectory(directory), path);
        };
        instance.on("drop", () => {
            onDragging(false);
            begin();
            open = true;
        });
        instance.on("addedfiles", () => {
            open = false;
            settle();
        });
        instance.on("addedfile", (file) => {
            begin();
            if (!started) {
                started = true;
                onStart();
            }
            entries.push(entryOfDropped(file));
            touch();
        });
        instance.on("dragenter", () => onDragging(true));
        instance.on("dragover", () => onDragging(true));
        instance.on("dragleave", () => onDragging(false));
        if (refusing) instance.disable();
    };

    /** Refuses new drops (Dropzone's `disable`); a read already begun goes on. */
    const setRefusing = (on) => {
        refusing = on;
        if (!zone) return;
        if (on) {
            onDragging(false);
            zone.disable();
        } else zone.enable();
    };

    return { attach, setRefusing, reading: () => reading };
};
