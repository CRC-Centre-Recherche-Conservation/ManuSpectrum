/**
 * Analysis campaign workflow, step "Measurement table".
 *
 * One row per analysis: the status line, the component decision of each group
 * (`ac-component-groups`), the grid by pages of 100 with its sort, state filter
 * and search, the « why » line and the editor of a cell, the bulk bar,
 * « Add a measurement » and « Instruments… » (`ac-instruments-dialog`). Output:
 * the history value `{run_id, rows, ready}`. Every decision lives in
 * `utils/analysis-campaign/{grid,cells,components,instruments}`; the server
 * answers what each edit became, and a row it no longer knows reloads the
 * table (`recalculate`).
 *
 * The files cell opens the files panel (`ac-files-panel`) on that one row:
 * `filesRow` holds the panel's params, the template mounts it.
 */
import ko from "knockout";
import arches from "arches";
import "bindings/datepicker";
import ResourceInstanceSelectViewModel from "viewmodels/resource-instance-select";
import { createCampaignApi } from "utils/analysis-campaign/api";
import {
    cellText,
    changesDecisions,
    columnLabel,
    dateProblem,
    degreeLabel,
    techniqueChoices,
    inputOf,
    sampleChoices,
    typedOf,
    undoGroups,
    valueToSend,
    whyHead,
    whyLines,
} from "utils/analysis-campaign/cells";
import { decisionBody, groupRows } from "utils/analysis-campaign/components";
import { DATE_FORMAT } from "utils/analysis-campaign/document";
import {
    fillChanges,
    fillPlan,
    likeValues,
} from "utils/analysis-campaign/fill";
import {
    BULK_EDITORS,
    BULK_FIELDS,
    COLUMNS,
    STATE_FILTERS,
    bulkState,
    chooseText,
    filterCounts,
    filterRows,
    pageOf,
    rowView,
    selectAllCount,
    sortRows,
    stateLabel,
    statusText,
    stepNote,
    tableValue,
} from "utils/analysis-campaign/grid";
import { familiesOf } from "utils/analysis-campaign/instruments";
import { editable, stepComplete, whereTo } from "utils/analysis-campaign/run";
import { campaignStoreFor } from "utils/analysis-campaign/run-store";
import { t, tv } from "utils/i18n";
import { bulkMax, loadReference } from "utils/measurement-files/reference";
import { saveFailedAlert } from "utils/measurement-files/alerts";
import { campaignErrorText } from "utils/analysis-campaign/messages";
import { plural } from "utils/measurement-files/messages";
import { createLatest } from "utils/measurement-files/document-step";
import { createRunPoller } from "utils/measurement-files/poll";
import {
    groupSelection,
    pruneSelection,
    toggleSelection,
} from "utils/measurement-files/review-step";
import { phase as phaseOf } from "utils/measurement-files/run-state";
import { stepNameOf } from "utils/measurement-files/steps";
import {
    createSerial,
    heldOn,
    persistValue,
    whileSaving,
} from "utils/measurement-files/step-state";
import { createToaster } from "utils/measurement-files/toast";
import "views/components/workflows/analysis-campaign-workflow/ac-cell-editor";
import "views/components/workflows/analysis-campaign-workflow/ac-component-groups";
import "views/components/workflows/analysis-campaign-workflow/ac-files-panel";
import "views/components/workflows/analysis-campaign-workflow/ac-instruments-dialog";
import "views/components/workflows/measurement-files-workflow/mf-state-binding";
import { createStepErrors } from "views/components/workflows/measurement-files-workflow/mf-step-errors";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-table-step.htm";

const TOAST_MS = 15000;
const SHOWN_PHASES = ["review", "writing", "written"];
const POLLED_PHASES = ["preparing", "writing"];
const EMPTY_TARGETS = {
    components: [],
    samples: [],
    component_types: [],
    colours: [],
};

/** A refusal that says the row, or the run's state, is no longer what the grid showed. */
const staleRow = (error) =>
    Boolean(error) && (error.reason === "gone" || error.reason === "busy");

