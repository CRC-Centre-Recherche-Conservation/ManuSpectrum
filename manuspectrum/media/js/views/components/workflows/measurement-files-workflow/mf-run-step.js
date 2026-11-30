/**
 * Measurement files workflow, step 4 (Run).
 *
 * Recap of what the batch will add, « Run the batch », live progress, stop
 * and retry. State comes from `GET runs/<id>` alone (no `items`); the one
 * poller of `utils/measurement-files/poll` follows a writing run, and the
 * clock moves with its answers. Output: the history value
 * `{run_id, started_at}`, saved when the write (or a retry) is accepted.
 * Decisions live in `utils/measurement-files/`.
 */
import ko from "knockout";
import arches from "arches";
import { createApi } from "utils/measurement-files/api";
import { errorText, recapLines } from "utils/measurement-files/messages";
import { createPoller } from "utils/measurement-files/poll";
import { countByFormat, FORMAT_INFO } from "utils/measurement-files/recognised";
import { conflictHint } from "utils/measurement-files/review-step";
import {
    blockedNotice,
    clockText,
    executeLabel,
    failureLine,
    isResume,
    progressView,
    recapMetrics,
    recentView,
    runValue,
    startedAtOf,
    statusTitle,
    stoppedNote,
} from "utils/measurement-files/run-step";
import {
    canExecute,
    phase as phaseOf,
    stepComplete,
    writeProgress,
} from "utils/measurement-files/run-state";
import mfStepTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-run-step.htm";

