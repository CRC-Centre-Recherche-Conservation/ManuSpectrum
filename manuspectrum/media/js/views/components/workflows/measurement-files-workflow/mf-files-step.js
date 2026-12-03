/**
 * Measurement files workflow, step 2 (Files).
 *
 * Drop zone and pickers (A), the received files by folder with their refusals,
 * stored raw files to convert (B) and the send progress. The Arches footer « Save and Continue » starts the read: while
 * files wait the step is dirty, and `form.save` posts `prepare`. Output: the
 * history value `{run_id, files}`, saved when the read starts. The read itself
 * and « What was recognised » are shown by step 3. Decisions live in
 * `utils/measurement-files/`.
 *
 * A drop is collected by Dropzone (through the `dropzone` binding, on one
 * wrapper that outlives the state blocks) and never uploaded by it:
 * `utils/measurement-files/drop-collector.js` says when the read of a drop is
 * over and gives its files at once. They join the files of the folder picker
 * in one held batch, sent when no read, send or save runs and the limits are
 * known. What can no longer be sent (run not collecting, step left, limits
 * missing) or could not be read is listed in `unsent`, which lives on the form.
 */
import ko from "knockout";
import arches from "arches";
import { t, tv } from "utils/i18n";
import { createApi } from "utils/measurement-files/api";
import {
    createUnloadGuard,
    filesValue,
    folderState,
    foldersOf,
    isReadOnly,
    limitsLine,
    mergeRefusals,
    readCount,
    readable,
    refusalSummary,
    sendAnnouncement,
    sendLine,
    sourcesFor,
    stepState,
    storedGroups,
    storedTotals,
    toggleSource,
    uploadPercent,
    zipLine,
} from "utils/measurement-files/files-step";
import { saveFailedAlert } from "utils/measurement-files/alerts";
import {
    errorText,
    plural,
    unreadableText,
} from "utils/measurement-files/messages";
import {
    phase as phaseOf,
    stepComplete,
} from "utils/measurement-files/run-state";
import { KEYS, storeFor } from "utils/measurement-files/run-store";
import {
    dropOwnership,
    heldOn,
    persistValue,
    whileSaving,
} from "utils/measurement-files/step-state";
import { phaseNote } from "utils/measurement-files/review-step";
import { createDropCollector } from "utils/measurement-files/drop-collector";
import {
    entriesFromInput,
    isZip,
    planChunks,
    sendChunks,
} from "utils/measurement-files/upload";
import "bindings/dropzone";
import "views/components/workflows/measurement-files-workflow/mf-state-binding";
import mfStepTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-files-step.htm";

