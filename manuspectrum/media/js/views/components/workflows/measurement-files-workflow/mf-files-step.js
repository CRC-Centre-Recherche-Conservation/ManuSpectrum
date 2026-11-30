/**
 * Measurement files workflow, step 2 (Files).
 *
 * Drop zone and pickers (A), stored raw files to convert (B), upload
 * progress, « Read the files » (prepare) and the recognised tables. Output:
 * the history value `{run_id, files}`, saved once the run reaches `review`.
 * Decisions live in `utils/measurement-files/`.
 */
import ko from 'knockout';
import arches from 'arches';
import { t, tv } from 'utils/i18n';
import { createApi } from 'utils/measurement-files/api';
import {
    createUnloadGuard,
    filesValue,
    isReadOnly,
    labView,
    prepareProgress,
    readCount,
    recognisedTable,
    refusalGroups,
    storedGroups,
    toggleSource,
    uploadLine,
} from 'utils/measurement-files/files-step';
import { errorText, plural } from 'utils/measurement-files/messages';
import { createPoller } from 'utils/measurement-files/poll';
import { labRows } from 'utils/measurement-files/recognised';
import { phase as phaseOf, stepComplete } from 'utils/measurement-files/run-state';
import {
    entriesFromDrop,
    entriesFromInput,
    planChunks,
    sendChunks,
} from 'utils/measurement-files/upload';
import mfStepTemplate from 'templates/views/components/workflows/measurement-files-workflow/mf-files-step.htm';

const UPLOADS_SHOWN = 100;