const BUSY_PHASES = ["writing", "undoing", "preparing"];

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    const runId = ko.unwrap(form?.workflowId);
    const api = createApi({
        transactionReverseUrl: arches.urls.transaction_reverse,
    });
    let disposed = false;

    this.complete = form?.complete || ko.observable(false);
    this.ready = ko.observable(false);
    this.error = ko.observable(null);
    this.backStep = ko.observable(null);
    this.busy = ko.observable(false);
    this.phase = ko.observable("review");
    this.summary = ko.observable({});
    this.counts = ko.observable({});
    this.recent = ko.observableArray([]);
    this.readyToWrite = ko.observable(false);
    this.stopRequested = ko.observable(false);
    this.formats = ko.observableArray([]);
    this.now = ko.observable(Date.now());
    this.startedAt = ko.observable(
        startedAtOf(form?.savedData ? form.savedData() : null),
    );

    this.metrics = ko.pureComputed(() => recapMetrics(self.summary()));
    this.recap = ko.pureComputed(() =>
        recapLines((self.summary() && self.summary().planned) || {}),
    );
    this.can = ko.pureComputed(() =>
        canExecute({
            phase: self.phase(),
            readyToWrite: self.readyToWrite(),
            summary: self.summary(),
        }),
    );
    this.blocked = ko.pureComputed(() => blockedNotice(self.can()));
    this.showRun = ko.pureComputed(() => self.phase() === "review");
    this.showProgress = ko.pureComputed(
        () => self.phase() === "writing" || self.phase() === "written",
    );
    this.writing = ko.pureComputed(() => self.phase() === "writing");
    this.progress = ko.pureComputed(() =>
        writeProgress(self.summary(), self.counts()),
    );
    this.bar = ko.pureComputed(() => progressView(self.progress()));
    this.title = ko.pureComputed(() =>
        statusTitle({
            phase: self.phase(),
            stopRequested: self.stopRequested(),
        }),
    );
    this.clock = ko.pureComputed(() => clockText(self.startedAt(), self.now()));
    this.rows = ko.pureComputed(() => recentView(self.recent()));
    this.failures = ko.pureComputed(() => failureLine(self.progress()));
    this.canRetry = ko.pureComputed(
        () =>
            self.progress().failed > 0 &&
            (self.phase() === "written" || self.phase() === "review"),
    );
    this.resume = ko.pureComputed(() =>
        isResume(self.phase(), self.progress()),
    );
    this.executeText = ko.pureComputed(() => executeLabel(self.resume()));
    this.stopped = ko.pureComputed(() =>
        self.phase() === "written" || self.resume()
            ? stoppedNote(self.progress())
            : "",
    );
    this.allWritten = ko.pureComputed(
        () =>
            self.phase() === "written" &&
            self.progress().failed === 0 &&
            self.progress().total > 0 &&
            self.progress().done >= self.progress().total,
    );
    this.formatLines = ko.pureComputed(() =>
        self.formats().map(([format, count]) => ({
            label: FORMAT_INFO[format] ? FORMAT_INFO[format].label[1] : format,
            count,
        })),
    );

    const setError = (text, step = null) => {
        self.error(text);
        self.backStep(step);
    };

    this.goTo = (step) => {
        const workflow = params.pageVm;
        if (!step || !workflow || !workflow.steps) return;
        const target = workflow
            .steps()
            .find((s) => ko.unwrap(s.name) === `mf-${step}`);
        if (target) workflow.activeStep(target);
    };

    const updateComplete = () => {
        if (!form) return;
        self.complete(stepComplete("run", { phase: self.phase() }));
    };

    const applyRun = (run) => {
        const next = phaseOf(run);
        if (next) self.phase(next);
        self.summary(run.summary || {});
        self.counts(run.counts || {});
        self.recent(run.recent || []);
        self.readyToWrite(Boolean(run.ready_to_write));
        self.stopRequested(Boolean(run.stop_requested));
        self.now(Date.now());
        updateComplete();
    };

    const fail = (error) => {
        if (error && error.reason === "gone") {
            if (form) self.complete(false);
            self.phase("gone");
            setError(errorText("gone"));
        } else {
            setError(errorText(error));
        }
    };

    const loadFormats = async () => {
        const rows = await api.allItems(runId, { decision: "ready" });
        if (!disposed) self.formats(countByFormat(rows));
    };

    const persist = (startedAt) => {
        self.startedAt(startedAt);
        if (!form || !form.value) return;
        const value = runValue(runId, startedAt);
        form.value(value);
        if (form.setToWorkflowHistory) {
            form.setToWorkflowHistory("value", value);
        }
        if (form.savedData) form.savedData(value);
        if (form.dirty) form.dirty(false);
    };

    const poller = createPoller({
        tick: () => api.run(runId),
        onUpdate: applyRun,
        onError: (error) => fail(error),
        isDone: (run) => !BUSY_PHASES.includes(phaseOf(run)),
    });

    const failure = async (error) => {
        if (error && error.reason === "gone") {
            fail(error);
            return;
        }
        try {
            applyRun(await api.run(runId));
        } catch {
            /* the refusal below is shown whatever the re-read says */
        }
        const hint = conflictHint(error && error.reason, self.phase());
        setError(hint.text, hint.step);
        if (self.phase() === "writing") poller.start();
    };

    const send = async (call, { restart }) => {
        if (self.busy()) return;
        self.busy(true);
        setError(null);
        try {
            const answer = await call(runId);
            if (phaseOf(answer)) self.phase(phaseOf(answer));
            self.stopRequested(Boolean(answer.stop_requested));
            if (restart) {
                persist(
                    restart === "keep"
                        ? self.startedAt() || new Date().toISOString()
                        : new Date().toISOString(),
                );
            }
            updateComplete();
            if (self.phase() === "writing") {
                self.now(Date.now());
                poller.start();
            }
        } catch (error) {
            await failure(error);
        } finally {
            self.busy(false);
        }
    };

    this.execute = () => {
        if (!self.can().ok) return undefined;
        return send(api.write, { restart: "keep" });
    };
    this.retry = () => send(api.retry, { restart: "new" });
    this.stop = () => {
        if (self.stopRequested()) return undefined;
        return send(api.stop, { restart: false });
    };

    this.dispose = () => {
        disposed = true;
        poller.stop();
    };

    const initialise = async () => {
        if (!runId) {
            setError(errorText("gone"));
            return;
        }
        try {
            const run = await api.run(runId);
            applyRun(run);
            if (self.phase() === "writing") poller.start();
            if (["review", "writing", "written"].includes(self.phase())) {
                await loadFormats();
            }
        } catch (error) {
            fail(error);
        }
        self.ready(true);
    };

    initialise();
};

ko.components.register("mf-run-step", {
    viewModel: viewModel,
    template: mfStepTemplate,
});

export default viewModel;
