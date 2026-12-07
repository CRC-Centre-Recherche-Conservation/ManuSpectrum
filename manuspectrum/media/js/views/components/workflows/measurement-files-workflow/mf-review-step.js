/**
 * Measurement files workflow, step 3 (Review).
 *
 * Status line, causes to settle, the table of files with its groups, search
 * and bulk bar, the analysis picker and the name-code dictionary. Output: the
 * history value `{run_id, journal, last_id}`, saved from the decisions log
 * (`last_action`). Decisions live in `utils/measurement-files/`; the display
 * cell and its menu, the create-display panel, the preview eye and the
 * per-analysis view are bound here.
 */
import ko from "knockout";
import _ from "underscore";
import arches from "arches";
import { t, tv } from "utils/i18n";
import {
    ANALYSIS_FILTERS,
    afterLine,
    analysisRowView,
    filterAnalyses,
    filterCounts,
    filterLabel,
    searchAnalyses,
} from "utils/measurement-files/analyses-view";
import { createApi } from "utils/measurement-files/api";
import {
    actionBody,
    byAnalysis,
    causeList,
    unknownCodes,
} from "utils/measurement-files/causes";
import {
    applyParams,
    canPreview,
    displayCell,
    displayTargets,
    savedConfigId,
} from "utils/measurement-files/display-step";
import { createLatest } from "utils/measurement-files/document-step";
import {
    actionToast,
    errorText,
    notEditableText,
    notInReviewText,
    plural,
} from "utils/measurement-files/messages";
import { createRunPoller } from "utils/measurement-files/poll";
import {
    CHIPS,
    bulkState,
    chipCounts,
    chipKeep,
    groupRows,
    initialCollapsed,
    rowView,
    tableTokens,
    tokensTitle,
} from "utils/measurement-files/review-table";
import {
    afterText,
    analysisLabel,
    analysisTitle,
    causeOptions,
    causeRowView,
    chipLabel,
    codeChoices,
    codesView,
    conflictHint,
    decisionLines,
    decisionRowView,
    railLabel,
    removeAllAsk,
    removedToast,
    tabLabel,
    foldAll,
    groupCounts,
    groupSelection,
    groupTitle,
    hintText,
    itemsQuery,
    phaseNote,
    pruneSelection,
    readyText,
    reviewValue,
    runReset,
    sameFormatText,
    saveOutcome,
    savedMark,
    setAsideAllLabel,
    rowReason,
    statusLabel,
    toggleFold,
    rangeIds,
    toggleSelection,
    tokenTitle,
    unlockedRows,
    visibleGroups,
} from "utils/measurement-files/review-step";
import {
    labRows,
    labView,
    recognisedTable,
} from "utils/measurement-files/recognised";
import {
    editableIds,
    pencilLabel,
    showsPencil,
    techniqueTarget,
    techniqueToast,
} from "utils/measurement-files/technique";
import {
    nextHint,
    phase as phaseOf,
    prepareProgress,
    reviewBar,
    reviewDirty,
    stepComplete,
} from "utils/measurement-files/run-state";
import { pathOf } from "utils/measurement-files/paths";
import {
    createSerial,
    persistValue,
    whileSaving,
} from "utils/measurement-files/step-state";
import {
    askInPage,
    savedAlert,
    saveFailedAlert,
} from "utils/measurement-files/alerts";
import { KEYS, storeFor } from "utils/measurement-files/run-store";
import { getRendererConfig, invalidate } from "utils/renderer-cache";
import { XY_RENDERER_ID } from "views/components/plugins/importer-configuration";
import "views/components/related-instance-creator";
import "views/components/workflows/measurement-files-workflow/mf-analysis-picker";
import "views/components/workflows/measurement-files-workflow/mf-codes-dialog";
import "views/components/workflows/measurement-files-workflow/mf-display-create";
import "views/components/workflows/measurement-files-workflow/mf-display-menu";
import "views/components/workflows/measurement-files-workflow/mf-file-preview";
import "views/components/workflows/measurement-files-workflow/mf-state-binding";
import "views/components/workflows/measurement-files-workflow/mf-technique-picker";
import { createStepErrors } from "views/components/workflows/measurement-files-workflow/mf-step-errors";
import mfStepTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-review-step.htm";

const SEARCH_DELAY = 300;
const TOAST_MS = 7000;
const CAUSE_LIMIT = 5;
const WAITING_PHASES = ["collecting", "preparing"];
const TABLE_PHASES = ["review", "writing", "written", "undoing", "undone"];
let causesSeq = 0;