const viewModel = function(params) {
    const self = this;
    const form = params.form;
    const runId = ko.unwrap(form?.workflowId);
    const api = createApi({ transactionReverseUrl: arches.urls.transaction_reverse });
    const guard = createUnloadGuard(window);
    let limits = null;
    let finishing = false;
    let disposed = false;

    this.complete = form?.complete || ko.observable(false);
    this.ready = ko.observable(false);
    this.error = ko.observable(null);
    this.phase = ko.observable('collecting');
    this.sources = ko.observable({ a: true, b: true });
    this.dragging = ko.observable(false);
    this.sending = ko.observable(false);
    this.busy = ko.observable(false);
    this.progress = ko.observable(null);
    this.refusals = ko.observableArray([]);
    this.unsent = ko.observable(null);
    this.uploads = ko.observableArray([]);
    this.groups = ko.observableArray([]);
    this.prepared = ko.observable(null);
    this.recognised = ko.observable(null);
    this.lab = ko.observableArray([]);
    this.fromAnalysis = t('mfFromAnalysis', 'From the analysis');
    this.folderInputId = `mf-folder-input-${runId}`;
    this.zipInputId = `mf-zip-input-${runId}`;

    this.a = ko.pureComputed(() => self.sources().a);
    this.b = ko.pureComputed(() => self.sources().b);
    this.readOnly = ko.pureComputed(() => isReadOnly(self.phase()));
    this.reading = ko.pureComputed(() => self.phase() === 'preparing');
    this.read = ko.pureComputed(() => self.readOnly() && !self.reading());
    this.hasStored = ko.pureComputed(() => self.groups().length > 0);
    this.locked = ko.pureComputed(() => self.sending() || self.busy() || self.readOnly());
    this.count = ko.pureComputed(() => readCount(self.uploads().length, self.groups()));
    this.canRead = ko.pureComputed(
        () => !self.locked() && self.count() > 0 && self.ready(),
    );
    this.refusalView = ko.pureComputed(() => refusalGroups(self.refusals()));
    this.uploadsShown = ko.pureComputed(() => self.uploads().slice(0, UPLOADS_SHOWN));
    this.uploadsMore = ko.pureComputed(() =>
        Math.max(self.uploads().length - UPLOADS_SHOWN, 0),
    );
    this.uploadsMoreText = ko.pureComputed(() =>
        tv('mfAndMore', 'and {n} more', { n: self.uploadsMore() }),
    );

    this.storedSummary = ko.pureComputed(() => {
        const n = self.groups().reduce((sum, g) => sum + g.count, 0);
        return n
            ? plural(n, 'mfStoredRaw', '{n} raw file without a CSV', '{n} raw files without a CSV')
            : t('mfNoStoredRaw', 'No raw file without a CSV');
    });
    this.receivedText = ko.pureComputed(() =>
        plural(self.uploads().length, 'mfReceived', '{n} file received', '{n} files received'),
    );
    this.selectedText = ko.pureComputed(() => {
        const groups = self.groups();
        return tv('mfSelectedCount', '{n} / {total} selected', {
            n: groups.reduce((sum, g) => sum + g.selected, 0),
            total: groups.reduce((sum, g) => sum + g.count, 0),
        });
    });
    this.skippedText = ko.pureComputed(() => {
        const n = self.groups().reduce((sum, g) => sum + g.skipped, 0);
        return n
            ? plural(
                  n,
                  'mfStoredSkipped',
                  '{n} file you cannot edit is left out.',
                  '{n} files you cannot edit are left out.',
              )
            : '';
    });
    this.uploadText = ko.pureComputed(() => (self.progress() ? uploadLine(self.progress()) : ''));
    this.uploadPercent = ko.pureComputed(() => {
        const p = self.progress();
        return `${p && p.totalFiles ? Math.floor((p.sentFiles * 100) / p.totalFiles) : 0}%`;
    });
    this.readLabel = ko.pureComputed(() =>
        plural(self.count(), 'mfReadFiles', 'Read {n} file', 'Read {n} files'),
    );
    this.preparedText = ko.pureComputed(() => {
        const p = self.prepared();
        return p
            ? plural(p.total, 'mfPrepared', '{done} / {n} file read', '{done} / {n} files read', {
                  done: p.done,
              })
            : '';
    });
    this.preparedPercent = ko.pureComputed(() => {
        const p = self.prepared();
        return `${p ? p.percent : 0}%`;
    });
    this.preparedNames = ko.pureComputed(() => {
        const p = self.prepared();
        return p ? p.names.join(', ') : '';
    });
    this.unsentText = ko.pureComputed(() => {
        const u = self.unsent();
        return u ? u.text : '';
    });

    this.removeLabel = (item) => tv('mfRemoveFile', 'Remove {name}', { name: item.name });
    this.groupLabel = (group) =>
        plural(group.count, 'mfStoredGroupLabel', '{label}, {n} file', '{label}, {n} files', {
            label: group.label,
        });
    this.uploadName = (item) =>
        item.relative_dir ? `${item.relative_dir}/${item.name}` : item.name;
    this.moreText = (n) => tv('mfAndMore', 'and {n} more', { n });
    this.countText = (n) => plural(n, 'mfFileCount', '{n} file', '{n} files');

    this.toggle = (which) => {
        self.sources(toggleSource(self.sources(), which, { bAllowed: self.hasStored() }));
    };

    const setPhase = (value) => {
        if (value) self.phase(value);
        if (!form) return;
        self.complete(stepComplete('files', { phase: self.phase() }));
    };

    const fail = (error) => {
        if (error && error.reason === 'gone') {
            self.complete(false);
            self.error(errorText('gone'));
        } else {
            self.error(errorText(error));
        }
    };

    const loadUploads = async () => {
        self.uploads((await api.listFiles(runId)).items || []);
    };

    const loadStored = async () => {
        const groups = storedGroups(await api.stored(runId));
        self.groups(groups);
        if (!groups.length && self.sources().b) {
            self.sources({ ...self.sources(), b: false });
            if (!self.sources().a) self.sources({ a: true, b: false });
        }
    };

    const saveValue = (files) => {
        if (!form) return;
        const value = filesValue(runId, files);
        const saved = form.savedData ? form.savedData() : null;
        form.value(value);
        if (JSON.stringify(saved) !== JSON.stringify(value)) {
            if (form.setToWorkflowHistory) form.setToWorkflowHistory('value', value);
            form.savedData(value);
        }
        if (form.dirty) form.dirty(false);
        self.complete(true);
    };

    const finish = async () => {
        if (finishing || disposed) return;
        finishing = true;
        try {
            const rows = await api.allItems(runId);
            self.recognised(recognisedTable(rows));
            self.lab(labView(labRows(rows)));
            await Promise.all([loadUploads(), loadStored()]);
            saveValue(rows.length);
        } catch (error) {
            fail(error);
        } finally {
            finishing = false;
        }
    };

    const poller = createPoller({
        tick: () => api.run(runId),
        onUpdate: (run) => {
            self.prepared(prepareProgress(run.counts, run.recent));
            setPhase(phaseOf(run));
            if (!self.reading()) finish();
        },
        onError: (error) => fail(error),
        isDone: (run) => phaseOf(run) !== 'preparing',
    });

    this.send = async (entries) => {
        if (!entries.length || self.locked() || !limits) return;
        self.error(null);
        self.refusals([]);
        self.unsent(null);
        self.progress({ sentFiles: 0, totalFiles: entries.length, chunksDone: 0, chunks: 0 });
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
                });
                refused.push(...result.rejected);
                if (result.stopped) {
                    self.unsent({ text: errorText(result.stopped), names: result.unsent });
                    if (result.stopped === 'run_not_collecting') {
                        setPhase(phaseOf(await api.run(runId)));
                    }
                }
            }
            self.refusals(refused);
            await loadUploads();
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
        let entries = await entriesFromDrop(transfer && transfer.items);
        if (!entries.length) entries = entriesFromInput(transfer && transfer.files);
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
        input.value = '';
        await self.send(entries);
    };

    this.removeUpload = async (item) => {
        if (self.locked()) return;
        self.busy(true);
        try {
            await api.removeItems(runId, { itemIds: [item.id] });
            await loadUploads();
        } catch (error) {
            fail(error);
            if (error && error.reason === 'run_not_collecting') await reload();
        } finally {
            self.busy(false);
        }
    };

    this.toggleGroup = async (group, event) => {
        if (self.locked()) return true;
        const wanted = event.target.checked;
        self.busy(true);
        self.error(null);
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
            await loadStored();
        } catch (error) {
            fail(error);
        } finally {
            self.busy(false);
        }
        return true;
    };

    this.readFiles = async () => {
        if (!self.canRead()) return;
        self.error(null);
        self.busy(true);
        try {
            await api.prepare(runId);
            self.prepared(null);
            setPhase('preparing');
            poller.start();
        } catch (error) {
            fail(error);
            if (error && error.reason === 'run_not_collecting') await reload();
        } finally {
            self.busy(false);
        }
    };

    const reload = async () => {
        const run = await api.run(runId, { with: ['limits'] });
        if (run.limits) limits = run.limits;
        setPhase(phaseOf(run));
        if (self.phase() === 'preparing') {
            self.prepared(prepareProgress(run.counts, run.recent));
            poller.start();
        } else if (self.read()) {
            await finish();
        }
    };

    const keepBrowserOnPage = (event) => event.preventDefault();
    window.addEventListener('dragover', keepBrowserOnPage);
    window.addEventListener('drop', keepBrowserOnPage);

    this.dispose = () => {
        disposed = true;
        poller.stop();
        guard.dispose();
        window.removeEventListener('dragover', keepBrowserOnPage);
        window.removeEventListener('drop', keepBrowserOnPage);
    };

    const initialise = async () => {
        if (!runId) {
            self.error(errorText('gone'));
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

ko.components.register('mf-files-step', {
    viewModel: viewModel,
    template: mfStepTemplate,
});

export default viewModel;
