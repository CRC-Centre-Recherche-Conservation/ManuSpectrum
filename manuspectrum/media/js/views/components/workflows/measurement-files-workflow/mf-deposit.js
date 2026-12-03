/**
 * Drop zone, folder and ZIP pickers, the sending line, the refusals and the
 * limits line of a lab workflow's file step. `createDeposit` builds the state
 * and the handlers; the registered component `mf-deposit` only renders the
 * markup on a model its host passes in (`params.model`), and never disposes
 * it: the host owns the model.
 */
import ko from "knockout";
import { tv } from "utils/i18n";
import {
    createUnloadGuard,
    isReadOnly,
    limitsLine,
    mergeRefusals,
    refusalSummary,
    sendAnnouncement,
    sendLine,
    stepState,
    uploadPercent,
    zipLine,
} from "utils/measurement-files/files-step";
import { errorText, plural } from "utils/measurement-files/messages";
import { hostedModel } from "utils/measurement-files/step-state";
import {
    entriesFromDrop,
    entriesFromInput,
    isZip,
    planChunks,
    sendChunks,
} from "utils/measurement-files/upload";
import depositTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-deposit.htm";

const UNSENT_SHOWN = 5;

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
 * @param {object} [options.unsent] observable `{text, names}` kept by the host across mounts
 * @param {Function} [options.fileBytes] `(entry) => bytes`, replaces the limits' `file_bytes`
 * @param {Function} [options.aloneBytes] `(entry) => bytes`, the limits' `alone_bytes`
 *
 * Returns the members the markup binds (`state`, `locked`, `dragging`,
 * `progress`, `sending`, `refusals`, `refusalView`, `refusedHead`,
 * `partText`, `refusalsOpen`, `toggleRefusalNames`, `refusalNamesId`,
 * `unsent`, `unsentText`, `unsentNames`, `zipText`, `limitsText`,
 * `folderInputId`, `zipInputId`, `onDragOver`, `onDragLeave`, `onDrop`,
 * `pickFolder`, `pickZip`, `onPicked`), plus `readOnly`, `announcement`,
 * `sendText`, `uploadPercent`, `uploadNow`, `send(entries)`,
 * `setLimits(limits)` and `dispose()`. The markup also reads `canRead`,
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
    fileBytes,
    aloneBytes,
}) => {
    const self = {};
    const guard = createUnloadGuard(window);
    let limits = null;
    let disposed = false;

    self.unsent = unsent;
    self.dragging = ko.observable(false);
    self.sending = ko.observable(false);
    self.progress = ko.observable(null);
    self.refusals = ko.observableArray([]);
    self.refusalsOpen = ko.observable(false);
    self.zipText = ko.observable("");
    self.limitsText = ko.observable("");
    self.refusalNamesId = `mf-refusal-names-${runId}`;
    self.folderInputId = `mf-folder-input-${runId}`;
    self.zipInputId = `mf-zip-input-${runId}`;

    self.readOnly = ko.pureComputed(() => isReadOnly(phase()));
    self.locked = ko.pureComputed(
        () => self.sending() || busy() || self.readOnly(),
    );
    self.state = ko.pureComputed(() =>
        stepState({
            phase: phase(),
            sending: self.sending(),
            received: received(),
        }),
    );
    self.refusalView = ko.pureComputed(() => refusalSummary(self.refusals()));
    self.refusedHead = ko.pureComputed(() =>
        plural(
            self.refusalView().total,
            "mfRefusedHead",
            "{n} file not taken:",
            "{n} files not taken:",
        ),
    );
    self.announcement = ko.pureComputed(() =>
        sendAnnouncement(self.progress()),
    );
    self.sendText = ko.pureComputed(() =>
        self.progress() ? sendLine(self.progress()) : "",
    );
    self.unsentNames = ko.pureComputed(() => {
        const names = self.unsent() ? self.unsent().names : [];
        const rest = names.length - UNSENT_SHOWN;
        return (
            names.slice(0, UNSENT_SHOWN).join(", ") +
            (rest > 0 ? ` ${tv("mfAndMore", "and {n} more", { n: rest })}` : "")
        );
    });
    self.uploadPercent = ko.pureComputed(() => uploadPercent(self.progress()));
    self.uploadNow = ko.pureComputed(() =>
        parseInt(uploadPercent(self.progress()), 10),
    );
    self.unsentText = ko.pureComputed(() => {
        const u = self.unsent();
        return u ? u.text : "";
    });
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

    self.send = async (entries) => {
        if (!entries.length || self.locked()) return;
        if (!limits) {
            error(errorText("network"));
            return;
        }
        error(null);
        self.zipText("");
        self.unsent(null);
        self.progress({
            sentFiles: 0,
            totalFiles: entries.length,
            chunksDone: 0,
            chunks: 0,
        });
        self.sending(true);
        guard.set(true);
        try {
            const plan = planChunks(entries, planLimits());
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
                    shouldStop: () => disposed,
                });
                refused.push(...result.rejected);
                if (entries.length === 1 && isZip(entries[0])) {
                    extracted = result.accepted.length;
                }
                if (result.stopped) {
                    self.unsent({
                        text: errorText(result.stoppedError || result.stopped),
                        names: result.unsent,
                    });
                    await onStopped(result.stopped);
                }
            }
            self.refusals(mergeRefusals(self.refusals(), refused));
            if (extracted) self.zipText(zipLine(extracted));
            await onSent();
        } catch (failure) {
            onError(failure);
        } finally {
            self.progress(null);
            self.sending(false);
            guard.set(false);
        }
    };

    self.onDragOver = (data, event) => {
        event.preventDefault();
        if (!self.locked()) self.dragging(true);
        return false;
    };
    self.onDragLeave = () => {
        self.dragging(false);
        return true;
    };
    self.onDrop = async (data, event) => {
        event.preventDefault();
        self.dragging(false);
        if (self.locked()) return false;
        const transfer = event.dataTransfer;
        // The browser protects the DataTransfer once the handler yields.
        const dropped = Array.from((transfer && transfer.files) || []);
        let entries = await entriesFromDrop(transfer && transfer.items);
        if (!entries.length) entries = entriesFromInput(dropped);
        await self.send(entries);
        return false;
    };
    self.pick = (inputId) => {
        const input = document.getElementById(inputId);
        if (input && !self.locked()) input.click();
    };
    self.pickFolder = () => self.pick(self.folderInputId);
    self.pickZip = () => self.pick(self.zipInputId);
    self.onPicked = async (data, event) => {
        const input = event.target;
        const entries = entriesFromInput(input.files);
        input.value = "";
        await self.send(entries);
    };

    const keepBrowserOnPage = (event) => event.preventDefault();
    window.addEventListener("dragover", keepBrowserOnPage);
    window.addEventListener("drop", keepBrowserOnPage);

    self.dispose = () => {
        disposed = true;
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
