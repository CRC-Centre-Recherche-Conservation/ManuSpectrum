/**
 * Analysis campaign workflow, step 2 (Data).
 *
 * One deposit for files, tables, an Annotate-On export and images (the shared
 * `mf-deposit`), the reading of the deposit, what the reading made of it (the
 * lines by nature, the tables, « To decide ») and the answers a person gives
 * to what it could not decide. Decisions live in `utils/analysis-campaign/`;
 * the dictionary, the display menu and the preview are the measurement
 * workflow's. Output: the history value `{run_id, files, rows}`, saved when a
 * reading ends; the step is complete once the run holds a row.
 */
import ko from "knockout";
import arches from "arches";
import "bindings/select2-query";
import "views/components/simple-switch";
import { createCampaignApi } from "utils/analysis-campaign/api";
import {
    buildFailure,
    canDownloadTable,
    closedNote,
    dataValue,
    exportLine,
    keptHint,
    newFilesLine,
    readButton,
    readingLine,
    readingProgress,
    receivedLine,
    stepLink,
    stepView,
    toDecideLine,
} from "utils/analysis-campaign/data";
import {
    changedOptions,
    formOf,
    optionsOf,
} from "utils/analysis-campaign/document";
import { depositLimits, depositPhase } from "utils/analysis-campaign/files";
import { natureLines, statusLine } from "utils/analysis-campaign/natures";
import {
    editable as isEditable,
    stepComplete,
} from "utils/analysis-campaign/run";
import {
    columnBody,
    columnChoices,
    headerBody,
    tableView,
} from "utils/analysis-campaign/tables";
import {
    answeredOf,
    mergeSettled,
    noticeView,
    noticesOf,
} from "utils/analysis-campaign/to-decide";
import {
    ANSWER_NOTICE,
    answerRows,
    optionAnswers,
} from "utils/analysis-campaign/settings";
import { campaignStoreFor } from "utils/analysis-campaign/run-store";
import { t, tv } from "utils/i18n";
import {
    loadReference,
    shownLanguage,
    techniqueItems,
} from "utils/measurement-files/reference";
import { saveFailedAlert } from "utils/measurement-files/alerts";
import { createLatest } from "utils/measurement-files/document-step";
import { campaignErrorText } from "utils/analysis-campaign/messages";
import { plural } from "utils/measurement-files/messages";
import { createRunPoller } from "utils/measurement-files/poll";
import { codesView, tokenTitle } from "utils/measurement-files/review-step";
import { phase as phaseOf } from "utils/measurement-files/run-state";
import {
    createSerial,
    heldOn,
    persistValue,
    whileSaving,
} from "utils/measurement-files/step-state";
import { stepNameOf } from "utils/measurement-files/steps";
import { createDeposit } from "views/components/workflows/measurement-files-workflow/mf-deposit";
import "views/components/workflows/measurement-files-workflow/mf-codes-dialog";
import { createStepErrors } from "views/components/workflows/measurement-files-workflow/mf-step-errors";
import "views/components/workflows/analysis-campaign-workflow/ac-files-panel";
import "views/components/workflows/analysis-campaign-workflow/ac-settings-dialog";
import { pickerConfig } from "utils/analysis-campaign/picker";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-data-step.htm";