const UNSENT_SHOWN = 5;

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
    const actionError = ko.observable(null);
    this.error = actionError;
    this.phase = ko.observable("collecting");
    this.sources = ko.observable({ a: true, b: false });
    this.dragging = ko.observable(false);
    this.sending = ko.observable(false);
    this.busy = ko.observable(false);
    this.collecting = ko.observable(false);
    this.progress = ko.observable(null);
    this.refusals = ko.observableArray([]);
    // Kept on the form: a send stopped by leaving the step reports to the next instance.
    this.unsent = heldOn(form, "msUnsent", () => ko.observable(null));
    this.uploads = ko.observableArray([]);
    this.groups = ko.observableArray([]);
    this.selected = ko.observable(new Set());
    this.openFolders = ko.observable(new Set());
    this.refusalsOpen = ko.observable(false);
    this.zipText = ko.observable("");
    this.limitsText = ko.observable("");
    this.refusalNamesId = `mf-refusal-names-${runId}`;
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
    const refusing = ko.pureComputed(
        () => self.sending() || self.busy() || self.readOnly(),
    );
    this.locked = ko.pureComputed(() => refusing() || self.collecting());
    this.count = ko.pureComputed(() =>
        readCount(self.uploads().length, self.groups()),
    );
    this.canRead = ko.pureComputed(
        () =>
            self.ready() &&
            !self.collecting() &&
            readable({
                phase: self.phase(),
                received: self.uploads().length,
                selected: totals().selected,
                sending: self.sending(),
                busy: self.busy(),
            }),
    );
    this.state = ko.pureComputed(() =>
        stepState({
            phase: self.phase(),
            sending: self.sending(),
            received: self.uploads().length,
        }),
    );
    this.showRail = ko.pureComputed(
        () => self.sending() || self.collecting() || self.canRead(),
    );
    this.readingText = t("mfReadingDropped", "Reading the dropped files…");
    this.intakeText = ko.pureComputed(() =>
        self.collecting() ? self.readingText : self.railText(),
    );
    this.refusalView = ko.pureComputed(() => refusalSummary(self.refusals()));
    this.folders = ko.pureComputed(() => foldersOf(self.uploads()));
    this.selectedCount = ko.pureComputed(() => self.selected().size);
    this.railText = ko.pureComputed(() => {
        const folders = self.folders().length;
        const refused = self.refusalView().total;
        return [
            plural(
                self.count(),
                "mfToRead",
                "{n} file to read",
                "{n} files to read",
            ),
            folders &&
                plural(folders, "mfFolders", "{n} folder", "{n} folders"),
            refused &&
                plural(refused, "mfNotTaken", "{n} not taken", "{n} not taken"),
        ]
            .filter(Boolean)
            .join(" · ");
    });
    this.refusedHead = ko.pureComputed(() =>
        plural(
            self.refusalView().total,
            "mfRefusedHead",
            "{n} file not taken:",
            "{n} files not taken:",
        ),
    );
    this.checkedText = ko.pureComputed(() =>
        plural(
            self.selectedCount(),
            "mfChecked",
            "{n} file checked",
            "{n} files checked",
        ),
    );
    this.selectedText = ko.pureComputed(() =>
        tv("mfSelectedCount", "{n} / {total} selected", {
            n: totals().selected,
            total: totals().count,
        }),
    );
    this.announcement = ko.pureComputed(() =>
        self.collecting() && !self.sending()
            ? self.readingText
            : sendAnnouncement(self.progress()),
    );
    this.sendText = ko.pureComputed(() =>
        self.progress() ? sendLine(self.progress()) : "",
    );
    this.unsentLines = ko.pureComputed(() =>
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
    const byId = ko.pureComputed(
        () => new Map(self.uploads().map((item) => [item.id, item])),
    );

    this.noStoredText = t(
        "mfNoStoredCard",
        "No file to convert on this document",
    );
    this.storedSummary = ko.pureComputed(() =>
        plural(
            totals().count,
            "mfStoredRaw",
            "{n} raw file without a CSV",
            "{n} raw files without a CSV",
        ),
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
    this.uploadPercent = ko.pureComputed(() => uploadPercent(self.progress()));
    this.uploadNow = ko.pureComputed(() =>
        parseInt(uploadPercent(self.progress()), 10),
    );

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
    this.countText = (n) => plural(n, "mfFileCount", "{n} file", "{n} files");
    this.partText = (part) => `${part.label} (${part.count})`;
    this.folderLabel = (folder) =>
        plural(
            folder.count,
            "mfStoredGroupLabel",
            "{label}, {n} file",
            "{label}, {n} files",
            { label: folder.label },
        );
    this.folderDetail = (folder) =>
        [folder.exts.join(" "), self.countText(folder.count)]
            .filter(Boolean)
            .join(" · ");
    this.listId = (folder) =>
        `mf-files-in-${runId}-${folder.key.replace(/[^a-z0-9]+/gi, "-")}`;
    this.stateOf = (folder) => folderState(folder, self.selected());
    this.fileState = (item) => (self.selected().has(item.id) ? "all" : "none");
    this.isOpen = (folder) => self.openFolders().has(folder.key);
    this.itemsOf = (folder) =>
        folder.ids.map((id) => byId().get(id)).filter(Boolean);

    const withToggled = (set, values, on) => {
        const next = new Set(set);
        for (const value of values) {
            if (on) next.add(value);
            else next.delete(value);
        }
        return next;
    };
    this.toggleOpen = (folder) =>
        self.openFolders(
            withToggled(self.openFolders(), [folder.key], !self.isOpen(folder)),
        );
    this.toggleFolder = (folder) =>
        self.selected(
            withToggled(
                self.selected(),
                folder.ids,
                folderState(folder, self.selected()) !== "all",
            ),
        );
    this.toggleFile = (item) =>
        self.selected(
            withToggled(
                self.selected(),
                [item.id],
                !self.selected().has(item.id),
            ),
        );
    this.clearSelection = () => self.selected(new Set());
    this.toggleRefusalNames = () => self.refusalsOpen(!self.refusalsOpen());

    this.toggle = (which) => {
        self.sources(toggleSource(self.sources(), which));
    };

    const updateComplete = () => {
        if (form) self.complete(stepComplete("files", { phase: self.phase() }));
    };

    const setPhase = (value) => {
        if (value) self.phase(value);
        updateComplete();
    };

    const failText = (error) => {
        if (error && error.reason === "gone") {
            self.complete(false);
            return errorText("gone");
        }
        return errorText(error);
    };

    const fail = (error) => actionError(failText(error));

    const loadUploads = async () => {
        const items = await store.memo(
            KEYS.uploads,
            async () => (await api.listFiles(runId)).items || [],
        );
        self.uploads(items);
        const kept = new Set(items.map((item) => item.id));
        const ticked = [...self.selected()].filter((id) => kept.has(id));
        if (ticked.length !== self.selected().size)
            self.selected(new Set(ticked));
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
            const text = failText(error);
            saveFailedAlert(params, text);
            if (form) form.error(text);
        } finally {
            self.busy(false);
        }
    };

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
        self.sending(true);
        try {
            const plan = planChunks(entries, limits);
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
                    if (result.stopped === "run_not_collecting") {
                        setPhase(phaseOf(await store.run({ fresh: true })));
                    }
                }
            }
            self.refusals(mergeRefusals(self.refusals(), refused));
            if (extracted) self.zipText(zipLine(extracted));
            await refreshUploads();
        } catch (error) {
            fail(error);
        } finally {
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
     * `sendEntries` has set `sending`, so the step is never ready in between.
     */
    const tryFlush = () => {
        if (disposed || !held.length) return undefined;
        if (collector.reading() || !self.ready()) return undefined;
        if (self.sending() || self.busy()) return undefined;
        const entries = held;
        held = [];
        if (self.readOnly()) {
            notSent(entries, "run_not_collecting");
            self.collecting(false);
            return undefined;
        }
        if (!limits) {
            actionError(errorText("network"));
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
            actionError(null);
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
        self.busy.subscribe(resume),
        self.ready.subscribe((on) => on && tryFlush()),
        refusing.subscribe((on) => collector.setRefusing(on)),
    ];
    const guardWatch = ko.computed(() =>
        guard.set(self.sending() || self.collecting()),
    );

    this.dropOptions = {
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
    this.pick = (inputId) => {
        const input = document.getElementById(inputId);
        if (input && !self.locked()) input.click();
    };
    this.pickFolder = () => self.pick(self.folderInputId);
    this.pickZip = () => self.pick(self.zipInputId);
    this.onPicked = (data, event) => {
        const input = event.target;
        const entries = entriesFromInput(input.files);
        input.value = "";
        if (!entries.length) return undefined;
        drops.owner = me;
        actionError(null);
        self.unsent(null);
        return receive(entries);
    };

    this.removeSelected = async () => {
        if (self.locked() || !self.selected().size) return;
        const gone = new Set(self.selected());
        self.busy(true);
        try {
            await api.removeItems(runId, { itemIds: [...gone] });
            const rest = self.uploads().filter((item) => !gone.has(item.id));
            store.put(KEYS.uploads, rest);
            self.uploads(rest);
            self.selected(new Set());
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
                self.refusals(
                    mergeRefusals(self.refusals(), answer.rejected || []),
                );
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
            const seq = store.reserve();
            const answer = await api.run(runId, { with: ["limits"] });
            store.seed(answer, seq);
            return answer.limits;
        });
        if (known) {
            limits = known;
            self.limitsText(limitsLine(known));
        } else store.drop(KEYS.limits);
        const run = await store.run({ fresh });
        setPhase(phaseOf(run));
    };

    if (form) {
        form.save = () => whileSaving(form, startRead);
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
        watchers.forEach((watcher) => watcher.dispose());
        guardWatch.dispose();
        if (held.length) notSent(held, "step_left", true);
        held = [];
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
