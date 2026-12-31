/**
 * Analysis campaign workflow, step 5 (Review and create).
 *
 * The dry run of what the campaign would create, « Create », the progress of
 * the write with stop, resume and retry, then what was announced against what
 * was written. The dry run is asked once on entering the step in `review`
 * and again only after an answer on the files an Analysis already holds; in
 * any other state the run is read and the stored numbers stand in. The
 * poller of `utils/measurement-files/poll` follows a writing run and the rows
 * are read again only when their per-state counts change. Output: the history
 * value `{run_id, announced, started_at}`, saved when the write (or a retry)
 * is accepted. Decisions live in `utils/analysis-campaign/plan`.
 */
import ko from "knockout";
import arches from "arches";
import { createCampaignApi } from "utils/analysis-campaign/api";
import {
    ROWS_PAGE,
    announced,
    announcedOf,
    blockerGroups,
    canCreate,
    compare,
    createConfirmText,
    createLabel,
    createValue,
    differenceRows,
    goToLabel,
    heldQuestion,
    heldText,
    isStopped,
    moreText,
    nothingText,
    planMetrics,
    publicNotice,
    barOf,
    rowLines,
    stateNote,
    statusTitle,
    STOPPED_SENTENCE,
    uncheckedText,
    visibilityText,
    warningLines,
} from "utils/analysis-campaign/plan";
import { campaignStoreFor } from "utils/analysis-campaign/run-store";
import { stepComplete, writeProgress } from "utils/analysis-campaign/run";
import { createAlertOf } from "utils/measurement-files/alerts";
import { t } from "utils/i18n";
import {
    campaignErrorText,
    undoFailedText,
} from "utils/analysis-campaign/messages";
import {
    canRetry,
    clockText,
    failureLine,
    startedAtOf,
    stoppedNote,
} from "utils/measurement-files/run-step";
import { phase as phaseOf } from "utils/measurement-files/run-state";
import { createStepErrors } from "views/components/workflows/measurement-files-workflow/mf-step-errors";
import { persistValue } from "utils/measurement-files/step-state";
import { stepNameOf } from "utils/measurement-files/steps";
import { createWriteDriver } from "utils/measurement-files/write-driver";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-create-step.htm";