const READABLE = new Set(["review", "writing", "written"]);
const TABLE_KINDS = new Set(["unknown_column", "table_header"]);
const NOTICES_SHOWN = 20;
let steps = 0;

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
    const serial = createSerial();
    const nextLoad = createLatest();
    const errors = createStepErrors();
    const actionError = errors.action;
    const pollError = errors.poll;
    const read = heldOn(form, "msCampaignRead", () => ko.observable(null));
    const settled = heldOn(form, "msCampaignSettled", () =>
        ko.observableArray([]),
    );
    let limits = null;
    let tablesAnswer = [];
    let applying = false;
    let goTableAfterRead = false;
    let disposed = false;
    steps += 1;

    self.complete = form?.complete || ko.observable(false);
    self.ready = ko.observable(false);
    self.error = errors.error;
    self.canDismiss = errors.canDismiss;
    self.dismissError = errors.dismiss;
    self.busy = ko.observable(false);
    self.run = ko.observable(null);
    self.rows = ko.observableArray([]);
    self.items = ko.observableArray([]);
    self.tables = ko.observableArray([]);
    self.unplaced = ko.observable(0);
    self.aside = ko.observable(0);
    self.exportText = ko.observable(null);
    self.families = ko.observableArray([]);
    self.includeExisting = ko.observable(false);
    self.shown = ko.observable(NOTICES_SHOWN);
    self.showSettled = ko.observable(false);
    self.tablesOpen = ko.observable(false);
    self.requestOpen = ko.observable(null);
    self.filesPanel = ko.observable(null);
    self.settings = ko.observable(null);
    self.dictionary = ko.observable(null);
    self.noticesId = `campaign-notices-${steps}`;
    self.tablesId = `campaign-tables-${steps}`;

    self.view = ko.pureComputed(() =>
        self.ready() ? stepView(self.run()) : "loading",
    );
    self.phase = ko.pureComputed(() => phaseOf(self.run()) || "collecting");
    self.editable = ko.pureComputed(() => isEditable(self.run()));
    self.hasResults = ko.pureComputed(
        () =>
            READABLE.has(self.phase()) &&
            ["read", "nothing", "closed"].includes(self.view()),
    );
    self.depositOpen = ko.pureComputed(() =>
        ["empty", "received", "read", "nothing"].includes(self.view()),
    );
    self.closedText = ko.pureComputed(() => closedNote(self.phase()));
    self.link = ko.pureComputed(() => {
        const link = stepLink(self.view() === "gone" ? "gone" : self.phase());
        return link;
    });
    self.failure = ko.pureComputed(() => buildFailure(self.run()));
    self.receivedText = ko.pureComputed(() => receivedLine(self.run()));
    const reading = ko.pureComputed(() => readingProgress(self.run()));
    self.serverReadingText = ko.pureComputed(() =>
        reading() ? reading().text : readingLine(self.run()),
    );
    self.readingPercent = ko.pureComputed(() =>
        reading() ? reading().percent : 100,
    );
    self.readingWidth = ko.pureComputed(() =>
        reading() ? `${reading().percent}%` : "",
    );
    self.readingIndeterminate = ko.pureComputed(() => !reading());
    self.newFilesText = ko.pureComputed(() => newFilesLine(self.run(), read()));
    self.readButton = ko.pureComputed(() => readButton(self.run(), read()));
    self.statusText = ko.pureComputed(() =>
        statusLine(self.run(), self.rows().length, read()),
    );
    self.lines = ko.pureComputed(() =>
        natureLines(self.run(), self.rows(), {
            unplaced: self.unplaced(),
            aside: self.aside(),
            tables: self.tables().map((table) => table.counts),
        }),
    );
    self.noRows = ko.pureComputed(() => self.view() === "nothing");
    self.workbookUrl = api.workbookUrl(runId);
    self.canDownloadTable = ko.pureComputed(() => canDownloadTable(self.run()));
    const rememberable = new Set(Object.values(ANSWER_NOTICE));
    const remembers = new Map();
    // One checkbox per question: it governs the answer given right under it.
    self.rememberFor = (view) => {
        if (!remembers.has(view.id))
            remembers.set(view.id, ko.observable(false));
        return remembers.get(view.id);
    };
    self.canRemember = (view) => rememberable.has(view.kind);
    self.keptText = (view) => keptHint(self.rememberFor(view)());

    const context = () => ({
        families: self.families(),
        language: shownLanguage(),
    });
    // A view whose content did not change is kept as the same object, so
    // Knockout leaves its select2 in place: select2Query starts a select2 on
    // `$(document).ready` and a select torn down before then is destroyed
    // without one.
    const shownViews = new Map();
    self.noticeViews = ko.pureComputed(() => {
        const found = noticesOf(self.items()).map((item) => {
            const view = noticeView(item, context());
            const signature = JSON.stringify(view);
            const held = shownViews.get(view.id);
            return held && held.signature === signature
                ? held
                : { ...view, signature };
        });
        shownViews.clear();
        for (const view of found) shownViews.set(view.id, view);
        return found;
    });
    self.pending = ko.pureComputed(() => self.noticeViews().length);
    self.toDecideText = ko.pureComputed(() => toDecideLine(self.pending()));
    self.shownNotices = ko.pureComputed(() =>
        self.noticeViews().slice(0, self.shown()),
    );
    self.moreNotices = ko.pureComputed(() =>
        Math.max(self.pending() - self.shown(), 0),
    );
    self.moreText = ko.pureComputed(() =>
        plural(
            self.moreNotices(),
            "acNoticesMore",
            "Show {n} more point",
            "Show {n} more points",
        ),
    );
    self.showMore = () => self.shown(self.shown() + NOTICES_SHOWN);
    const techniqueLabels = () => {
        const labels = {};
        for (const item of techniqueItems()) {
            if (item.family) {
                labels[item.family] = {
                    ...labels[item.family],
                    [item.id]: item.label,
                };
            }
        }
        return labels;
    };
    const answerKey = (kind, key) =>
        `${kind}\u0000${String(key)
            .replace(/^genre:/, "")
            .trim()
            .toLowerCase()}`;
    const answerLines = ko.pureComputed(() => {
        const options = (self.run() && self.run().options) || {};
        return [
            ...answerRows(options.answers || {}, techniqueLabels()),
            ...optionAnswers(options, techniqueLabels()),
        ];
    });
    // What the campaign remembers of the person's answers, rebuilt from the run: still there after a reload.
    self.resolvedViews = ko.pureComputed(() => {
        const lines = answerLines().map((line) => ({
            id: line.id,
            text: line.text,
            body: line.body,
        }));
        const covered = new Set(
            lines.map((line) => answerKey(line.body.kind, line.body.key)),
        );
        const answered = answeredOf(self.items(), context())
            .filter((view) => !covered.has(answerKey(view.kind, view.key)))
            .map((view) => ({
                id: view.id,
                text: `${view.title} · ${view.key} → ${view.value}${view.from === "settings" ? ` (${t("acFromSettings", "from your settings")})` : ""}`,
                body:
                    view.from === "campaign"
                        ? { kind: view.kind, key: view.key, forget: true }
                        : null,
            }));
        const rest = settled()
            .filter((item) => !covered.has(answerKey(item.kind, item.key)))
            .map((item) => {
                const view = noticeView(item, context());
                return {
                    id: view.id,
                    text:
                        item.key && item.key !== "files"
                            ? `${view.title} · ${item.key}`
                            : view.title,
                    body: null,
                };
            })
            .filter((line) => !answered.some((a) => a.id === line.id));
        return [...lines, ...answered, ...rest];
    });
    self.removeAnswer = (line) =>
        line.body ? perform(line.body, { tables: true }) : false;
    self.canRemoveAnswer = (line) =>
        Boolean(line.body) && self.editable() && !self.busy();
    self.settledText = ko.pureComputed(() =>
        plural(
            self.resolvedViews().length,
            "mfCausesSettled",
            "{n} point resolved",
            "{n} points resolved",
        ),
    );
    self.toggleSettled = () => self.showSettled(!self.showSettled());
    self.tablesKept = keptHint(false);
    self.tokenTitle = tokenTitle;

    const choices = new Map();
    self.choiceFor = (view) => {
        if (!choices.has(view.id)) {
            choices.set(
                view.id,
                ko.observable(view.control ? view.control.initial : ""),
            );
        }
        return choices.get(view.id);
    };
    self.canPress = (view, button) =>
        button.kind !== "decide" ||
        (self.editable() &&
            !self.busy() &&
            button.body(self.choiceFor(view)()) !== null);

    const fail = (error) =>
        errors.fail(error, {
            onGone: () => {
                self.complete(false);
                self.run(null);
            },
        });

    const applyRun = (run) => {
        if (!run) return;
        self.run(run);
        applying = true;
        self.includeExisting(
            Boolean(run.options && run.options.include_existing),
        );
        applying = false;
    };

    const refreshRun = async () => applyRun(await store.run({ fresh: true }));

    const syncForm = () => {
        const run = self.run();
        if (form && run) {
            self.complete(
                stepComplete("data", {
                    ...run,
                    rowTotals: { total: self.rows().length },
                }),
            );
        }
    };

    const persist = () => {
        const run = self.run();
        if (!run || run.state !== "review") return;
        read((run.counts && run.counts.total) || 0);
        if (form && self.rows().length) {
            persistValue(form, dataValue(run, self.rows().length));
        }
    };

    const familiesOf = async () => {
        await loadReference(store, api);
        const view = codesView(await store.memo(keys.codes, () => api.codes()));
        self.families(
            view.families.filter((family) => family.value !== "ignore"),
        );
    };

    let exportLoads = 0;
    const loadExport = async () => {
        exportLoads += 1;
        const mine = exportLoads;
        let text = null;
        const run = self.run();
        const exports = (run && run.counts && run.counts.annotations) || 0;
        if (exports > 0 && self.rows().length) {
            try {
                text = exportLine(await api.pages(runId));
            } catch {
                text = null;
            }
        }
        if (mine === exportLoads && !disposed) self.exportText(text);
    };

    /**
     * Reads what the reading made of the run: the notices (`answer` when a
     * decision just answered them), the tables unless `tables` is false and
     * known, the rows and the two counts of files. Each memo is read once.
     */
    const loadResults = async ({ tables = true } = {}) => {
        const mine = nextLoad();
        const run = self.run();
        const counts = (run && run.counts) || {};
        const files = (counts.total || 0) + (counts.set_aside || 0) > 0;
        const [notices, tableList, rowList, unplaced, aside] =
            await Promise.all([
                store.memo(keys.toDecide, () => api.toDecide(runId)),
                counts.table
                    ? tables || !tablesAnswer.length
                        ? store.memo(keys.tables, () => api.tables(runId))
                        : { tables: tablesAnswer }
                    : { tables: [] },
                store.memo(keys.rows("all"), () => api.rows(runId)),
                files
                    ? store.memo(keys.files("unplaced", 1), () =>
                          api.listFiles(runId, { page: 1, unplaced: true }),
                      )
                    : { total: 0 },
                files
                    ? store.memo(keys.files("aside", 1), () =>
                          api.listFiles(runId, { page: 1, aside: true }),
                      )
                    : { total: 0 },
            ]);
        if (!mine() || disposed) return;
        const previous = noticesOf(self.items());
        self.items(notices.items || []);
        settled(mergeSettled(settled(), previous, noticesOf(self.items())));
        tablesAnswer = tableList.tables || [];
        const first = !self.tables().length;
        self.tables(
            tablesAnswer.map((table) => ({
                ...tableView(table),
                counts: table,
            })),
        );
        if (first) {
            self.tablesOpen(
                self
                    .tables()
                    .some(
                        (table) =>
                            table.error ||
                            table.columns.some((c) => c.status === "unknown"),
                    ),
            );
        }
        self.rows(rowList.rows || []);
        loadExport();
        self.unplaced(unplaced.total || 0);
        self.aside(aside.total || 0);
        if (answerLines().length) await loadReference(store, api);
        if (
            noticesOf(self.items()).some((item) =>
                ["unknown_word", "technique"].includes(item.kind),
            )
        ) {
            await familiesOf();
        }
        syncForm();
    };

    const refresh = async ({ answer = null, tables = true } = {}) => {
        if (answer) store.put(keys.toDecide, answer);
        await loadResults({ tables });
    };

    const busyText = (phase) =>
        phase === "preparing"
            ? t(
                  "acBusyPreparing",
                  "The files are being read: wait for the end.",
              )
            : closedNote(phase) || null;

    const failure = async (error) => {
        if (error && error.reason === "gone") {
            fail(error);
            return;
        }
        let text = campaignErrorText(error);
        try {
            await refreshRun();
            if (error && error.reason === "busy") {
                text = busyText(self.phase()) || text;
            }
        } catch {
            /* the refusal is shown whatever the re-read says */
        }
        actionError(text);
        try {
            if (READABLE.has(self.phase())) await refresh();
        } catch (again) {
            if (again && again.reason === "gone") fail(again);
        }
    };

    const deposit = createDeposit({
        api,
        runId,
        phase: () => depositPhase(self.phase()),
        received: () => ((self.run() && self.run().counts) || {}).total || 0,
        busy: self.busy,
        ready: self.ready,
        form,
        error: actionError,
        onError: (error) => fail(error),
        onSent: async () => {
            await refreshRun();
            await self.startRead();
        },
        onStopped: async (reason) => {
            if (reason === "busy") await refreshRun();
        },
        unsent: heldOn(form, "msUnsent", () => ko.observable(null)),
        ...depositLimits(() => limits),
    });
    Object.assign(self, deposit);
    self.hasStored = ko.observable(true);
    self.canRead = ko.pureComputed(
        () =>
            self.ready() &&
            self.editable() &&
            !self.busy() &&
            !self.sending() &&
            !self.collecting(),
    );

    const poller = createRunPoller({
        store,
        onUpdate: async (run) => {
            pollError(null);
            applyRun(run);
            if (phaseOf(run) === "preparing") return;
            try {
                if (READABLE.has(phaseOf(run))) {
                    store.drop("data:", "table:");
                    await loadResults();
                    persist();
                    if (goTableAfterRead && self.rows().length) {
                        goTableAfterRead = false;
                        self.goTable();
                    }
                }
            } catch (error) {
                fail(error);
            }
        },
        onGone: fail,
        onError: (error) => pollError(campaignErrorText(error)),
        isDone: (run) => phaseOf(run) !== "preparing",
    });

    self.startRead = () =>
        serial.run(async () => {
            if (!self.readButton() && !goTableAfterRead) return;
            actionError(null);
            self.busy(true);
            try {
                await api.prepare(runId);
                self.tables([]);
                tablesAnswer = [];
                await refreshRun();
                poller.start();
            } catch (error) {
                await failure(error);
            } finally {
                self.busy(false);
            }
        });

    const perform = (body, { tables = false } = {}) =>
        serial.run(async () => {
            if (!self.editable()) return false;
            actionError(null);
            self.busy(true);
            try {
                const answer = await api.decide(runId, body);
                await refreshRun();
                await refresh({ answer, tables });
                return true;
            } catch (error) {
                await failure(error);
                return false;
            } finally {
                self.busy(false);
            }
        });

    self.press = async (view, button) => {
        if (!self.canPress(view, button)) return;
        if (button.kind === "dictionary") {
            self.openDictionary();
            return;
        }
        if (button.kind === "request") {
            self.requestOpen(self.requestOpen() === view.id ? null : view.id);
            return;
        }
        const choice = self.choiceFor(view);
        const body = button.body(choice());
        const remember =
            button.kind === "decide" &&
            self.canRemember(view) &&
            self.rememberFor(view)() &&
            !["exclude", "set_aside"].includes(body.action);
        const done = await perform(
            remember ? { ...body, remember: true } : body,
            { tables: TABLE_KINDS.has(view.kind) },
        );
        if (done) choice(view.control ? view.control.initial : "");
    };

    self.copyRequest = async (view) => {
        try {
            await navigator.clipboard.writeText(view.request);
        } catch {
            /* the text stays selectable in its box */
        }
    };

    self.setHeader = (table, line) =>
        self.editable() && !self.busy()
            ? perform(headerBody(table, line.number), { tables: true })
            : false;
    self.columnOptions = columnChoices();
    self.columnCaption = t("acColumnCaption", "Unrecognised: map to…");
    self.columnConfig = (column) => ({
        ...pickerConfig(self.columnOptions, self.columnCaption),
        value: ko.observable(column.choice),
        onSelect: (picked) => self.changeColumn(column, picked.id),
    });
    self.controlConfig = (view) => ({
        ...pickerConfig(view.control.options, view.control.caption),
        value: self.choiceFor(view),
    });
    self.changeColumn = (column, choice) => {
        const body = columnBody(column, choice);
        if (body && self.editable() && !self.busy()) {
            perform(body, { tables: true });
        }
    };
    self.headerLabel = (number) =>
        tv("acHeaderLine", "Use line {n} as the header row", { n: number });
    self.toggleTables = () => self.tablesOpen(!self.tablesOpen());

    self.openFiles = (filter, event) => {
        self.filesPanel({
            store,
            runId,
            run: self.run,
            filter,
            opener: event && event.currentTarget,
            onClose: () => self.filesPanel(null),
            onChanged: () => refresh(),
        });
    };
    self.seeLine = (line, event) => self.openFiles(line.action, event);
    self.openAll = (data, event) => self.openFiles("all", event);
    self.openSettings = (data, event) => {
        self.settings({
            store,
            opener: event && event.currentTarget,
            onClose: () => self.settings(null),
        });
    };
    self.openDictionary = () =>
        self.dictionary({
            api,
            store,
            readOnly: ko.pureComputed(() => !self.editable()),
            onClose: () => self.dictionary(null),
            onChanged: () => {},
        });

    self.switchConfig = {
        label: t(
            "acIncludeExisting",
            "Add the analyses already recorded for this document to the table",
        ),
        subtitle: t(
            "acIncludeExistingSentence",
            "The document's existing analyses appear in the table, even without a file in this campaign: you can fill in their empty fields or place them on the image. No value already entered is replaced.",
        ),
        setvalue: (switchModel) => {
            if (self.editable() && !self.busy()) {
                switchModel.value(!switchModel.value());
            }
        },
    };
    const optionSwitch = self.includeExisting.subscribe((value) => {
        if (applying) return;
        serial.run(async () => {
            const run = self.run();
            const body = changedOptions(
                run && run.options,
                optionsOf({
                    ...formOf(run && run.options),
                    includeExisting: value,
                }),
            );
            if (!body || !self.editable()) return;
            actionError(null);
            self.busy(true);
            try {
                await api.setOptions(runId, body);
                await refreshRun();
                if (self.phase() === "review") await refresh({ tables: false });
            } catch (error) {
                await failure(error);
                applyRun(self.run());
            } finally {
                self.busy(false);
            }
        });
    });

    self.goTable = () => params.goToStep?.(stepNameOf("table", "ac"));
    self.goLink = () => {
        const link = self.link();
        if (link) params.goToStep?.(stepNameOf(link.step, "ac"));
    };
    self.addMeasurement = () =>
        serial.run(async () => {
            if (!self.editable() || self.busy()) return;
            actionError(null);
            self.busy(true);
            try {
                await api.addRow(runId);
                await refreshRun();
                if (self.phase() === "review") {
                    self.goTable();
                } else {
                    goTableAfterRead = true;
                    await api.prepare(runId);
                    await refreshRun();
                    poller.start();
                }
            } catch (error) {
                goTableAfterRead = false;
                await failure(error);
            } finally {
                self.busy(false);
            }
        });

    if (form) {
        form.save = () =>
            whileSaving(form, async () => {
                persist();
                if (!self.complete()) {
                    const text = t(
                        "acReadFirst",
                        "Read the files first: this step is complete once at least one measurement has been identified.",
                    );
                    saveFailedAlert(params, text);
                    form.error(text);
                }
            });
    }

    self.dispose = () => {
        disposed = true;
        poller.stop();
        deposit.dispose();
        optionSwitch.dispose();
    };

    const initialise = async () => {
        if (!runId) {
            actionError(campaignErrorText("gone"));
            self.ready(true);
            return;
        }
        try {
            const known = await store.memo(keys.limits, async () => {
                const seq = store.reserve();
                const answer = await api.run(runId, { with: ["limits"] });
                store.seed(answer, seq);
                return answer.limits;
            });
            if (known) {
                limits = known;
                deposit.setLimits(known);
            } else {
                store.drop(keys.limits);
            }
            applyRun(await store.run());
            const saved = form?.savedData?.() || form?.value?.() || null;
            if (read() === null && saved && saved.files !== undefined) {
                read(saved.files);
            }
            if (self.phase() === "preparing") {
                poller.start();
            } else if (READABLE.has(self.phase())) {
                await loadResults();
                if (read() === null) persist();
            } else if (form) {
                self.complete(false);
            }
        } catch (error) {
            fail(error);
        }
        self.ready(true);
    };

    initialise();
};

ko.components.register("ac-data-step", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
