/**
 * Measurement files workflow, step 2 (Files).
 *
 * Drop zone and pickers (A), the received files by folder with their refusals,
 * stored raw files to convert (B) and the send progress. The Arches footer
 * « Save and Continue » starts the read: while files wait the step is dirty,
 * and `form.save` posts `prepare`. Output: the
 * history value `{run_id, files}`, saved when the read starts. The read itself
 * and « What was recognised » are shown by step 3. Decisions live in
 * `utils/measurement-files/`.
 *
 * The deposit (drop, pickers, sending, refusals, what was not sent) is the
 * shared `mf-deposit`; this step adds the stored files and the read.
 */
import ko from "knockout";
import arches from "arches";
import { t, tv } from "utils/i18n";
import { createApi } from "utils/measurement-files/api";
import {
    filesValue,
    folderState,
    foldersOf,
    mergeRefusals,
    readCount,
    readable,
    sourcesFor,
    storedGroups,
    storedTotals,
    toggleSource,
} from "utils/measurement-files/files-step";
import { saveFailedAlert } from "utils/measurement-files/alerts";
import { errorText, plural } from "utils/measurement-files/messages";
import {
    phase as phaseOf,
    stepComplete,
} from "utils/measurement-files/run-state";
import { KEYS, storeFor } from "utils/measurement-files/run-store";
import {
    heldOn,
    persistValue,
    whileSaving,
} from "utils/measurement-files/step-state";
import { phaseNote } from "utils/measurement-files/review-step";
import "views/components/workflows/measurement-files-workflow/mf-state-binding";
import { createDeposit } from "views/components/workflows/measurement-files-workflow/mf-deposit";
import mfStepTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-files-step.htm";

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    const runId = ko.unwrap(form?.workflowId);
    const store = storeFor(params, runId, () =>
        createApi({ transactionReverseUrl: arches.urls.transaction_reverse }),
    );
    const api = store.api;

    this.complete = form?.complete || ko.observable(false);
    this.ready = ko.observable(false);
    const actionError = ko.observable(null);
    this.error = actionError;
    this.phase = ko.observable("collecting");
    this.sources = ko.observable({ a: true, b: false });
    this.busy = ko.observable(false);
    this.uploads = ko.observableArray([]);
    this.groups = ko.observableArray([]);
    this.selected = ko.observable(new Set());
    this.openFolders = ko.observable(new Set());
    this.fromAnalysis = t("mfFromAnalysis", "From the analysis");

    const deposit = createDeposit({
        api,
        runId,
        phase: self.phase,
        received: () => self.uploads().length,
        busy: self.busy,
        ready: self.ready,
        form,
        error: actionError,
        onError: (error) => fail(error),
        onSent: () => refreshUploads(),
        onStopped: async (reason) => {
            if (reason === "run_not_collecting")
                setPhase(phaseOf(await store.run({ fresh: true })));
        },
        // Kept on the form: a send stopped by leaving the step reports to the next instance.
        unsent: heldOn(form, "msUnsent", () => ko.observable(null)),
    });
    Object.assign(this, deposit);

    const totals = ko.pureComputed(() => storedTotals(self.groups()));

    this.a = ko.pureComputed(() => self.sources().a);
    this.b = ko.pureComputed(() => self.sources().b);
    this.launched = ko.pureComputed(() =>
        ["preparing", "review"].includes(self.phase()),
    );
    this.closedNote = ko.pureComputed(() => phaseNote(self.phase()));
    this.hasStored = ko.pureComputed(() => self.groups().length > 0);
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
    this.showRail = ko.pureComputed(
        () => self.sending() || self.collecting() || self.canRead(),
    );
    this.intakeText = ko.pureComputed(() =>
        self.collecting() ? self.readingText : self.railText(),
    );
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
                plural(
                    refused,
                    "mfNotTaken",
                    "{n} file refused",
                    "{n} files refused",
                ),
        ]
            .filter(Boolean)
            .join(" · ");
    });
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
                  "{n} file is excluded: you cannot edit its analysis.",
                  "{n} files are excluded: you cannot edit their analyses.",
              )
            : "";
    });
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
        if (known) deposit.setLimits(known);
        else store.drop(KEYS.limits);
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

    this.dispose = () => {
        dirtyLink?.dispose();
        deposit.dispose();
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