/** Consecutive reads of a delete with the same row counts before the report is asked (the poller reads once at start). */
const STEADY_READS = 2;

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    const runId = ko.unwrap(form?.workflowId);
    const store = campaignStoreFor(params, runId, () =>
        createCampaignApi({
            transactionReverseUrl: arches.urls.transaction_reverse,
        }),
    );
    const api = store.api;
    const keys = store.keys;
    let disposed = false;
    let loads = 0;
    let seen = null;

    this.complete = form?.complete || ko.observable(false);
    this.ready = ko.observable(false);
    const errors = createStepErrors();
    const pollError = errors.poll;
    this.error = errors.error;
    this.canDismiss = errors.canDismiss;
    this.dismissError = errors.dismiss;
    this.busy = ko.observable(false);
    this.phase = ko.observable("review");
    this.run = ko.observable(null);
    this.plan = ko.observable(null);
    this.rows = ko.observable([]);
    this.held = ko.observable(null);
    this.report = ko.observable(null);
    this.stopRequested = ko.observable(false);
    this.nothing = ko.observable(false);
    this.shown = ko.observable(ROWS_PAGE);
    this.now = ko.observable(Date.now());
    const saved = () => (form?.savedData ? form.savedData() : null);
    this.startedAt = ko.observable(startedAtOf(saved()));
    this.before = ko.observable(announcedOf(saved()));

    const counts = () => (self.plan() && self.plan().counts) || {};
    this.undoFailed = ko.observable(false);
    this.note = ko.pureComputed(() =>
        self.undoFailed() && self.phase() === "undoing"
            ? { text: undoFailedText(), step: null }
            : stateNote(self.run()),
    );
    this.progress = ko.pureComputed(() => writeProgress(self.run()));
    this.stopped = ko.pureComputed(() =>
        isStopped(self.phase(), self.progress()),
    );
    this.failedCount = ko.pureComputed(() =>
        Math.max(
            self.progress().failed,
            (self.report() && self.report().failed) || 0,
        ),
    );
    this.showPlan = ko.pureComputed(
        () => self.phase() === "review" && !self.note() && !!self.plan(),
    );
    this.showProgress = ko.pureComputed(
        () =>
            !self.note() &&
            (self.phase() === "writing" || self.phase() === "written"),
    );
    this.writing = ko.pureComputed(() => self.phase() === "writing");
    this.written = ko.pureComputed(() => self.phase() === "written");
    this.metrics = ko.pureComputed(() => planMetrics(counts()));
    this.unchecked = ko.pureComputed(() => counts().zones_unchecked || 0);
    this.uncheckedText = ko.pureComputed(() => uncheckedText(self.unchecked()));
    this.blockers = ko.pureComputed(() =>
        blockerGroups(self.plan(), self.rows()),
    );
    this.warnings = ko.pureComputed(() => warningLines(self.plan()));
    this.differences = ko.pureComputed(() =>
        differenceRows(self.plan(), self.rows()),
    );
    this.heldText = ko.pureComputed(() =>
        self.held() ? heldText(self.held().count) : "",
    );
    this.visibility = ko.pureComputed(() =>
        visibilityText(self.run() && self.run().options),
    );
    this.publicLine = ko.pureComputed(() => {
        const notice = publicNotice(self.plan());
        return notice ? notice.text : "";
    });
    this.can = ko.pureComputed(() => canCreate(counts()));
    this.refused = ko.pureComputed(() => !self.can().ok || self.nothing());
    this.refusal = ko.pureComputed(() =>
        self.can().ok && !self.nothing() ? "" : nothingText(),
    );
    this.createText = ko.pureComputed(() =>
        createLabel(self.stopped(), counts()),
    );
    this.title = ko.pureComputed(() =>
        statusTitle({
            phase: self.phase(),
            stopped: self.stopped(),
            stopRequested: self.stopRequested(),
            writing: self.run() && self.run().phase,
            failed: self.failedCount() > 0,
        }),
    );
    this.stoppedNote = ko.pureComputed(() =>
        self.stopped() ? stoppedNote(self.progress(), STOPPED_SENTENCE) : "",
    );
    this.clock = ko.pureComputed(() => clockText(self.startedAt(), self.now()));
    this.bar = ko.pureComputed(() => barOf(self.progress()));
    this.failures = ko.pureComputed(() =>
        failureLine({ ...self.progress(), failed: self.failedCount() }),
    );
    this.canRetry = ko.pureComputed(() =>
        canRetry(self.phase(), { failed: self.failedCount() }),
    );
    this.lines = ko.pureComputed(() =>
        rowLines(
            self.phase() === "review" ? self.plan() : null,
            self.rows(),
            self.run(),
        ),
    );
    this.visibleLines = ko.pureComputed(() =>
        self.lines().slice(0, self.shown()),
    );
    this.more = ko.pureComputed(() =>
        Math.max(self.lines().length - self.shown(), 0),
    );
    this.moreText = ko.pureComputed(() => moreText(self.more()));
    this.compareLines = ko.pureComputed(() =>
        self.written() && self.report() && self.before()
            ? compare(self.before(), self.report())
            : [],
    );
    this.goToLabel = goToLabel;
    this.summaryStep = stepNameOf("summary", "ac");

    this.goTo = (step) => {
        if (step && params.goToStep) params.goToStep(step);
    };
    this.showMore = () => self.shown(self.shown() + ROWS_PAGE);

    const setError = (text) => errors.action(text);

    const updateComplete = () => {
        if (!form) return;
        self.complete(
            self.phase() === "gone"
                ? false
                : stepComplete("create", self.run()),
        );
    };

    const fail = (error) => {
        errors.fail(error, {
            onGone: () => {
                if (form) self.complete(false);
                self.phase("gone");
            },
        });
    };

    const rowsKey = keys.rows("all");
    const filesKey = keys.files("all", "all");

    const readRows = async () => {
        const answer = await store.memo(rowsKey, () => api.rows(runId));
        return (answer && answer.rows) || [];
    };
    const readHeld = async (plan) =>
        plan.counts && plan.counts.files > 0
            ? heldQuestion(
                  await store.memo(filesKey, () => api.allFiles(runId)),
              )
            : null;

    const loadFailure = async (error) => {
        if (error && error.reason === "gone") {
            fail(error);
            return;
        }
        try {
            applyRun(await store.run({ fresh: true }));
        } catch {
            /* the refusal below is shown whatever the re-read says */
        }
        setError(campaignErrorText(error));
    };

    const loadReview = async () => {
        const token = ++loads;
        try {
            const [plan, rows] = await Promise.all([
                store.memo(keys.plan, () => api.plan(runId)),
                readRows(),
            ]);
            const held = await readHeld(plan);
            if (disposed || token !== loads) return;
            self.plan(plan);
            self.rows(rows);
            self.held(held);
            self.nothing(false);
        } catch (error) {
            if (!disposed && token === loads) await loadFailure(error);
        }
    };

    const refreshRows = async () => {
        store.drop(rowsKey);
        try {
            const rows = await readRows();
            if (!disposed) self.rows(rows);
        } catch (error) {
            if (!disposed) pollError(campaignErrorText(error));
        }
    };

    const loadReport = async () => {
        try {
            const answer = await store.memo(keys.report, () =>
                api.report(runId),
            );
            if (!disposed) self.report((answer && answer.report) || null);
        } catch (error) {
            if (!disposed) pollError(campaignErrorText(error));
        }
    };

    const follow = (next, key) => {
        const before = seen;
        seen = { phase: next, key };
        if (before === null) return;
        if (next === before.phase) {
            if (key !== before.key) refreshRows();
            return;
        }
        if (next === "review") {
            self.report(null);
            loadReview();
        } else if (next === "written") {
            refreshRows();
            loadReport();
        } else if (next === "writing") {
            refreshRows();
        }
    };

    /**
     * A delete whose row counts did not move for `STEADY_READS` reads asks the report once: failures
     * left mean it stays `undoing` until a new delete, and the note says so.
     * The run is still followed, a delete that resumes moves the counts again.
     */
    let asking = false;
    const checkUndo = async () => {
        if (asking) return;
        asking = true;
        try {
            const answer = await api.report(runId);
            const failed = answer && answer.report && answer.report.failed;
            if (disposed || self.phase() !== "undoing" || !(failed > 0)) {
                return;
            }
            self.undoFailed(true);
        } catch {
            /* the next read of the run asks again */
        } finally {
            asking = false;
        }
    };

    let undoKey = null;
    let steady = 0;
    const followUndo = (next, run) => {
        const key = next === "undoing" ? JSON.stringify(run.rows || {}) : null;
        steady = key !== null && key === undoKey ? steady + 1 : 0;
        undoKey = key;
        if (steady === 0) self.undoFailed(false);
        else if (steady >= STEADY_READS && !self.undoFailed()) checkUndo();
    };

    const applyRun = (run) => {
        const next = phaseOf(run);
        followUndo(next, run);
        if (next) self.phase(next);
        self.run(run);
        if (next !== "writing") self.stopRequested(false);
        self.now(Date.now());
        updateComplete();
        if (next) follow(next, JSON.stringify(run.rows || {}));
    };

    const persist = (startedAt) => {
        self.startedAt(startedAt);
        if (!form || !form.value) return;
        const before = self.before() || announced(counts());
        self.before(before);
        persistValue(form, createValue(runId, before, startedAt));
    };

    const driver = createWriteDriver({
        store,
        current: () => self.phase(),
        busy: self.busy,
        applyRun,
        setError,
        hint: (error) => {
            if (error && error.reason === "nothing_to_write") {
                self.nothing(true);
            }
            return { text: campaignErrorText(error), step: null };
        },
        fail,
        pollError,
        accepted: (answer, restart) => {
            if (phaseOf(answer)) self.phase(phaseOf(answer));
            self.run({ ...(self.run() || {}), ...answer });
            self.stopRequested(Boolean(answer.stop_requested));
            if (restart) {
                persist(
                    restart === "keep"
                        ? self.startedAt() || new Date().toISOString()
                        : new Date().toISOString(),
                );
            }
            updateComplete();
            if (self.phase() === "writing") self.now(Date.now());
        },
    });
    const send = driver.send;

    // Without the page's alert (a step shown alone) the write goes ahead.
    const confirmWrite = (text) => {
        const pageVm = params.pageVm;
        if (!pageVm || !pageVm.alert || !form || !form.AlertViewModel) {
            return Promise.resolve(true);
        }
        return createAlertOf({
            AlertViewModel: form.AlertViewModel,
            show: (alert) => pageVm.alert(alert),
            title: t("acCreateConfirmTitle", "Create the campaign?"),
        })("ep-alert-red", text, true);
    };

    let confirming = false;
    this.create = async () => {
        if (self.refused() || confirming) return undefined;
        const question = self.stopped() ? null : createConfirmText(counts());
        if (question) {
            confirming = true;
            try {
                if (!(await confirmWrite(question))) return undefined;
            } finally {
                confirming = false;
            }
        }
        return send(api.write, { restart: "keep" });
    };
    this.retry = () => send(api.retry, { restart: "new" });
    this.stop = () => {
        if (self.stopRequested()) return undefined;
        return send(api.stop, { restart: false });
    };

    this.decide = async (action) => {
        const held = self.held();
        if (self.busy() || !held) return;
        self.busy(true);
        setError(null);
        try {
            await api.decideFiles(runId, action, held.ids);
            await loadReview();
        } catch (error) {
            await loadFailure(error);
        } finally {
            self.busy(false);
        }
    };
    this.add = () => self.decide("add");
    this.leave = () => self.decide("aside");

    this.dispose = () => {
        disposed = true;
        driver.poller.stop();
    };

    const initialise = async () => {
        if (!runId) {
            setError(campaignErrorText("gone"));
            return;
        }
        try {
            const run = await store.run();
            applyRun(run);
            const now = self.phase();
            if (now === "review" && !self.note()) await loadReview();
            if (now === "writing" || now === "undoing") {
                driver.poller.start();
                await refreshRows();
            }
            if (now === "written") {
                await Promise.all([refreshRows(), loadReport()]);
            }
        } catch (error) {
            fail(error);
        }
        self.ready(true);
    };

    initialise();
};

ko.components.register("ac-create-step", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
