/**
 * Drop zone, folder and ZIP pickers, the sending line, the refusals and the
 * limits line of a lab workflow's file step. `createDeposit` builds the state
 * and the handlers; the registered component `mf-deposit` only renders the
 * markup on a model its host passes in (`params.model`), and never disposes
 * it: the host owns the model.
 *
 * A drop is collected by Dropzone (through the `dropzone` binding, on one
 * wrapper that outlives the state blocks) and never uploaded by it:
 * `utils/measurement-files/drop-collector.js` says when the read of a drop is
 * over and gives its files at once. They join the files of the folder picker
 * in one held batch, sent when no read, send or save runs, the host is ready
 * and the limits are known. What can no longer be sent (run not collecting,
 * step left, limits missing) or could not be read is listed in `unsent`, which
 * lives on the form.
 */
import ko from "knockout";
import { t, tv } from "utils/i18n";
import {
    createUnloadGuard,
    isReadOnly,
    limitsLine,
    mergeRefusals,
    refusalSummary,
    sendLine,
    stepState,
    uploadPercent,
    wordRunFull,
    zipLine,
} from "utils/measurement-files/files-step";
import {
    errorText,
    plural,
    unreadableText,
} from "utils/measurement-files/messages";
import {
    bytesAnnouncement,
    bytesLine,
    percentOf,
} from "utils/measurement-files/upload-progress";
import { createDropCollector } from "utils/measurement-files/drop-collector";
import { dropOwnership, hostedModel } from "utils/measurement-files/step-state";
import {
    entriesFromInput,
    isZip,
    planChunks,
    sendChunks,
} from "utils/measurement-files/upload";
import "bindings/dropzone";
import depositTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-deposit.htm";

const UNSENT_SHOWN = 5;
const CLOCK_MS = 1000;

/**
 * @param {object} options
 * @param {object} options.api client with `uploadFiles`
 * @param {string} options.runId
 * @param {Function} options.phase the run's phase (`collecting`, `review`, …)
 * @param {Function} options.received number of files received so far
 * @param {object} options.busy host observable: true while the host works on the run
 * @param {object} options.error host observable holding the step's error text
 * @param {Function} options.onError(error) the host's way to show a failed send
 * @param {Function} options.onSent() after each send, to re-read the received files
 * @param {Function} options.onStopped(reason) when sending stops on a server reason
 * @param {object} [options.unsent] observable list of `{stopped, text, names}` kept by the host across mounts
 * @param {object} [options.form] Arches' form: who began the last drop is kept per form
 * @param {object} [options.ready] host observable: false until the host has loaded its run (default: true)
 * @param {Function} [options.fileBytes] `(entry) => bytes`, replaces the limits' `file_bytes`
 * @param {Function} [options.aloneBytes] `(entry) => bytes`, the limits' `alone_bytes`
 * @param {Function} [options.order] `(entries) => entries`, the order a batch is sent in (default: as collected)
 * @param {object} [options.runFullTexts] the wording of the run caps (default: the measurement files' `RUN_FULL_TEXTS`)
 *
 * Returns the members the markup binds (`state`, `locked`, `dragging`,
 * `collecting`, `progress`, `sending`, `refusals`, `refusalView`,
 * `refusedHead`, `partText`, `refusalsOpen`, `toggleRefusalNames`,
 * `refusalNamesId`, `unsent`, `unsentLines`, `zipText`, `limitsText`,
 * `folderInputId`, `zipInputId`, `dropOptions`, `pickFolder`, `pickZip`,
 * `onPicked`), plus `readOnly`, `announcement`, `readingText`, `sendText`,
 * `bytesText`, `bytesAnnouncement`, `uploadPercent`, `uploadNow` (the bar:
 * bytes sent, the files sent while the bytes are not known yet),
 * `send(entries)`, `setLimits(limits)` and
 * `dispose()`. The markup also reads `canRead`,
 * `ready` and `hasStored`, which the host adds to the model.
 */
