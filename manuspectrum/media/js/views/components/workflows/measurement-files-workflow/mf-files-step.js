/**
 * Measurement files workflow, step 2 (Files).
 *
 * Drop zone and pickers (A), stored raw files to convert (B) and upload
 * progress. The Arches footer « Save and Continue » starts the read: while
 * files wait the step is dirty, and `form.save` posts `prepare`. Output: the
 * history value `{run_id, files}`, saved when the read starts. The read itself
 * and « What was recognised » are shown by step 3. Decisions live in
 * `utils/measurement-files/`.
 */
import ko from "knockout";
import arches from "arches";
import { t, tv } from "utils/i18n";
import { createApi } from "utils/measurement-files/api";
import {
    createUnloadGuard,
    filesValue,
    isReadOnly,
    readCount,
    readable,
    refusalGroups,
    sourcesFor,
    storedGroups,
    storedTotals,
    toggleSource,
    uploadLine,
    uploadPercent,
} from "utils/measurement-files/files-step";
import { errorText, plural } from "utils/measurement-files/messages";
import { pathOf } from "utils/measurement-files/paths";
import {
    phase as phaseOf,
    stepComplete,
} from "utils/measurement-files/run-state";
import { KEYS, storeFor } from "utils/measurement-files/run-store";
import { heldOn, persistValue } from "utils/measurement-files/step-state";
import { phaseNote } from "utils/measurement-files/review-step";
import {
    entriesFromDrop,
    entriesFromInput,
    planChunks,
    sendChunks,
} from "utils/measurement-files/upload";
import mfStepTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-files-step.htm";