let editors = 0;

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
    const rowsKey = keys.rows("all");
    const serial = createSerial();
    const errors = createStepErrors();
    const claims = new Map();
    const subscriptions = [];
    let disposed = false;
    let whyToken = 0;
    let lastSignature = null;

    self.complete = form?.complete || ko.observable(false);
    self.ready = ko.observable(false);
    self.error = errors.error;
    self.canDismiss = errors.canDismiss;
    self.dismissError = errors.dismiss;
    self.notice = ko.observable(null);
    self.busy = ko.observable(false);
    self.source = ko.observable(null);
    self.rows = ko.observable([]);
    self.toDecide = ko.observable([]);
    self.decided = ko.observable([]);
    self.targets = ko.observable(EMPTY_TARGETS);
    self.filesRow = ko.observable(null);
    self.toast = ko.observable(null);
    self.why = ko.observable(null);
    self.editing = ko.observable(null);
    self.copy = ko.observable(null);
    self.instrumentsOpen = ko.observable(false);
    self.fichePicker = ko.observable(null);
    let instrumentsOpener = null;

    // Held on the form: Arches rebuilds the step's component around a save.
    const held = heldOn(form, "msCampaignTable", () => ({
        chip: ko.observable("all"),
        search: ko.observable(""),
        sort: ko.observable(null),
        page: ko.observable(1),
    }));
    self.chip = held.chip;
    self.search = held.search;
    self.sort = held.sort;
    self.page = held.page;
    self.selected = ko.observable(new Set());
    self.workbookUrl = api.workbookUrl(runId);

    const toaster = createToaster((value) => self.toast(value), TOAST_MS);
    self.dismissToast = toaster.dismiss;
    const notify = (text, undo) => toaster.show({ text, undo: undo || null });

    const phase = ko.pureComputed(() => phaseOf(self.source()));
    self.where = ko.pureComputed(() => whereTo(self.source(), "table"));
    self.note = ko.pureComputed(() => stepNote(self.where()));
    self.shown = ko.pureComputed(
        () => self.ready() && !self.where() && SHOWN_PHASES.includes(phase()),
    );
    self.reading = ko.pureComputed(
        () => !self.ready() && !self.where() && SHOWN_PHASES.includes(phase()),
    );
    self.editable = ko.pureComputed(() => editable(self.source()));
    self.closedNote = ko.pureComputed(() =>
        self.shown() && !self.editable()
            ? t(
                  "acTableClosed",
                  "The campaign has been created: the table can no longer be modified.",
              )
            : "",
    );

    const context = ko.pureComputed(() => {
        const targets = self.targets();
        return {
            options: (self.source() && self.source().options) || {},
            targets,
            samples: Object.fromEntries(
                (targets.samples || []).map((sample) => [
                    sample.id,
                    sample.name,
                ]),
            ),
        };
    });
    // One view per row object: an edit rebuilds the view of its row only.
    let viewCache = new WeakMap();
    let viewContext = null;
    const viewOf = (row) => {
        const current = context();
        if (current !== viewContext) {
            viewCache = new WeakMap();
            viewContext = current;
        }
        if (!viewCache.has(row)) viewCache.set(row, rowView(row, current));
        return viewCache.get(row);
    };
    const views = ko.pureComputed(() => self.rows().map(viewOf));
    const byId = ko.pureComputed(
        () => new Map(views().map((view) => [view.id, view])),
    );

    self.columns = COLUMNS.map((column) => ({
        key: column.key,
        label: columnLabel(column.key),
    }));
    self.legend = ["read", "deduced", "assumed", "typed"].map((degree) => ({
        degree,
        label: degreeLabel(degree),
    }));
    self.chips = STATE_FILTERS.map((key) => ({
        key,
        label: stateLabel(key),
        count: ko.pureComputed(() => filterCounts(views())[key]),
    }));
    const filtered = ko.pureComputed(() =>
        filterRows(views(), { state: self.chip(), text: self.search() }),
    );
    const sorted = ko.pureComputed(() => sortRows(filtered(), self.sort()));
    self.pageInfo = ko.pureComputed(() => pageOf(sorted(), self.page()));
    self.pageViews = ko.pureComputed(() => self.pageInfo().rows);
    self.pageText = ko.pureComputed(() =>
        tv("acPageOf", "Page {page} of {pages}", {
            page: self.pageInfo().page,
            pages: self.pageInfo().pages,
        }),
    );
    self.statusLine = ko.pureComputed(() => statusText(views()));
    self.groupLines = ko.pureComputed(() =>
        groupRows(
            self.toDecide(),
            self.decided(),
            context().options,
            self.targets(),
            self.rows(),
        ),
    );
    self.toChoose = ko.pureComputed(
        () => self.groupLines().filter((line) => !line.decided).length,
    );
    self.chooseLine = ko.pureComputed(() => chooseText(self.toChoose()));
    self.empty = ko.pureComputed(() => self.shown() && !self.rows().length);
    self.noMatch = ko.pureComputed(
        () => self.shown() && self.rows().length > 0 && !filtered().length,
    );

    const selectedViews = ko.pureComputed(() =>
        views().filter((view) => self.selected().has(view.id)),
    );
    self.bulk = ko.pureComputed(() =>
        bulkState(selectedViews(), self.editable()),
    );
    const currentFillPlan = () => {
        const ordered = sortRows(views(), self.sort());
        return fillPlan(
            ordered.filter((view) => self.selected().has(view.id)),
            ordered,
        );
    };
    self.canFill = ko.pureComputed(
        () => self.editable() && currentFillPlan() !== null,
    );
    self.canLike = ko.pureComputed(
        () => self.editable() && selectedViews().length === 1,
    );
    self.bulkText = ko.pureComputed(() =>
        plural(
            self.bulk().count,
            "acBulkSelected",
            "{n} measurement selected",
            "{n} measurements selected",
        ),
    );
    self.allSelected = ko.pureComputed(() => {
        const open = self.pageViews();
        return open.length
            ? groupSelection({ rows: open }, self.selected())
            : "none";
    });
    self.rowState = (view) => (self.selected().has(view.id) ? "all" : "none");
    self.toggleRow = (view, on) =>
        self.selected(toggleSelection(self.selected(), [view.id], on));
    self.togglePage = (data, event) =>
        self.selected(
            toggleSelection(
                self.selected(),
                self.pageViews().map((view) => view.id),
                event.target.checked,
            ),
        );
    self.clearSelection = () => self.selected(new Set());
    self.selectAllText = ko.pureComputed(() => {
        const n = selectAllCount(self.selected(), sorted(), self.pageViews());
        return n ? tv("acSelectAll", "Select all {n} measurements", { n }) : "";
    });
    self.selectAll = () =>
        self.selected(new Set(sorted().map((view) => view.id)));
    self.selectLabel = (view) =>
        tv("mfSelectFile", "Select {name}", {
            name: view.cells[0].text || "—",
        });
    self.cellId = (view, cell) => `campaign-cell-${view.id}-${cell.column}`;

    for (const observable of [self.chip, self.search, self.sort]) {
        subscriptions.push(observable.subscribe(() => self.page(1)));
    }
    self.sortBy = (column) => {
        const current = self.sort();
        if (!current || current.column !== column.key) {
            self.sort({ column: column.key, direction: "asc" });
        } else {
            self.sort(
                current.direction === "asc"
                    ? { column: column.key, direction: "desc" }
                    : null,
            );
        }
    };
    self.sortMark = (column) => {
        const current = self.sort();
        if (!current || current.column !== column.key) return "none";
        return current.direction === "asc" ? "ascending" : "descending";
    };
    self.setChip = (key) => self.chip(key);
    self.previousPage = () => self.page(Math.max(1, self.pageInfo().page - 1));
    self.nextPage = () =>
        self.page(Math.min(self.pageInfo().pages, self.pageInfo().page + 1));

    // Reading -------------------------------------------------------------

    const updateComplete = () => {
        if (form) self.complete(stepComplete("table", self.source()));
    };

    const setRows = (rows) => {
        self.rows(rows);
        store.put(rowsKey, { rows });
    };

    const replaceRows = (changed) => {
        const byRow = new Map(changed.map((row) => [row.id, row]));
        setRows(self.rows().map((row) => byRow.get(row.id) || row));
        for (const id of byRow.keys()) claims.delete(id);
    };

    const setDecisions = (answer) => {
        self.toDecide(answer.items || []);
        self.decided(answer.decided || []);
    };

    /** Reads what is left to decide again after a typed edit of *field*, when the server rebuilt it. */
    const readDecisions = async (field) => {
        if (!changesDecisions(field)) return;
        const answer = await store.memo(keys.toDecide, () =>
            api.toDecide(runId),
        );
        if (!disposed) setDecisions(answer);
    };

    const nextLoad = createLatest();
    const loadTable = async ({ fresh = false } = {}) => {
        const isLatest = nextLoad();
        if (fresh) store.drop(rowsKey, keys.toDecide);
        const [rowsAnswer, decideAnswer] = await Promise.all([
            store.memo(rowsKey, () => api.rows(runId)),
            store.memo(keys.toDecide, () => api.toDecide(runId)),
            loadReference(store, api),
        ]);
        if (disposed || !isLatest()) return;
        const next = rowsAnswer.rows || [];
        const present = new Set(next.map((row) => row.id));
        claims.clear();
        self.rows(next);
        setDecisions(decideAnswer);
        self.selected(pruneSelection(self.selected(), next));
        if (self.why() && !present.has(self.why().id)) self.why(null);
        if (self.editing() && !present.has(self.editing().id)) {
            self.editing(null);
        }
    };

    const loadTargets = async ({ fresh = false } = {}) => {
        if (fresh) store.drop(keys.targets);
        const targets = await store.memo(keys.targets, () =>
            api.targets(runId),
        );
        if (!disposed) self.targets({ ...EMPTY_TARGETS, ...targets });
    };

    const readRun = async () => {
        try {
            const run = await store.run({ fresh: true });
            if (!disposed) self.source(run);
            return run;
        } catch (error) {
            if (disposed) return null;
            if (["gone", "forbidden"].includes(error && error.reason)) {
                self.source(error);
            } else {
                errors.action(campaignErrorText(error));
            }
            return null;
        }
    };

    /**
     * The rows or the run changed under the grid: reads the run, the rows and
     * the decisions again, keeping the page and the filter, drops what the
     * selection held of rows that are gone, and says so.
     */
    const recalculate = async () => {
        store.forgetRun();
        const run = await readRun();
        updateComplete();
        if (!run || !SHOWN_PHASES.includes(phaseOf(run))) return;
        try {
            await loadTable({ fresh: true });
        } catch (error) {
            errors.action(campaignErrorText(error));
            return;
        }
        self.editing(null);
        self.notice(
            t(
                "acTableRecalculated",
                "The table has been recalculated: check this measurement again.",
            ),
        );
    };

    const failure = async (error, editor) => {
        if (staleRow(error)) {
            await recalculate();
        } else if (editor && error && error.status === 400) {
            editor.error(campaignErrorText(error));
        } else {
            errors.action(campaignErrorText(error));
        }
    };

    const reset = () => {
        errors.action(null);
        self.notice(null);
    };

    // The « why » line ----------------------------------------------------

    const rowClaims = (id) => {
        if (!claims.has(id)) {
            claims.set(
                id,
                api
                    .row(runId, id)
                    .then((answer) => answer.rows[0])
                    .catch((error) => {
                        claims.delete(id);
                        throw error;
                    }),
            );
        }
        return claims.get(id);
    };

    const showWhy = async (view, cell) => {
        whyToken += 1;
        const token = whyToken;
        const shown = (row, lines) =>
            self.why({
                id: view.id,
                field: cell.field,
                head: whyHead(row, cell.field),
                lines,
            });
        const quick = whyLines(view.row, cell.field);
        shown(view.row, quick);
        if (quick) return;
        try {
            const row = await rowClaims(view.id);
            if (token === whyToken && !disposed) {
                shown(row, whyLines(row, cell.field));
            }
        } catch (error) {
            if (token !== whyToken || disposed) return;
            self.why(null);
            await failure(error);
        }
    };
    self.whyLoading = ko.pureComputed(
        () => Boolean(self.why()) && self.why().lines === null,
    );

    // The editor of a cell ------------------------------------------------

    const createEditor = (
        field,
        kind,
        cell,
        extra = {},
        { bulk = false } = {},
    ) => {
        const initial = inputOf(field, cell);
        editors += 1;
        return {
            ...extra,
            field,
            kind,
            input: ko.observable(kind === "date" ? "" : initial),
            start: ko.observable(kind === "date" ? initial.start : ""),
            end: ko.observable(kind === "date" ? initial.end : ""),
            error: ko.observable(null),
            dateFormat: DATE_FORMAT,
            label: columnLabel(field, { cell: !bulk }),
            startLabel: t("acDateFrom", "Measured from"),
            endLabel: t("acDateUntil", "Measured until"),
            options:
                kind === "sample"
                    ? sampleChoices(self.targets().samples)
                    : kind === "technique"
                      ? techniqueChoices(initial)
                      : [],
            inputId: `campaign-editor-${editors}`,
        };
    };
    const valueOf = (editor) =>
        valueToSend(
            editor.field,
            editor.kind === "date"
                ? { start: editor.start(), end: editor.end() }
                : editor.input(),
        );

    /** Shows why a date the editor holds cannot be sent, and says whether it was refused. */
    const refused = (editor) => {
        const problem =
            editor.kind === "date"
                ? dateProblem({ start: editor.start(), end: editor.end() })
                : null;
        editor.error(problem);
        return Boolean(problem);
    };

    const focusCell = (id, column) =>
        setTimeout(() => {
            const cell = document.getElementById(
                `campaign-cell-${id}-${column}`,
            );
            if (cell) cell.focus();
        }, 0);

    const closeEditor = () => {
        const open = self.editing();
        self.editing(null);
        if (open) focusCell(open.id, open.column);
    };

    self.canEdit = (view, cell) =>
        self.editable() && !view.fixed && cell.editor !== "none";
    self.activate = (view, cell) => {
        if (!cell.field) return;
        showWhy(view, cell);
        if (!self.canEdit(view, cell)) return;
        self.closeCopy();
        self.editing(
            createEditor(cell.field, cell.editor, view.row.cells[cell.field], {
                id: view.id,
                column: cell.column,
            }),
        );
    };
    self.isEditing = (view, cell) => {
        const open = self.editing();
        return (
            Boolean(open) && open.id === view.id && open.column === cell.column
        );
    };
    self.cancelEditor = () => closeEditor();
    self.editorKey = (data, event) => {
        if (event.key !== "Escape") return true;
        event.stopPropagation();
        closeEditor();
        return false;
    };

    const previousOf = async (view, field) => {
        const known = typedOf(view.row.cells[field], field);
        if (known.known) return known.value;
        const row = await rowClaims(view.id);
        return typedOf(row.cells[field], field).value;
    };

    self.submitEditor = () => {
        const editor = self.editing();
        if (!editor) return Promise.resolve();
        return serial.run(async () => {
            const view = byId().get(editor.id);
            if (!view || self.busy()) return;
            if (refused(editor)) return;
            self.busy(true);
            reset();
            editor.error(null);
            try {
                const value = valueOf(editor);
                const previous = await previousOf(view, editor.field);
                const answer = await api.setCell(
                    runId,
                    view.id,
                    editor.field,
                    value,
                );
                replaceRows([answer.row]);
                if (self.why() && self.why().id === view.id) self.why(null);
                closeEditor();
                notify(t("acToastEdited", "Value changed"), {
                    field: editor.field,
                    groups: [{ ids: [view.id], value: previous }],
                });
                await readDecisions(editor.field);
            } catch (error) {
                await failure(error, editor);
            } finally {
                self.busy(false);
            }
        });
    };

    // « Cancel » ----------------------------------------------------------

    const restore = async (field, group) => {
        const answer =
            group.ids.length === 1
                ? {
                      rows: [
                          (
                              await api.setCell(
                                  runId,
                                  group.ids[0],
                                  field,
                                  group.value,
                              )
                          ).row,
                      ],
                  }
                : await api.setCells(runId, group.ids, field, group.value);
        replaceRows(answer.rows);
    };

    self.undoLast = () =>
        serial.run(async () => {
            const toast = self.toast();
            if (!toast || !toast.undo || self.busy()) return;
            toaster.dismiss();
            self.busy(true);
            reset();
            try {
                for (const group of toast.undo.groups) {
                    await restore(toast.undo.field, group);
                }
                await readDecisions(toast.undo.field);
                notify(t("mfToastUndone", "Last action undone"));
            } catch (error) {
                await failure(error);
            } finally {
                self.busy(false);
            }
        });

    // The bulk bar --------------------------------------------------------

    self.bulkFields = BULK_FIELDS.map((field) => ({
        value: field,
        label: columnLabel(field),
    }));
    const copyModel = ({ fill = false } = {}) => {
        const plan = fill ? currentFillPlan() : null;
        const source = plan ? plan.source : null;
        const model = {
            field: ko.observable(BULK_FIELDS[0]),
            editor: ko.observable(null),
            fill,
            targetIds: [],
            sourceText: ko.observable(""),
            changeText: ko.observable(""),
            replacedText: ko.observable(""),
            empty: ko.observable(false),
            canApply: ko.observable(true),
        };
        const planFill = (field) => {
            const found = fillChanges(field, source, plan.targets);
            model.targetIds = found.changing.map((view) => view.id);
            model.empty(found.value === null);
            model.canApply(found.changing.length > 0);
            model.changeText(
                found.changing.length
                    ? plural(
                          found.changing.length,
                          "acFillWillChange",
                          "{n} measurement will change",
                          "{n} measurements will change",
                      )
                    : found.value === null
                      ? ""
                      : t(
                            "acFillNothingToChange",
                            "Nothing to change: every row already holds this value.",
                        ),
            );
            model.replacedText(
                found.replaced
                    ? plural(
                          found.replaced,
                          "acFillReplaced",
                          "{n} value read from files will be replaced",
                          "{n} values read from files will be replaced",
                      )
                    : "",
            );
        };
        const rebuild = (field) => {
            const cell = source ? source.row.cells[field] : undefined;
            model.sourceText(
                cellText(field, cell, { samples: context().samples }),
            );
            if (plan) planFill(field);
            model.editor(
                createEditor(
                    field,
                    BULK_EDITORS[field],
                    cell,
                    {},
                    { bulk: true },
                ),
            );
        };
        model.subscription = model.field.subscribe(rebuild);
        rebuild(model.field());
        return model;
    };
    let copyOpener = null;
    self.closeCopy = () => {
        const open = self.copy();
        if (open) open.subscription.dispose();
        self.copy(null);
    };
    const openForm = (event, options) => {
        copyOpener = event ? event.currentTarget : null;
        self.editing(null);
        self.closeCopy();
        self.copy(copyModel(options));
        ko.tasks.schedule(() =>
            copyOpener
                ?.closest(".mf-tools")
                ?.querySelector(".ac-copy select")
                ?.focus(),
        );
    };
    self.openCopy = (data, event) => openForm(event);
    self.openFill = (data, event) => openForm(event, { fill: true });
    self.cancelCopy = () => {
        const opener = copyOpener;
        self.closeCopy();
        if (opener && opener.isConnected) opener.focus();
    };
    self.copyKey = (data, event) => {
        if (event.key !== "Escape") return true;
        event.stopPropagation();
        self.cancelCopy();
        return false;
    };

    self.submitCopy = () => {
        const model = self.copy();
        if (!model) return Promise.resolve();
        return serial.run(async () => {
            const editor = model.editor();
            const planned = new Set(model.targetIds);
            const targets = model.fill
                ? views().filter((view) => planned.has(view.id) && !view.fixed)
                : selectedViews().filter((view) => !view.fixed);
            if (!targets.length || self.busy()) return;
            if (!model.fill && refused(editor)) return;
            reset();
            if (model.fill && valueOf(editor) === null) {
                errors.action(
                    t(
                        "acFillNothing",
                        "The row to copy from has no value in this column.",
                    ),
                );
                return;
            }
            if (targets.length > bulkMax()) {
                errors.action(
                    tv(
                        "acBulkTooMany",
                        "Select at most {n} measurements at once.",
                        { n: bulkMax() },
                    ),
                );
                return;
            }
            self.busy(true);
            editor.error(null);
            try {
                const undo = undoGroups(targets, editor.field);
                const answer = await api.setCells(
                    runId,
                    targets.map((view) => view.id),
                    editor.field,
                    valueOf(editor),
                );
                replaceRows(answer.rows);
                if (self.why() && targets.some((v) => v.id === self.why().id)) {
                    self.why(null);
                }
                self.closeCopy();
                notify(
                    plural(
                        answer.rows.length,
                        "acToastBulk",
                        "{n} measurement updated",
                        "{n} measurements updated",
                    ),
                    undo.undoable
                        ? { field: editor.field, groups: undo.groups }
                        : null,
                );
                await readDecisions(editor.field);
            } catch (error) {
                await failure(error, editor);
            } finally {
                self.busy(false);
            }
        });
    };

    self.removeSelected = () =>
        serial.run(async () => {
            const targets = selectedViews().filter(
                (view) => !view.fixed && view.row.origin === "typed",
            );
            if (!targets.length || self.busy() || !self.editable()) return;
            self.busy(true);
            reset();
            const removed = new Set();
            try {
                for (const view of targets) {
                    await api.deleteRow(runId, view.id);
                    removed.add(view.id);
                }
            } catch (error) {
                await failure(error);
            } finally {
                self.busy(false);
            }
            if (removed.size) {
                setRows(self.rows().filter((row) => !removed.has(row.id)));
                self.selected(pruneSelection(self.selected(), self.rows()));
                if (self.why() && removed.has(self.why().id)) self.why(null);
                notify(
                    plural(
                        removed.size,
                        "acToastRemoved",
                        "{n} measurement removed",
                        "{n} measurements removed",
                    ),
                );
            }
        });

    const addTyped = ({ kind, values = [] } = {}) =>
        serial.run(async () => {
            if (self.busy() || !self.editable()) return;
            self.busy(true);
            reset();
            let added = null;
            let complete = false;
            try {
                added = (await api.addRow(runId, kind)).row;
                for (const { field, value } of values) {
                    added = (await api.setCell(runId, added.id, field, value))
                        .row;
                }
                complete = true;
            } catch (error) {
                await failure(error);
            } finally {
                self.busy(false);
            }
            if (!added) return;
            self.chip("all");
            self.search("");
            self.sort(null);
            if (!self.rows().some((row) => row.id === added.id)) {
                setRows([...self.rows(), added]);
            }
            self.page(self.pageInfo().pages);
            if (!complete) return;
            notify(t("acToastAdded", "Measurement added"));
            self.editing(
                createEditor("code", "text", undefined, {
                    id: added.id,
                    column: "code",
                }),
            );
        });

    self.addRow = () => addTyped();
    self.addLike = () => {
        const [view] = selectedViews();
        return view
            ? addTyped({ kind: view.row.kind, values: likeValues(view) })
            : Promise.resolve();
    };

    // Files ---------------------------------------------------------------

    self.openFiles = (view, event) => {
        const row = { id: view.id, label: view.cells[0].text || "—" };
        self.filesRow({
            store,
            runId,
            run: self.source,
            row,
            opener: event && event.currentTarget,
            onClose: () => {
                self.filesRow(null);
                focusCell(row.id, "files");
            },
            onChanged: async () => {
                try {
                    await readRun();
                    updateComplete();
                    await loadTable({ fresh: true });
                } catch (error) {
                    await failure(error);
                }
            },
            onGone: () => {
                self.filesRow(null);
                return recalculate();
            },
        });
    };

    // The component of each group ----------------------------------------

    self.decide = (line, choice) =>
        serial.run(async () => {
            if (self.busy() || !self.editable()) return false;
            self.busy(true);
            reset();
            try {
                const answer = await api.decide(
                    runId,
                    decisionBody(line.key, choice),
                );
                store.put(keys.toDecide, answer);
                await readRun();
                updateComplete();
                await loadTable();
                return true;
            } catch (error) {
                await failure(error);
                return false;
            } finally {
                self.busy(false);
            }
        });

    // The full Component card is Arches' creation panel on the resource
    // select, as the Document step mounts it.
    let ficheKey = null;
    self.activeNewResourceInstance = ko.pureComputed(() => {
        const picker = self.fichePicker();
        return (picker && picker.newResourceInstance?.()) || null;
    });
    self.graphNameOf = (graphid) =>
        self.fichePicker()?.graphLookup?.[graphid]?.name || "";

    let ficheOpener = null;
    // Escape closes the panel as its own close button does.
    self.onFicheKey = (data, event) => {
        const panel = self.activeNewResourceInstance();
        if (event.key !== "Escape" || !panel || event.defaultPrevented) {
            return true;
        }
        panel.complete(true);
        const opener = ficheOpener;
        if (opener && opener.isConnected) opener.focus();
        return false;
    };

    const created = async (id) => {
        const key = ficheKey;
        ficheKey = null;
        if (!id || !key || disposed) return;
        try {
            await loadTargets({ fresh: true });
        } catch (error) {
            errors.action(campaignErrorText(error));
            return;
        }
        const line = self.groupLines().find((entry) => entry.key === key);
        if (line) {
            await self.decide(line, { action: "existing", component: id });
        }
    };

    const ficheOf = (graphids) => {
        const picker = {};
        ResourceInstanceSelectViewModel.apply(picker, [
            {
                graphids,
                value: ko.observable(null),
                config: ko.observable({}),
                allowInstanceCreation: true,
                displayOntologyTable: false,
                renderContext: "workflow",
                multiple: false,
                onlyManageResourceIds: true,
                form: { locked: ko.observable(false) },
            },
        ]);
        subscriptions.push(
            picker.value.subscribe((id) => {
                if (id) created(id).finally(() => picker.value(null));
            }),
        );
        return picker;
    };

    self.openFiche = async (line, event) => {
        if (!self.editable() || self.busy()) return;
        ficheOpener = event ? event.currentTarget : null;
        reset();
        try {
            const fields = await store.memo(keys.fields, () => api.fields());
            const graphids =
                (fields.component && fields.component.graphids) || [];
            if (!graphids.length) {
                errors.action(
                    t(
                        "acFicheUnavailable",
                        "The component form cannot be opened here.",
                    ),
                );
                return;
            }
            if (!self.fichePicker()) self.fichePicker(ficheOf(graphids));
            ficheKey = line.key;
            self.fichePicker().select2Config.onSelect({ _id: graphids[0] });
        } catch (error) {
            errors.action(campaignErrorText(error));
        }
    };

    self.groupsParams = {
        lines: self.groupLines,
        targets: self.targets,
        editable: self.editable,
        busy: self.busy,
        onDecide: self.decide,
        onFiche: self.openFiche,
    };

    // « Instruments… » ----------------------------------------------------

    self.families = ko.pureComputed(() => familiesOf(self.rows()));
    self.openInstruments = (data, event) => {
        instrumentsOpener = event ? event.currentTarget : null;
        self.instrumentsOpen(true);
    };
    self.instrumentsParams = {
        api,
        runId,
        store,
        families: self.families,
        options: ko.pureComputed(() => context().options),
        locked: ko.pureComputed(() => !self.editable()),
        opener: () => instrumentsOpener,
        onSaved: (run) => {
            store.seed(run);
            self.source(run);
        },
        onClose: () => self.instrumentsOpen(false),
    };

    // The step ------------------------------------------------------------

    self.goTo = () => {
        const where = self.where();
        if (where && params.goToStep) {
            params.goToStep(stepNameOf(where.step, "ac"));
        }
    };

    const signature = (run) => JSON.stringify([run.state, run.rows]);
    const poller = createRunPoller({
        store,
        onUpdate: async (run) => {
            errors.poll(null);
            self.source(run);
            updateComplete();
            const now = signature(run);
            const changed = lastSignature !== null && now !== lastSignature;
            lastSignature = now;
            if (!changed || !SHOWN_PHASES.includes(phaseOf(run))) return;
            try {
                await Promise.all([loadTable({ fresh: true }), loadTargets()]);
            } catch (error) {
                errors.poll(campaignErrorText(error));
            }
        },
        onGone: (error) => {
            self.source(error);
            updateComplete();
        },
        onError: (error) => errors.poll(campaignErrorText(error)),
        isDone: (run) => !POLLED_PHASES.includes(phaseOf(run)),
    });

    if (form) {
        form.save = () =>
            whileSaving(form, async () => {
                form.error(null);
                try {
                    const run = await store.run({ fresh: true });
                    self.source(run);
                    persistValue(form, tableValue(runId, run));
                    updateComplete();
                } catch (error) {
                    const text = campaignErrorText(error);
                    saveFailedAlert(params, text);
                    form.error(text);
                }
            });
    }

    // A tab left open shows stale values: the rows are read again when it comes back.
    const onVisible = () => {
        if (
            document.visibilityState !== "visible" ||
            disposed ||
            !self.shown() ||
            self.busy()
        ) {
            return;
        }
        loadTable({ fresh: true }).catch((error) =>
            errors.poll(campaignErrorText(error)),
        );
    };
    document.addEventListener("visibilitychange", onVisible);

    self.dispose = () => {
        document.removeEventListener("visibilitychange", onVisible);
        self.selectAllText.dispose();
        disposed = true;
        poller.stop();
        toaster.stop();
        subscriptions.forEach((subscription) => subscription.dispose());
        self.closeCopy();
    };

    const initialise = async () => {
        if (!runId) {
            self.source(Object.assign(new Error("gone"), { reason: "gone" }));
            self.ready(true);
            return;
        }
        try {
            const run = await store.run();
            self.source(run);
            updateComplete();
            lastSignature = signature(run);
            if (POLLED_PHASES.includes(phaseOf(run))) poller.start();
            if (SHOWN_PHASES.includes(phaseOf(run)) && !self.where()) {
                await Promise.all([loadTable(), loadTargets()]);
            }
        } catch (error) {
            if (error && ["gone", "forbidden"].includes(error.reason)) {
                self.source(error);
                updateComplete();
            } else {
                errors.action(campaignErrorText(error));
            }
        }
        self.ready(true);
    };

    initialise();
};

ko.components.register("ac-table-step", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