export const createDeposit = ({
    api,
    runId,
    phase,
    received,
    busy,
    error,
    onError,
    onSent,
    onStopped,
    unsent = ko.observable(null),
    form,
    ready = ko.observable(true),
    fileBytes,
    aloneBytes,
    order = (entries) => entries,
    runFullTexts,
}) => {
    const self = {};
    const guard = createUnloadGuard(window);
    let limits = null;
    let disposed = false;

    self.unsent = unsent;
    self.dragging = ko.observable(false);
    self.collecting = ko.observable(false);
    self.sending = ko.observable(false);
    self.progress = ko.observable(null);
    const bytes = ko.observable(null);
    const clock = ko.observable(0);
    let startedAt = 0;
    let ticker = null;
    const stopClock = () => {
        if (ticker !== null) clearInterval(ticker);
        ticker = null;
    };
    self.refusals = ko.observableArray([]);
    self.refusalsOpen = ko.observable(false);
    self.zipText = ko.observable("");
    self.limitsText = ko.observable("");
    self.refusalNamesId = `mf-refusal-names-${runId}`;
    self.folderInputId = `mf-folder-input-${runId}`;
    self.zipInputId = `mf-zip-input-${runId}`;

    self.readOnly = ko.pureComputed(() => isReadOnly(phase()));
    const refusing = ko.pureComputed(
        () => self.sending() || busy() || self.readOnly(),
    );
    self.locked = ko.pureComputed(() => refusing() || self.collecting());
    self.state = ko.pureComputed(() =>
        stepState({
            phase: phase(),
            sending: self.sending(),
            received: received(),
        }),
    );
    self.refusalView = ko.pureComputed(() =>
        refusalSummary(wordRunFull(self.refusals(), limits, runFullTexts)),
    );
    self.refusedHead = ko.pureComputed(() =>
        plural(
            self.refusalView().total,
            "mfRefusedHead",
            "{n} file refused:",
            "{n} files refused:",
        ),
    );
    self.readingText = t("mfReadingDropped", "Reading the dropped files…");
    self.announcement = ko.pureComputed(() =>
        self.collecting() && !self.sending() ? self.readingText : "",
    );
    self.bytesAnnouncement = ko.pureComputed(() => bytesAnnouncement(bytes()));
    self.bytesText = ko.pureComputed(() =>
        bytes() ? bytesLine(bytes(), Math.max(0, clock() - startedAt)) : "",
    );
    self.sendText = ko.pureComputed(() =>
        self.progress() ? sendLine(self.progress()) : "",
    );
    self.unsentLines = ko.pureComputed(() =>
        (self.unsent() || []).map(({ stopped, text, names }) => {
            const rest = names.length - UNSENT_SHOWN;
            return {
                stopped,
                text,
                names:
                    names.slice(0, UNSENT_SHOWN).join(", ") +
                    (rest > 0
                        ? ` ${tv("mfAndMore", "and {n} more", { n: rest })}`
                        : ""),
            };
        }),
    );
    self.uploadNow = ko.pureComputed(() =>
        bytes()
            ? percentOf(bytes())
            : parseInt(uploadPercent(self.progress()), 10),
    );
    self.uploadPercent = ko.pureComputed(() => `${self.uploadNow()}%`);
    self.partText = (part) => `${part.label} (${part.count})`;
    self.toggleRefusalNames = () => self.refusalsOpen(!self.refusalsOpen());

    self.setLimits = (known) => {
        limits = known;
        self.limitsText(limitsLine(known));
    };

    const planLimits = () => ({
        ...limits,
        ...(fileBytes ? { file_bytes: fileBytes } : {}),
        ...(aloneBytes ? { alone_bytes: aloneBytes } : {}),
    });

    /**
     * `unsent` is a list of parts `{ stopped, text, names }`, one per reason;
     * names of a reason already listed join its part.
     */
    const addUnsent = (text, names, stopped = false) => {
        const parts = self.unsent() || [];
        const same = parts.find(
            (p) => p.text === text && p.stopped === stopped,
        );
        self.unsent(
            same
                ? parts.map((p) =>
                      p === same ? { ...p, names: [...p.names, ...names] } : p,
                  )
                : [...parts, { stopped, text, names }],
        );
    };
    const notSent = (entries, reason, stopped = false) =>
        addUnsent(
            errorText(reason),
            entries.map((entry) => entry.file.name),
            stopped,
        );

    const sendEntries = async (entries) => {
        self.zipText("");
        self.progress({
            sentFiles: 0,
            totalFiles: entries.length,
            chunksDone: 0,
            chunks: 0,
        });
        startedAt = Date.now();
        clock(startedAt);
        bytes(null);
        ticker = setInterval(() => clock(Date.now()), CLOCK_MS);
        self.sending(true);
        try {
            const plan = planChunks(order(entries), planLimits());
            const refused = [...plan.refused];
            let extracted = 0;
            const chunks = plan.chunks;
            self.progress({
                sentFiles: 0,
                totalFiles: chunks.reduce((n, c) => n + c.length, 0),
                chunksDone: 0,
                chunks: chunks.length,
            });
            if (chunks.length) {
                const result = await sendChunks(api, runId, chunks, {
                    onProgress: (p) => self.progress(p),
                    onBytes: (b) => bytes(b),
                    shouldStop: () => disposed,
                });
                refused.push(...result.rejected);
                if (result.unreadable.length) {
                    addUnsent(unreadableText(), result.unreadable);
                }
                if (entries.length === 1 && isZip(entries[0])) {
                    extracted = result.accepted.length;
                }
                if (result.stopped) {
                    addUnsent(
                        errorText(result.stoppedError || result.stopped),
                        result.unsent,
                        true,
                    );
                    await onStopped(result.stopped);
                }
            }
            self.refusals(mergeRefusals(self.refusals(), refused));
            if (extracted) self.zipText(zipLine(extracted));
            await onSent();
        } catch (failure) {
            onError(failure);
        } finally {
            stopClock();
            bytes(null);
            self.progress(null);
            // Last: a batch held back starts its own send from here.
            self.sending(false);
        }
    };

    // The form keeps who began the last drop: a step that was left only
    // reports the late files of a drop nobody else has replaced.
    const drops = dropOwnership(form);
    const me = {};
    let held = [];

    /**
     * Sends the held batch once no read, send or save runs and the limits are
     * known (their ends call it again). `collecting` is released after
     * `sendEntries` has set `sending`, so the host is never ready in between.
     */
    const tryFlush = () => {
        if (disposed || !held.length) return undefined;
        if (collector.reading() || !ready()) return undefined;
        if (self.sending() || busy()) return undefined;
        const entries = held;
        held = [];
        if (self.readOnly()) {
            notSent(entries, "run_not_collecting");
            self.collecting(false);
            return undefined;
        }
        if (!limits) {
            error(errorText("network"));
            notSent(entries, "network");
            self.collecting(false);
            return undefined;
        }
        const sending = sendEntries(entries);
        self.collecting(false);
        return sending;
    };

    const receive = (entries) => {
        if (disposed) {
            if (drops.owner === me) notSent(entries, "step_left", true);
            return undefined;
        }
        held.push(...entries);
        self.collecting(true);
        return tryFlush();
    };
    self.send = (entries) => (entries.length ? receive(entries) : undefined);

    const collector = createDropCollector({
        onReading: (on) => {
            if (on) {
                self.collecting(true);
                if (!disposed) drops.owner = me;
            } else if (held.length) tryFlush();
            else self.collecting(false);
        },
        onStart: () => {
            if (disposed) return;
            error(null);
            self.unsent(null);
        },
        onBatch: receive,
        onUnreadable: (names) => {
            if (!disposed || drops.owner === me)
                addUnsent(unreadableText(), names);
        },
        onDragging: (on) => self.dragging(on),
    });

    const resume = (on) => {
        if (!on) tryFlush();
    };
    const watchers = [
        self.sending.subscribe(resume),
        busy.subscribe(resume),
        ready.subscribe((on) => on && tryFlush()),
        refusing.subscribe((on) => collector.setRefusing(on)),
    ];
    const guardWatch = ko.computed(() =>
        guard.set(self.sending() || self.collecting()),
    );

    self.dropOptions = {
        url: "/not-used",
        autoProcessQueue: false,
        autoQueue: false,
        clickable: false,
        previewsContainer: false,
        createImageThumbnails: false,
        maxFilesize: null,
        init: function () {
            collector.attach(this);
        },
    };
    collector.setRefusing(refusing());
    self.pick = (inputId) => {
        const input = document.getElementById(inputId);
        if (input && !self.locked()) input.click();
    };
    self.pickFolder = () => self.pick(self.folderInputId);
    self.pickZip = () => self.pick(self.zipInputId);
    self.onPicked = (data, event) => {
        const input = event.target;
        const entries = entriesFromInput(input.files);
        input.value = "";
        if (!entries.length) return undefined;
        drops.owner = me;
        error(null);
        self.unsent(null);
        return receive(entries);
    };

    const keepBrowserOnPage = (event) => event.preventDefault();
    window.addEventListener("dragover", keepBrowserOnPage);
    window.addEventListener("drop", keepBrowserOnPage);

    self.dispose = () => {
        disposed = true;
        stopClock();
        watchers.forEach((watcher) => watcher.dispose());
        guardWatch.dispose();
        if (held.length) notSent(held, "step_left", true);
        held = [];
        guard.dispose();
        window.removeEventListener("dragover", keepBrowserOnPage);
        window.removeEventListener("drop", keepBrowserOnPage);
    };

    return self;
};

ko.components.register("mf-deposit", {
    viewModel: { createViewModel: hostedModel },
    template: depositTemplate,
    synchronous: true,
});