const UPLOADS_SHOWN = 100;

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    const runId = ko.unwrap(form?.workflowId);
    const store = storeFor(params, runId, () =>
        createApi({ transactionReverseUrl: arches.urls.transaction_reverse }),
    );
    const api = store.api;
    const guard = createUnloadGuard(window);
    let limits = null;
    let disposed = false;

    this.complete = form?.complete || ko.observable(false);
    this.ready = ko.observable(false);
    // Kept on the form: Arches rebuilds this component while `form.save` runs.
    const actionError = heldOn(form, "msError", () => ko.observable(null));
    if (form && !form.msSaving) actionError(null);
    this.error = actionError;
    this.phase = ko.observable("collecting");
    this.sources = ko.observable({ a: true, b: true });
    this.dragging = ko.observable(false);
    this.sending = ko.observable(false);
    this.busy = ko.observable(false);
    this.progress = ko.observable(null);
    this.refusals = ko.observableArray([]);
    // Kept on the form: a send stopped by leaving the step reports to the next instance.
    this.unsent = heldOn(form, "msUnsent", () => ko.observable(null));
    this.uploads = ko.observableArray([]);
    this.groups = ko.observableArray([]);
    this.fromAnalysis = t("mfFromAnalysis", "From the analysis");
    this.folderInputId = `mf-folder-input-${runId}`;
    this.zipInputId = `mf-zip-input-${runId}`;

    const totals = ko.pureComputed(() => storedTotals(self.groups()));

    this.a = ko.pureComputed(() => self.sources().a);
    this.b = ko.pureComputed(() => self.sources().b);
    this.readOnly = ko.pureComputed(() => isReadOnly(self.phase()));
    this.launched = ko.pureComputed(() =>
        ["preparing", "review"].includes(self.phase()),
    );
    this.closedNote = ko.pureComputed(() => phaseNote(self.phase()));
    this.hasStored = ko.pureComputed(() => self.groups().length > 0);
    this.locked = ko.pureComputed(
        () => self.sending() || self.busy() || self.readOnly(),
    );
    this.count = ko.pureComputed(() =>
        readCount(self.uploads().length, self.groups()),
    );
    this.canRead = ko.pureComputed(
        () =>
            self.ready() &&
            readable({
                phase: self.phase(),
                received: self.uploads().length,
                selected: totals().selected,
                sending: self.sending(),
                busy: self.busy(),
            }),
    );
    this.refusalView = ko.pureComputed(() => refusalGroups(self.refusals()));
    this.uploadsShown = ko.pureComputed(() =>
        self.uploads().slice(0, UPLOADS_SHOWN),
    );
    this.uploadsMore = ko.pureComputed(() =>
        Math.max(self.uploads().length - UPLOADS_SHOWN, 0),
    );
    this.uploadsMoreText = ko.pureComputed(() =>
        tv("mfAndMore", "and {n} more", { n: self.uploadsMore() }),
    );

    this.storedSummary = ko.pureComputed(() => {
        const n = totals().count;
        return n
            ? plural(
                  n,
                  "mfStoredRaw",
                  "{n} raw file without a CSV",
                  "{n} raw files without a CSV",
              )
            : t("mfNoStoredRaw", "No raw file without a CSV");
    });
    this.receivedText = ko.pureComputed(() =>
        plural(
            self.uploads().length,
            "mfReceived",
            "{n} file received",
            "{n} files received",
        ),
    );
    this.selectedText = ko.pureComputed(() =>
        tv("mfSelectedCount", "{n} / {total} selected", {
            n: totals().selected,
            total: totals().count,
        }),
    );
    this.skippedText = ko.pureComputed(() => {
        const n = totals().skipped;
        return n
            ? plural(
                  n,
                  "mfStoredSkipped",
                  "{n} file you cannot edit is left out.",
                  "{n} files you cannot edit are left out.",
              )
            : "";
    });
    this.uploadText = ko.pureComputed(() =>
        self.progress() ? uploadLine(self.progress()) : "",
    );
    this.uploadPercent = ko.pureComputed(() => uploadPercent(self.progress()));
    this.unsentText = ko.pureComputed(() => {
        const u = self.unsent();
        return u ? u.text : "";
    });

    this.removeLabel = (item) =>
        tv("mfRemoveFile", "Remove {name}", { name: item.name });
    this.groupLabel = (group) =>
        plural(
            group.count,
            "mfStoredGroupLabel",
            "{label}, {n} file",
            "{label}, {n} files",
            {
                label: group.label,
            },
        );
    this.uploadName = pathOf;
    this.moreText = (n) => tv("mfAndMore", "and {n} more", { n });
    this.countText = (n) => plural(n, "mfFileCount", "{n} file", "{n} files");

    this.toggle = (which) => {
        self.sources(
            toggleSource(self.sources(), which, { bAllowed: self.hasStored() }),
        );
    };

    const updateComplete = () => {
        if (form) self.complete(stepComplete("files", { phase: self.phase() }));
    };

    const setPhase = (value) => {
        if (value) self.phase(value);
        updateComplete();
    };

    const fail = (error) => {
        if (error && error.reason === "gone") {
            self.complete(false);
            actionError(errorText("gone"));
        } else {
            actionError(errorText(error));
        }
    };

    const loadUploads = async () => {
        const items = await store.memo(
            KEYS.uploads,
            async () => (await api.listFiles(runId)).items || [],
        );
        self.uploads(items);
    };

    const refreshUploads = () => {
        store.drop(KEYS.uploads);
        return loadUploads();
    };

    const loadStored = async () => {
        const groups = storedGroups(
            await store.memo(KEYS.stored, () => api.stored(runId)),
        );
        self.groups(groups);
        self.sources(sourcesFor(self.sources(), groups.length > 0));
    };

    const STARTED = ["preparing", "review", "writing", "written"];

    /**
     * Starts the read for the footer's « Save and Continue ». A refusal on a
     * run another tab has already sent to reading counts as a start; any other
     * refusal leaves the step incomplete and says why.
     */
    const startRead = async () => {
        actionError(null);
        self.busy(true);
        try {
            const files = self.count();
            try {
                await api.prepare(runId);
            } catch (error) {
                if (!error || error.reason !== "run_not_collecting")
                    throw error;
                const run = await store.run({ fresh: true });
                if (!STARTED.includes(phaseOf(run))) throw error;
            }
            let run = null;
            try {
                run = await store.run({ fresh: true });
            } catch {
                store.forgetRun();
            }
            store.drop("review:");
            setPhase(phaseOf(run) || "preparing");
            if (form) {
                persistValue(form, filesValue(runId, files));
                form.complete(true);
            }
        } catch (error) {
            fail(error);
            if (form) form.error(actionError());
        } finally {
            self.busy(false);
        }
    };

    this.send = async (entries) => {
        if (!entries.length || self.locked()) return;
        if (!limits) {
            actionError(errorText("network"));
            return;
        }
        actionError(null);
        self.refusals([]);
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
            const plan = planChunks(entries, limits);
            const refused = [...plan.refused];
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
                if (result.stopped) {
                    self.unsent({
                        text: errorText(result.stoppedError || result.stopped),
                        names: result.unsent,
                    });
                    if (result.stopped === "run_not_collecting") {
                        setPhase(phaseOf(await store.run({ fresh: true })));
                    }
                }
            }
            self.refusals(refused);
            await refreshUploads();
        } catch (error) {
            fail(error);
        } finally {
            self.sending(false);
            guard.set(false);
        }
    };

    this.onDragOver = (data, event) => {
        event.preventDefault();
        if (!self.locked()) self.dragging(true);
        return false;
    };
    this.onDragLeave = () => {
        self.dragging(false);
        return true;
    };
    this.onDrop = async (data, event) => {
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
    this.pick = (inputId) => {
        const input = document.getElementById(inputId);
        if (input && !self.locked()) input.click();
    };
    this.pickFolder = () => self.pick(self.folderInputId);
    this.pickZip = () => self.pick(self.zipInputId);
    this.onPicked = async (data, event) => {
        const input = event.target;
        const entries = entriesFromInput(input.files);
        input.value = "";
        await self.send(entries);
    };

    this.removeUpload = async (item) => {
        if (self.locked()) return;
        self.busy(true);
        try {
            await api.removeItems(runId, { itemIds: [item.id] });
            await refreshUploads();
        } catch (error) {
            fail(error);
            if (error && error.reason === "run_not_collecting")
                await reload({ fresh: true });
        } finally {
            self.busy(false);
        }
    };

    this.toggleGroup = async (group, event) => {
        if (self.locked()) return true;
        const wanted = event.target.checked;
        self.busy(true);
        actionError(null);
        try {
            if (wanted) {
                const answer = await api.selectStored(runId, group.fileIds);
                self.refusals(answer.rejected || []);
            } else {
                await api.removeItems(runId, { fileIds: group.fileIds });
            }
        } catch (error) {
            fail(error);
        }
        try {
            store.drop(KEYS.stored);
            await loadStored();
        } catch (error) {
            fail(error);
        } finally {
            self.busy(false);
        }
        return true;
    };

    const reload = async ({ fresh = false } = {}) => {
        const known = await store.memo(KEYS.limits, async () => {
            const answer = await api.run(runId, { with: ["limits"] });
            store.seed(answer);
            return answer.limits;
        });
        if (known) limits = known;
        else store.drop(KEYS.limits);
        const run = await store.run({ fresh });
        setPhase(phaseOf(run));
    };

    if (form) {
        form.save = async () => {
            form.msSaving = true;
            try {
                await startRead();
            } finally {
                form.msSaving = false;
            }
        };
    }
    const dirtyLink = form
        ? ko.computed(() => {
              form.dirty(self.canRead());
          })
        : null;

    const keepBrowserOnPage = (event) => event.preventDefault();
    window.addEventListener("dragover", keepBrowserOnPage);
    window.addEventListener("drop", keepBrowserOnPage);

    this.dispose = () => {
        disposed = true;
        dirtyLink?.dispose();
        guard.dispose();
        window.removeEventListener("dragover", keepBrowserOnPage);
        window.removeEventListener("drop", keepBrowserOnPage);
    };

    const initialise = async () => {
        if (!runId) {
            actionError(errorText("gone"));
            return;
        }
        try {
            await Promise.all([reload(), loadUploads(), loadStored()]);
        } catch (error) {
            fail(error);
        }
        self.ready(true);
    };

    initialise();
};

ko.components.register("mf-files-step", {
    viewModel: viewModel,
    template: mfStepTemplate,
});

export default viewModel;
