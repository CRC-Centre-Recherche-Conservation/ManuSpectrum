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
import { countByFormat } from "utils/measurement-files/recognised";
import { conflictHint } from "utils/measurement-files/review-step";
import { stepNameOf } from "utils/measurement-files/steps";
import {
    allWritten,
    blockedNotice,
    canRetry,
    clockText,
    executeLabel,
    failureLine,
    formatLines,
    isBusy,
    isResume,
    progressView,
    railText,
    recapMetrics,
    recentView,
    runValue,
    showProgress,
    showRun,
    startedAtOf,
    statusTitle,
    stoppedNote,
} from "utils/measurement-files/run-step";
import { KEYS, storeFor } from "utils/measurement-files/run-store";
import { persistValue } from "utils/measurement-files/step-state";
import {
    canExecute,
    phase as phaseOf,
    stepComplete,
    writeProgress,
} from "utils/measurement-files/run-state";
import mfStepTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-run-step.htm";

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    const runId = ko.unwrap(form?.workflowId);
    const store = storeFor(params, runId, () =>
        createApi({ transactionReverseUrl: arches.urls.transaction_reverse }),
    );
    const api = store.api;
    let disposed = false;

    this.complete = form?.complete || ko.observable(false);
    this.ready = ko.observable(false);
    const actionError = ko.observable(null);
    const pollError = ko.observable(null);
    // A failed poll shows until the next poll succeeds; an action's error until the next action.
    this.error = ko.pureComputed(() => actionError() || pollError());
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
    this.railText = ko.pureComputed(() =>
        railText((self.summary() && self.summary().planned) || {}),
    );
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
    this.showRun = ko.pureComputed(() => showRun(self.phase()));
    this.showProgress = ko.pureComputed(() => showProgress(self.phase()));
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
    this.canRetry = ko.pureComputed(() =>
        canRetry(self.phase(), self.progress()),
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
    this.allWritten = ko.pureComputed(() =>
        allWritten(self.phase(), self.progress()),
    );
    this.formatLines = ko.pureComputed(() => formatLines(self.formats()));

    const setError = (text, step = null) => {
        actionError(text);
        self.backStep(step);
    };

    this.goTo = (step) => {
        if (step && params.goToStep) params.goToStep(stepNameOf(step));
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
        const rows = await store.memo(KEYS.ready, () =>
            api.allItems(runId, { decision: "ready" }),
        );
        if (!disposed) self.formats(countByFormat(rows));
    };

    const persist = (startedAt) => {
        self.startedAt(startedAt);
        if (!form || !form.value) return;
        persistValue(form, runValue(runId, startedAt));
    };

    const poller = createPoller({
        tick: () => store.run({ fresh: true }),
        onUpdate: (run) => {
            pollError(null);
            applyRun(run);
        },
        onError: (error) => {
            if (error && error.reason === "gone") fail(error);
            else pollError(errorText(error));
        },
        isDone: (run) => !isBusy(phaseOf(run)),
    });

    const failure = async (error) => {
        if (error && error.reason === "gone") {
            fail(error);
            return;
        }
        try {
            applyRun(await store.run({ fresh: true }));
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
            store.forgetRun();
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
            const run = await store.run();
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