const viewModel = function (params) {
    const self = this;
    const form = params.form;
    const runId = ko.unwrap(form?.workflowId);
    const store = storeFor(params, runId, () =>
        createApi({ transactionReverseUrl: arches.urls.transaction_reverse }),
    );
    const api = store.api;
    const nextAll = createLatest();
    const nextTable = createLatest();
    const nextChoices = createLatest();
    let disposed = false;
    let analysesStale = false;
    const previewCache = new Map();
    let toastTimer = null;
    let autoOpened = false;

    this.complete = form?.complete || ko.observable(false);
    this.ready = ko.observable(false);
    const errors = createStepErrors();
    const actionError = errors.action;
    const pollError = errors.poll;
    this.error = errors.error;
    this.notice = ko.observable(null);
    this.backStep = ko.observable(null);
    this.busy = ko.observable(false);
    this.phase = ko.observable("review");
    this.review = ko.observable({});
    this.readyToWrite = ko.observable(false);
    this.last = ko.observable(null);
    this.saved = ko.pureComputed(() =>
        savedMark(form?.savedData ? form.savedData() : null),
    );
    this.prepared = ko.observable(null);
    this.causes = ko.observableArray([]);
    this.analyses = ko.observable({ analyses: [], hidden: 0, totals: {} });
    this.codes = ko.observable(codesView({}));
    this.tableRows = ko.observableArray([]);
    this.chip = ko.observable("all");
    this.cause = ko.observable("");
    this.search = ko.observable("");
    this.query = ko.observable("");
    this.group = ko.observable("");
    this.mode = ko.observable("file");
    this.collapsed = ko.observable(new Set());
    this.selected = ko.observable(new Set());
    this.showAllCauses = ko.observable(false);
    this.openCauses = ko.observable(new Set());
    this.decisions = ko.observableArray([]);
    this.decisionTotal = ko.observable(0);
    // Decisions up to a technique change stay: the server marks them `removable: false`.
    this.removableTotal = ko.pureComputed(
        () => self.decisions().filter((row) => row.removable !== false).length,
    );
    this.decisionsStale = ko.observable(false);
    this.decisionsRead = ko.observable(false);
    this.showAllDecisions = ko.observable(false);
    this.panelChoice = ko.observable(null);
    this.tabChoice = ko.observable(null);
    const seq = (causesSeq += 1);
    this.tabId = {
        settle: `mf-tab-settle-${seq}`,
        decisions: `mf-tab-decisions-${seq}`,
    };
    this.panelId = {
        settle: `mf-panel-settle-${seq}`,
        decisions: `mf-panel-decisions-${seq}`,
    };
    this.detailRows = ko.observable({});
    this.choices = ko.observable({});
    this.picker = ko.observable(null);
    this.techniquePicker = ko.observable(null);
    this.creator = ko.observable(null);
    this.dictionary = ko.observable(false);
    this.toast = ko.observable(null);
    this.displayAvailable = ko.observable(false);
    this.previewAvailable = ko.observable(true);
    this.configs = ko.observableArray([]);
    this.menu = ko.observable(null);
    this.createPanel = ko.observable(null);
    this.openPreview = ko.observable(null);
    this.analysisFilter = ko.observable("all");

    this.closed = ko.pureComputed(() => self.phase() !== "review");
    this.reading = ko.pureComputed(() => self.phase() === "preparing");
    this.shown = ko.pureComputed(() => TABLE_PHASES.includes(self.phase()));
    this.closedNote = ko.pureComputed(() => phaseNote(self.phase()));
    this.notReadyNote = ko.pureComputed(() =>
        self.phase() === "collecting"
            ? conflictHint(
                  {
                      reason: "run_not_in_review",
                      message: notInReviewText(),
                  },
                  "collecting",
              ).text
            : "",
    );
    this.dirty = ko.pureComputed(() => reviewDirty(self.saved(), self.last()));
    this.bar = ko.pureComputed(() => reviewBar(self.review()));
    this.readyLine = ko.pureComputed(() => readyText(self.bar()));
    this.afterLine = ko.pureComputed(() => {
        const totals = self.analyses().totals;
        return totals && totals.analyses !== undefined
            ? afterText(afterLine(totals))
            : "";
    });
    this.hint = ko.pureComputed(() => {
        const hint = nextHint(self.review(), self.closed());
        return {
            text: hintText(hint),
            ok: Boolean(hint && hint.kind === "done"),
        };
    });
    this.chips = CHIPS.map((key) => ({
        key,
        label: chipLabel(key),
        count: ko.pureComputed(() => chipCounts(self.review())[key]),
    }));
    this.causeLines = ko.pureComputed(() => {
        const list = causeList(self.causes(), {
            showAll: self.showAllCauses(),
            limit: CAUSE_LIMIT,
        });
        return {
            shown: list.shown.map(causeRowView),
            hiddenCount: list.hiddenCount,
        };
    });
    this.hasCauses = ko.pureComputed(() => self.causeLines().shown.length > 0);
    this.pendingCauses = ko.pureComputed(
        () => self.causes().filter((c) => c.pending > 0).length,
    );
    this.moreCausesText = ko.pureComputed(() =>
        plural(
            self.causeLines().hiddenCount,
            "mfCausesMore",
            "Show {n} other cause",
            "Show {n} other causes",
        ),
    );
    this.hasDecisions = ko.pureComputed(() => self.decisions().length > 0);
    this.blockShown = ko.pureComputed(
        () =>
            self.shown() &&
            !self.closed() &&
            (self.hasCauses() || self.hasDecisions()),
    );
    // Open on « To settle » while causes wait, else collapsed; the person's own choice wins.
    this.panelOpen = ko.pureComputed(() =>
        self.panelChoice() === null ? self.hasCauses() : self.panelChoice(),
    );
    this.activeTab = ko.pureComputed(
        () => self.tabChoice() || (self.hasCauses() ? "settle" : "decisions"),
    );
    this.tabSettle = ko.pureComputed(() =>
        tabLabel("settle", self.pendingCauses()),
    );
    this.tabDecisions = ko.pureComputed(() =>
        tabLabel("decisions", self.decisionTotal()),
    );
    this.railSettle = ko.pureComputed(() =>
        railLabel("settle", self.pendingCauses()),
    );
    this.railDecisions = ko.pureComputed(() =>
        railLabel("decisions", self.decisionTotal()),
    );
    this.decisionLines = ko.pureComputed(() =>
        decisionLines(
            self.decisions().map(decisionRowView),
            self.showAllDecisions(),
        ),
    );
    this.moreDecisionsText = ko.pureComputed(() =>
        plural(
            self.decisionLines().hiddenCount,
            "mfDecisionsMore",
            "Show the other decision",
            "Show the {n} others",
        ),
    );
    this.dictionaryText = ko.pureComputed(() =>
        tv("mfDictionaryLink", "Your dictionary ({n})", {
            n: self.codes().count,
        }),
    );
    this.setAsideAllText = ko.pureComputed(() =>
        setAsideAllLabel(self.review()),
    );
    this.readLine = ko.pureComputed(() => {
        const p = self.prepared();
        return p
            ? plural(
                  p.total,
                  "mfReadProgress",
                  "Reading: {done} / {n} file",
                  "Reading: {done} / {n} files",
                  { done: p.done },
              )
            : "";
    });
    this.readPercent = ko.pureComputed(() =>
        self.prepared() ? self.prepared().percent : 0,
    );
    this.readWidth = ko.pureComputed(() => `${self.readPercent()}%`);
    this.lastReadText = ko.pureComputed(() => {
        const p = self.prepared();
        return p && p.lastRead
            ? tv("mfLastRead", "Last read: {name}", { name: p.lastRead })
            : "";
    });
    this.fromAnalysis = t("mfFromAnalysis", "From the analysis");
    this.recognised = ko.observable(null);
    this.lab = ko.observableArray([]);
    this.recognisedOpen = ko.observable(false);
    this.recognisedId = `mf-recognised-${runId}`;
    this.frameId = `mf-review-frame-${runId}`;

    this.groups = ko.pureComputed(() =>
        groupRows(self.tableRows(), self.group()),
    );
    this.shownGroups = ko.pureComputed(() =>
        visibleGroups(self.groups(), self.collapsed()),
    );
    this.selectedRows = ko.pureComputed(() =>
        self.tableRows().filter((row) => self.selected().has(row.id)),
    );
    this.bulk = ko.pureComputed(() =>
        bulkState(self.selectedRows(), self.phase()),
    );
    this.bulkText = ko.pureComputed(() =>
        plural(
            self.bulk().count,
            "mfBulkSelected",
            "{n} file selected",
            "{n} files selected",
        ),
    );
    this.allSelected = ko.pureComputed(() => {
        const open = self.tableRows();
        if (!open.length) return "none";
        return groupSelection({ rows: open }, self.selected());
    });
    this.causeChip = ko.pureComputed(() => {
        const found = self.causes().find((c) => c.cause === self.cause());
        return found ? found.label : self.cause();
    });
    this.empty = ko.pureComputed(
        () => self.ready() && self.shown() && !self.tableRows().length,
    );

    this.analysisFilters = ANALYSIS_FILTERS.map((key) => ({
        key,
        label: filterLabel(key),
        count: ko.pureComputed(
            () => filterCounts(self.analyses().analyses || [])[key],
        ),
    }));
    this.analysisRows = ko.pureComputed(() =>
        filterAnalyses(
            searchAnalyses(self.analyses().analyses || [], self.query()),
            self.analysisFilter(),
        ).map(analysisRowView),
    );
    this.analysesShown = ko.pureComputed(() => {
        const totals = self.analyses().totals || {};
        return tv("mfAnalysesShown", "{n} of {total} analyses", {
            n: self.analysisRows().length,
            total: totals.analyses ?? self.analysisRows().length,
        });
    });
    this.noAnalysis = ko.pureComputed(
        () => self.ready() && !self.analysisRows().length,
    );

    // One view per table row per load or phase change, not one per binding.
    const tableViews = ko.pureComputed(
        () =>
            new Map(
                self
                    .tableRows()
                    .map((row) => [row, rowView(row, self.phase())]),
            ),
    );
    this.view = (row) => tableViews().get(row) || rowView(row, self.phase());
    this.cell = (row) => displayCell(row);
    this.canChoose = (row) =>
        self.displayAvailable() &&
        self.cell(row).choosable &&
        !self.view(row).locked;
    this.canPreview = canPreview;
    this.buttonLabel = (button) => t(button.label[0], button.label[1]);
    this.statusLabel = statusLabel;
    this.reasonOf = (row) => rowReason(row, self.view(row).status);
    this.causeOptions = ko.pureComputed(() => causeOptions(self.causes()));
    this.causeChoice = ko.pureComputed({
        read: () => self.cause(),
        write: (value) => {
            if ((value || "") !== self.cause()) showCause(value || "");
        },
    });
    this.sameFormatText = sameFormatText;
    this.tokenTitle = tokenTitle;
    this.tableTokens = tableTokens;
    this.tokensTitle = tokensTitle;
    this.analysisLabel = analysisLabel;
    this.familyCaption = t("mfFamilyCaption", "Family…");
    this.analysisTitle = analysisTitle;
    this.titleOf = (group) => groupTitle(group.key, self.group());
    this.countsOf = (group) => groupCounts(group);
    this.groupState = (group) => groupSelection(group, self.selected());
    this.rowState = (row) => (self.selected().has(row.id) ? "all" : "none");
    this.rowName = pathOf;
    this.selectLabel = (row) =>
        tv("mfSelectFile", "Select {name}", { name: row.name });
    this.foldLabel = (group) =>
        tv(
            group.folded ? "mfUnfoldGroup" : "mfFoldGroup",
            group.folded ? "Unfold {name}" : "Fold {name}",
            {
                name: self.titleOf(group),
            },
        );

    const choiceCells = {};
    this.choiceFor = (code) => {
        if (!choiceCells[code]) {
            choiceCells[code] = ko.pureComputed({
                read: () => self.choices()[code] || "",
                write: (value) =>
                    self.choices({ ...self.choices(), [code]: value }),
            });
        }
        return choiceCells[code];
    };
    this.canValidateCodes = ko.pureComputed(
        () => Object.keys(codeChoices(self.choices())).length > 0,
    );
    this.isOpen = (cause) => self.openCauses().has(cause);
    this.unknownOf = (cause) => unknownCodes(self.detailRows()[cause] || []);
    this.sameGroupsOf = (cause) => byAnalysis(self.detailRows()[cause] || []);

    const setError = (text, step = null) => {
        actionError(text);
        self.backStep(step);
    };

    const updateComplete = () => {
        if (!form) return;
        self.complete(
            stepComplete("review", {
                phase: self.phase(),
                readyToWrite: self.readyToWrite(),
                dirty: self.dirty(),
            }),
        );
    };

    const syncValue = () => {
        if (!form || !form.value) return;
        form.value(reviewValue(runId, self.last()));
    };

    const applyRun = (run) => {
        const next = phaseOf(run);
        if (next) self.phase(next);
        self.review((run.summary && run.summary.review) || {});
        self.readyToWrite(Boolean(run.ready_to_write));
        if (run.counts) self.prepared(prepareProgress(run.counts, run.recent));
    };

    const fail = (error) => {
        self.backStep(null);
        errors.fail(error, {
            onGone: () => {
                if (form) self.complete(false);
                self.phase("gone");
            },
        });
    };

    const loadTable = async () => {
        const mine = nextTable();
        const query = itemsQuery({
            chip: self.chip(),
            cause: self.cause(),
            q: self.query(),
            group: self.group(),
        });
        const answer = await store.memo(KEYS.table(JSON.stringify(query)), () =>
            api.reviewItems(runId, query),
        );
        if (!mine() || disposed) return;
        store.put(KEYS.last, answer.last_action ?? null);
        const rows = answer.items.filter(chipKeep(self.chip()));
        self.tableRows(rows);
        self.last(answer.last_action);
        self.selected(pruneSelection(self.selected(), rows));
    };

    const loadDetail = async (cause) => {
        const rows = await pendingRows();
        if (disposed) return;
        self.detailRows({
            ...self.detailRows(),
            [cause]: rows.filter((row) => row.cause === cause),
        });
    };

    const pendingRows = () =>
        store.memo(KEYS.pending, () =>
            api.allItems(runId, { decision: "pending" }),
        );

    const loadChoices = async () => {
        const mine = nextChoices();
        let answer = null;
        try {
            answer = await store.memo(KEYS.decisions, () =>
                api.decisions(runId),
            );
        } catch {
            /* the list is a help: the previous one stays, the panel says so */
        }
        if (!mine() || disposed) return;
        self.decisionsStale(answer === null);
        if (answer === null) return;
        self.decisionsRead(true);
        self.decisions(answer.decisions || []);
        self.decisionTotal(answer.total || 0);
    };

    const loadCodes = async ({ refresh = false } = {}) => {
        if (refresh) store.drop(KEYS.codes);
        self.codes(codesView(await store.memo(KEYS.codes, () => api.codes())));
    };

    const showCauses = (causes) => {
        // The filter goes with its last file.
        const dropped =
            self.cause() && !causes.some((c) => c.cause === self.cause());
        if (dropped) self.cause("");
        self.causes(causes);
        if (
            !autoOpened &&
            causes.some((c) => c.cause === "unknown_codes" && c.pending > 0)
        ) {
            autoOpened = true;
            self.openCauses(toggleFold(self.openCauses(), "unknown_codes"));
        }
        return dropped;
    };

    const loadAll = async ({ fresh = false } = {}) => {
        const mine = nextAll();
        if (fresh) store.drop("review:");
        analysesStale = false;
        previewCache.clear();
        const [run, causes, analyses] = await Promise.all([
            store.run(),
            store.memo(KEYS.causes, () => api.causes(runId)),
            store.memo(KEYS.analyses, () => api.analyses(runId)),
            loadTable(),
        ]);
        if (!mine() || disposed) return;
        applyRun(run);
        self.analyses(analyses);
        loadChoices();
        if (showCauses(causes)) await loadTable();
        await Promise.all([...self.openCauses()].map(loadDetail));
        self.collapsed(initialCollapsed(self.groups()));
        syncValue();
        updateComplete();
    };

    /** Reads the unfiltered table the step already asks for: no extra request on a first visit. */
    const loadRecognised = async () => {
        const query = itemsQuery({ chip: "all", cause: "", q: "", group: "" });
        const answer = await store.memo(KEYS.table(JSON.stringify(query)), () =>
            api.reviewItems(runId, query),
        );
        if (disposed) return;
        self.recognised(recognisedTable(answer.items));
        self.lab(labView(labRows(answer.items)));
    };

    const showRecognised = (open) => {
        self.recognisedOpen(open);
        if (open && !self.recognised()) {
            loadRecognised().catch((error) => setError(errorText(error)));
        }
    };

    this.toggleRecognised = () => showRecognised(!self.recognisedOpen());

    const loadAnalyses = async () => {
        analysesStale = false;
        const analyses = await store.memo(KEYS.analyses, () =>
            api.analyses(runId),
        );
        if (!disposed) self.analyses(analyses);
    };

    const applyDecision = async (answer) => {
        const mine = nextAll();
        store.drop("review:");
        store.forgetRun();
        store.put(KEYS.last, answer.last_action ?? null);
        store.put(KEYS.causes, answer.causes || []);
        previewCache.clear();
        self.last(answer.last_action);
        self.readyToWrite(Boolean(answer.ready_to_write));
        self.review(answer.review || {});
        showCauses(answer.causes || []);
        self.analyses({ ...self.analyses(), totals: answer.totals });
        analysesStale = true;
        loadChoices();
        await Promise.all([
            loadTable(),
            self.mode() === "analysis" ? loadAnalyses() : null,
            ...[...self.openCauses()].map(loadDetail),
        ]);
        if (!mine() || disposed) return;
        self.collapsed(initialCollapsed(self.groups()));
        syncValue();
        updateComplete();
    };

    const reload = async () => {
        try {
            await loadAll({ fresh: true });
        } catch (error) {
            fail(error);
        }
    };

    const reloadTable = async () => {
        try {
            await loadTable();
        } catch (error) {
            fail(error);
        }
    };

    const failure = async (error) => {
        if (error && error.reason === "gone") {
            fail(error);
            return errorText(error);
        }
        try {
            applyRun(await store.run({ fresh: true }));
        } catch {
            /* the refusal below is shown whatever the re-read says */
        }
        const refined = conflictHint(error, self.phase());
        // Not a failure: a short message, gone by itself.
        const unchanged = Boolean(error) && error.reason === "nothing_changed";
        setError(unchanged ? null : refined.text, refined.step);
        await reload();
        if (unchanged) showToast(refined.text, false);
        return refined.text;
    };

    const showToast = (text, undoable, decision = null) => {
        if (toastTimer) clearTimeout(toastTimer);
        self.toast({ text, undoable, decision });
        toastTimer = setTimeout(() => {
            toastTimer = null;
            self.toast(null);
        }, TOAST_MS);
    };

    // A batch gone from the server leaves nothing behind its error.
    this.canDismiss = ko.pureComputed(
        () => Boolean(actionError()) && actionError() !== errorText("gone"),
    );
    this.dismissError = () => {
        setError(null);
        keepFocus();
    };

    const serial = createSerial();
    const performNow = async (action, ids, actionParams, scope = {}) => {
        if (self.closed()) return { ok: false };
        self.busy(true);
        setError(null);
        self.notice(null);
        try {
            const answer = scope.cause
                ? await api.decideCause(
                      runId,
                      action,
                      scope.cause,
                      actionParams,
                  )
                : scope.allPending
                  ? await api.setAsideAllPending(runId)
                  : await api.decide(runId, action, ids, actionParams);
            showToast(
                scope.toast || actionToast(action, answer),
                true,
                answer.last_action,
            );
            await applyDecision(answer);
            if (action === "validate_codes") await loadCodes({ refresh: true });
            return { ok: true };
        } catch (error) {
            return { ok: false, text: await failure(error) };
        } finally {
            self.busy(false);
        }
    };

    const perform = (action, ids, actionParams = {}, scope = {}) =>
        serial.run(() => performNow(action, ids, actionParams, scope));

    const inFrame = (selector) =>
        document.getElementById(self.frameId)?.querySelector(selector);

    // A button that goes or is disabled drops the focus: back to the decisions, else to the search.
    const keepFocus = () => {
        if (document.activeElement !== document.body) return;
        const tab = self.activeTab();
        (
            inFrame(`.mf-tab-${tab}`) ||
            inFrame(`.mf-rail-${tab}`) ||
            inFrame(".mf-searchbox input")
        )?.focus();
    };

    const focusSoon = (selector) =>
        ko.tasks.schedule(() => inFrame(selector)?.focus());

    this.openPanel = (tab) => {
        self.panelChoice(true);
        self.tabChoice(tab);
        focusSoon(`.mf-tab-${tab}`);
    };
    this.collapsePanel = () => {
        const tab = self.activeTab();
        self.panelChoice(false);
        focusSoon(`.mf-rail-${tab}`);
    };
    this.selectTab = (tab) => self.tabChoice(tab);
    // A panel that closes by itself takes its focus with it: the rail takes it back.
    self.panelOpen.subscribe((open) => {
        if (open) return;
        ko.tasks.schedule(() => {
            if (disposed || document.activeElement !== document.body) return;
            inFrame(`.mf-rail-${self.activeTab()}`)?.focus();
        });
    });

    const TABS = ["settle", "decisions"];
    this.onTabKey = (data, event) => {
        const at = TABS.indexOf(self.activeTab());
        const next = {
            ArrowRight: (at + 1) % TABS.length,
            ArrowLeft: (at + TABS.length - 1) % TABS.length,
            Home: 0,
            End: TABS.length - 1,
        }[event.key];
        if (next === undefined) return true;
        self.tabChoice(TABS[next]);
        inFrame(`.mf-tab-${TABS[next]}`)?.focus();
        return false;
    };

    const undoNow = async (target, toast) => {
        if (self.closed() || !self.last()) return;
        self.busy(true);
        setError(null);
        try {
            const answer = await api.undoDecision(runId, target);
            showToast(
                removedToast({
                    ...toast,
                    count: answer.undone_count,
                    dropped: answer.dropped || 0,
                    asked: answer.asked_again || 0,
                }),
                false,
            );
            await applyDecision(answer);
        } catch (error) {
            self.dismissToast();
            await failure(error);
        } finally {
            self.busy(false);
        }
        keepFocus();
    };

    // The toast's « Remove »: the decision it describes, never the newest one at click time.
    this.undoLast = () =>
        serial.run(() => {
            const decision = self.toast() && self.toast().decision;
            if (!decision) return undefined;
            const view = decisionRowView({
                ...decision,
                names: [],
                analysis: null,
            });
            return undoNow(
                { decision: decision.id, last: decision.id },
                { view },
            );
        });

    const confirmed = async (question, title) => {
        if (await askInPage(params, title, question)) return true;
        keepFocus();
        return false;
    };

    this.removeDecision = async (view) => {
        if (self.busy() || self.closed()) return;
        const rows = self.decisions();
        if (!rows.some((row) => row.id === view.id)) return;
        await serial.run(() =>
            undoNow({ decision: view.id, last: rows[0].id }, { view }),
        );
    };

    this.removeAll = async () => {
        const rows = self.decisions();
        if (self.busy() || self.closed() || self.removableTotal() < 2) return;
        const title = t("mfRemoveAllTitle", "Remove all the decisions");
        const question = removeAllAsk(self.removableTotal());
        if (!(await confirmed(question, title))) return;
        await serial.run(() =>
            undoNow({ all: true, last: rows[0].id }, { all: true }),
        );
    };

    this.dismissToast = () => {
        if (toastTimer) clearTimeout(toastTimer);
        toastTimer = null;
        self.toast(null);
    };

    const withBusy = async (work) => {
        if (self.busy()) return null;
        self.busy(true);
        try {
            return await work();
        } catch (error) {
            await failure(error);
            return null;
        } finally {
            self.busy(false);
        }
    };

    this.canCreate = ko.pureComputed(
        () => Boolean(self.analyses().create) && !self.closed(),
    );

    const focusBack = (opener) => {
        if (opener && opener.isConnected) opener.focus();
        else keepFocus();
    };

    // Arches' own panel saves the tiles; this only reopens the picker on the result.
    const openCreator = ({ targets, onPick, opener, resourceid }) => {
        const offer = self.analyses().create;
        if (!offer || self.closed()) return;
        const panel = {
            graphid: offer.graph_id,
            graphName: offer.name,
            complete: ko.observable(false),
            resourceid: ko.observable(resourceid),
            tileid: ko.observable(),
        };
        let done = false;
        panel.complete.subscribe(async (finished) => {
            if (!finished || done) return;
            done = true;
            const made = panel.resourceid();
            self.creator(null);
            if (!made) {
                focusBack(opener);
                return;
            }
            store.drop("review:");
            let refreshError = null;
            try {
                const analyses = await api.analyses(runId, { refresh: made });
                store.put(KEYS.analyses, analyses);
                if (disposed) return;
                self.analyses(analyses);
            } catch (error) {
                refreshError = errorText(error);
            }
            openPicker(
                targets,
                onPick,
                opener,
                refreshError ? { error: refreshError } : { focusId: made },
            );
        });
        self.creator(panel);
        ko.tasks.schedule(() =>
            document
                .getElementById(self.frameId)
                ?.closest(".mf-review-root")
                ?.querySelector(".create-resource-instance-card-component")
                ?.focus(),
        );
    };

    // Escape closes the panel as its own close button does.
    this.onCreatorKey = (data, event) => {
        const panel = self.creator();
        if (event.key !== "Escape" || !panel || event.defaultPrevented) {
            return true;
        }
        panel.complete(true);
        return false;
    };

    const openPicker = (targets, onPick, opener, extra = {}) => {
        const again = { targets, onPick, opener };
        self.picker({
            api,
            runId,
            targets,
            onPick,
            opener,
            create: self.analyses().create || null,
            hasProject: Boolean(self.analyses().project),
            onCreate: () => openCreator(again),
            onReopen: (resourceid) => openCreator({ ...again, resourceid }),
            onClose: () => self.picker(null),
            ...extra,
        });
    };

    const assignTo = (rows) => (analysisId) =>
        perform(
            "assign",
            rows.map((row) => row.id),
            { analysis_id: analysisId },
        );

    const techniqueIds = ko.pureComputed(() => editableIds(self.analyses()));
    this.canChangeTechnique = (row) =>
        showsPencil(row, techniqueIds(), self.view(row).locked);
    this.pencilLabel = pencilLabel;

    /** Reads the analyses again (the technique held now and the list come from it), then opens the picker. */
    this.changeTechnique = async (analysisId, event) => {
        if (self.closed()) return;
        const opener = event && event.currentTarget;
        const fresh = await withBusy(() => api.analyses(runId));
        if (!fresh || disposed) return;
        store.put(KEYS.analyses, fresh);
        self.analyses(fresh);
        const card = (fresh.analyses || []).find((a) => a.id === analysisId);
        if (!card || card.technique_editable !== true) {
            setError(notEditableText());
            return;
        }
        self.techniquePicker({
            analysis: techniqueTarget(card),
            techniques: fresh.techniques || [],
            opener,
            onPick: (technique, label) =>
                perform(
                    "technique",
                    [],
                    { analysis_id: card.id, technique },
                    { toast: techniqueToast(card.name, label) },
                ),
            onClose: () => self.techniquePicker(null),
        });
    };

    this.pickRow = (row, event) =>
        openPicker([row], assignTo([row]), event && event.currentTarget);

    this.bulkAssign = () => {
        const rows = unlockedRows(self.selectedRows(), self.view);
        openPicker(rows, assignTo(rows));
    };
    const bulkAct = async (action) => {
        const ids = unlockedRows(self.selectedRows(), self.view).map(
            (row) => row.id,
        );
        const result = await perform(action, ids);
        if (result.ok) self.selected(new Set());
    };
    this.bulkValidate = () => bulkAct("validate");
    this.bulkSetAside = () => bulkAct("set_aside");
    this.bulkRestore = () => bulkAct("restore_proposal");
    const idsOf = (rows) => rows.map((row) => row.id);

    const loadConfigs = async () => {
        const answer = await getRendererConfig(XY_RENDERER_ID);
        if (disposed) return;
        self.configs(answer.configs || []);
        self.displayAvailable(true);
    };

    const refreshConfigs = () => {
        invalidate(XY_RENDERER_ID);
        return loadConfigs();
    };

    const applySaved = async (rows, saved) => {
        const id = savedConfigId(saved);
        if (!id) return;
        try {
            await refreshConfigs();
        } catch {
            setError(
                t("mfDisplaysFailed", "The displays could not be loaded."),
            );
            return;
        }
        await perform("apply_display", idsOf(rows), applyParams(id));
    };

    const openCreate = (rows, name) => {
        self.menu(null);
        self.createPanel({
            initialName: name,
            count: rows.length,
            onSaved: (saved) => applySaved(rows, saved),
            onClose: () => self.createPanel(null),
        });
    };

    this.chooseDisplay = (rows, event) => {
        const targets = unlockedRows(displayTargets(rows), self.view);
        if (!targets.length || !self.displayAvailable()) return;
        const trigger = event && event.currentTarget;
        self.createPanel(null);
        self.menu({
            configs: self.configs(),
            rows: targets,
            tableRows: self.tableRows(),
            trigger,
            onApply: (choice) =>
                perform("apply_display", idsOf(targets), applyParams(choice)),
            onCreate: (name) => openCreate(targets, name),
            onClose: () => self.menu(null),
        });
    };
    this.chooseRowDisplay = (row, event) => self.chooseDisplay([row], event);
    this.bulkDisplay = (data, event) =>
        self.chooseDisplay(self.selectedRows(), event);

    this.togglePreview = (row) =>
        self.openPreview(self.openPreview() === row.id ? null : row.id);
    // The button goes with the preview: the focus returns to the row's eye.
    this.closePreview = (row, event) => {
        const eye = event.target
            .closest("tr")
            .previousElementSibling?.querySelector(".mf-eye");
        self.openPreview(null);
        eye?.focus();
    };
    const previewAnswer = (id) => {
        if (!previewCache.has(id)) {
            previewCache.set(
                id,
                api.preview(runId, id).catch((error) => {
                    previewCache.delete(id);
                    throw error;
                }),
            );
        }
        return previewCache.get(id);
    };

    this.previewParams = (row) => ({
        load: () => previewAnswer(row.id),
        row,
        configs: self.configs(),
        canChange: self.canChoose(row),
        onChoose: (event) => self.chooseDisplay([row], event),
        onCreate: () => openCreate([row], ""),
    });

    this.pickIncoming = async (file, event) => {
        const opener = event && event.currentTarget;
        if (self.closed()) return;
        let row = self.tableRows().find((item) => item.id === file.id);
        if (!row) {
            const rows = await withBusy(() =>
                store.memo(KEYS.allItems, () => api.allItems(runId)),
            );
            row = rows && rows.find((item) => item.id === file.id);
        }
        if (!row || self.view(row).locked) return;
        openPicker([row], assignTo([row]), opener);
    };
    this.clearSelection = () => self.selected(new Set());

    this.onCauseButton = async (view, button, clicked) => {
        const event = { currentTarget: clicked && clicked.currentTarget };
        if (button.kind === "create") {
            const rows = await withBusy(() => pendingRows());
            if (!rows) return;
            const targets = rows.filter((row) => row.cause === view.cause);
            openCreator({
                targets,
                onPick: assignTo(targets),
                opener: event.currentTarget,
            });
        } else if (button.kind === "analysis" || button.kind === "display") {
            const rows = await withBusy(() => pendingRows());
            if (!rows) return;
            const targets = rows.filter((row) => row.cause === view.cause);
            if (button.kind === "analysis") {
                openPicker(targets, assignTo(targets), event.currentTarget);
            } else {
                self.chooseDisplay(targets, event);
            }
        } else if (button.kind === "codes") {
            const body = actionBody(button, [], codeChoices(self.choices()));
            const result = await perform(
                body.action,
                body.item_ids,
                body.params,
            );
            if (result.ok) self.choices({});
        } else {
            await perform(button.action, [], button.params, {
                cause: view.cause,
            });
        }
    };

    this.setAsideAll = () => perform("set_aside", [], {}, { allPending: true });

    this.toggleCause = (view) => {
        const next = toggleFold(self.openCauses(), view.cause);
        self.openCauses(next);
        if (next.has(view.cause)) withBusy(() => loadDetail(view.cause));
    };

    // Every file of the cause, whatever the state shown before.
    const showCause = (cause) => {
        self.cause(cause);
        if (cause) {
            self.chip("all");
            self.setMode("file");
        }
        reloadTable();
    };
    this.seeCause = (view) => showCause(view.cause);
    this.clearCause = () => showCause("");
    this.setChip = (key) => {
        self.chip(key);
        reloadTable();
    };

    const applySearch = _.debounce((value) => {
        self.query(value);
        reloadTable();
    }, SEARCH_DELAY);
    this.search.subscribe(applySearch);
    this.group.subscribe(async () => {
        await reloadTable();
        self.collapsed(initialCollapsed(self.groups()));
    });

    this.setMode = (mode) => {
        self.mode(mode);
        if (mode === "analysis" && analysesStale) {
            withBusy(loadAnalyses);
        }
    };
    this.toggleGroupFold = (group) =>
        self.collapsed(toggleFold(self.collapsed(), group.key));
    this.foldEverything = () =>
        self.collapsed(foldAll(self.groups(), self.collapsed()));
    // The click comes before the change it causes, which does not carry Shift.
    let shift = false;
    let lastRow = null;
    this.onRowClick = (row, event) => {
        shift = event.shiftKey;
        return true;
    };
    // Keeps Shift from selecting the text of the rows in between.
    this.onRowPress = (row, event) => !event.shiftKey;
    this.toggleRow = (row, on) => {
        const shown = unlockedRows(
            self.shownGroups().flatMap((group) => group.visible),
            self.view,
        );
        const ids = shift ? rangeIds(shown, lastRow, row.id) : [row.id];
        shift = false;
        lastRow = row.id;
        self.selected(toggleSelection(self.selected(), ids, on));
    };
    this.toggleGroupRows = (group, on) =>
        self.selected(
            toggleSelection(
                self.selected(),
                group.rows.map((row) => row.id),
                on,
            ),
        );
    this.toggleAllRows = (data, event) =>
        self.selected(
            toggleSelection(
                self.selected(),
                self.tableRows().map((row) => row.id),
                event.target.checked,
            ),
        );

    this.openDictionary = () => self.dictionary(true);
    this.dictionaryParams = {
        api,
        store,
        readOnly: self.closed,
        onClose: () => self.dictionary(false),
        onChanged: () => loadCodes().catch(fail),
    };

    const persist = (value) => persistValue(form, value);

    if (form) {
        const saveNow = async () => {
            form.complete(false);
            form.error(null);
            setError(null);
            self.notice(null);
            let run;
            let last;
            try {
                [run, last] = await Promise.all([
                    store.run({ fresh: true }),
                    store.memo(KEYS.last, () =>
                        api
                            .items(runId, { page: 1 })
                            .then((answer) => answer.last_action ?? null),
                    ),
                ]);
            } catch (error) {
                const text = errorText(error);
                saveFailedAlert(params, text);
                form.error(text);
                return;
            }
            if (!disposed) {
                applyRun(run);
                self.last(last);
            }
            persist(reviewValue(runId, last));
            const outcome = saveOutcome({
                phase: phaseOf(run) || "review",
                readyToWrite: Boolean(run.ready_to_write),
                review: (run.summary && run.summary.review) || {},
            });
            if (outcome.complete) {
                form.complete(true);
                return;
            }
            if (outcome.notice) {
                savedAlert(params, outcome.notice);
                form.error(outcome.notice);
                return;
            }
            saveFailedAlert(params, outcome.error);
            form.error(outcome.error);
        };

        form.save = () => whileSaving(form, saveNow);

        form.reset = () => serial.run(resetNow);
        const resetNow = async () => {
            self.busy(true);
            setError(null);
            self.notice(null);
            try {
                const outcome = await runReset({
                    api,
                    runId,
                    saved: self.saved(),
                    last: self.last(),
                    reread: async () =>
                        (await api.items(runId, { page: 1 })).last_action ??
                        null,
                });
                self.last(outcome.last);
                store.forgetRun();
                await loadAll({ fresh: true });
                if (outcome.leaves) {
                    self.notice(
                        t(
                            "mfResetLeaves",
                            "Some actions undone one by one cannot be restored: the step is saved as it stands.",
                        ),
                    );
                    persist(reviewValue(runId, self.last()));
                    updateComplete();
                } else if (form.savedData && form.savedData()) {
                    form.value(form.savedData());
                }
            } catch (error) {
                await failure(error);
            } finally {
                self.busy(false);
            }
        };
    }

    const poller = createRunPoller({
        store,
        onUpdate: (run) => {
            pollError(null);
            applyRun(run);
            if (self.shown()) reload();
        },
        onGone: fail,
        onError: (error) => pollError(errorText(error)),
        isDone: (run) => !WAITING_PHASES.includes(phaseOf(run)),
    });

    this.dispose = () => {
        disposed = true;
        poller.stop();
        applySearch.cancel();
        if (toastTimer) clearTimeout(toastTimer);
    };

    const initialise = async () => {
        if (!runId) {
            setError(errorText("gone"));
            return;
        }
        try {
            const run = await store.run();
            applyRun(run);
            loadCodes().catch((error) => setError(errorText(error)));
            loadConfigs().catch(() =>
                setError(
                    t("mfDisplaysFailed", "The displays could not be loaded."),
                ),
            );
            if (WAITING_PHASES.includes(self.phase())) {
                if (form && self.phase() === "collecting") self.complete(false);
                poller.start();
            } else if (self.shown()) {
                await loadAll();
            } else {
                if (form) self.complete(false);
            }
        } catch (error) {
            fail(error);
        }
        self.ready(true);
    };

    initialise();
};

ko.components.register("mf-review-step", {
    viewModel: viewModel,
    template: mfStepTemplate,
});

export default viewModel;
