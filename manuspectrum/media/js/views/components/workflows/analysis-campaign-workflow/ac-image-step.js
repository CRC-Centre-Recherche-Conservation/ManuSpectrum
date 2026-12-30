/**
 * Analysis campaign workflow, step "Location".
 *
 * The page image of the Document (Arches' IIIF viewer, applied as the
 * `iiif-annotation` card applies it, its template extended through the blocks
 * `tabs`, `sidepanel`, `content_management` and `gallery_header`) and the list
 * of the campaign's measurements by page. A click is a point, a dragged
 * rectangle a zone, a click on a point another row holds the same measurement
 * point; « No position » decides a row needs none and « Validate the page »
 * confirms the positions an annotation export gave. Every gesture is one
 * `POST placements`; the last ones can be taken back. Decisions live in
 * `utils/analysis-campaign/{gestures,image-marks,image-list,place}`: the
 * component binds them.
 *
 * The viewer reads Presentation 2: the server names the manifest it can read
 * (`viewer_manifest`). The front sends pixels of the served image, measured on
 * the tile layer of the page shown (`place.frameOf`). Arches rebuilds the
 * component whenever the step saves, so the tool, the row, the page, the view
 * and the undo stack are held on the form (`heldOn`).
 */
import ko from "knockout";
import arches from "arches";
import L from "leaflet";
import "leaflet-draw";
import IIIFViewerViewmodel from "views/components/iiif-viewer";
import { createCampaignApi } from "utils/analysis-campaign/api";
import {
    arrowTarget,
    clearGesture,
    coordinateGesture,
    countsText,
    dropGone,
    findLayer,
    foreignRows,
    foreignText,
    groupLabel,
    keepGesture,
    liveText,
    modeOf,
    modeText,
    MULTIPLE,
    noneForeignGesture,
    noneGesture,
    placeable,
    pointGesture,
    positionLines,
    pushUndo,
    readOnlyZone,
    removeGesture,
    rowLine,
    shortcutOf,
    SINGLE,
    snapshot,
    validateGesture,
    zoneGesture,
    zonesToCheck,
} from "utils/analysis-campaign/gestures";
import {
    canvasOfPage,
    groupsOf,
    nextToPlace,
    pageOfCanvas,
    positionCount,
    positionsOf,
    rovingOrder,
    stateOf,
} from "utils/analysis-campaign/image-list";
import {
    drawMarks,
    drawZones,
    marksOf,
    zonesOf,
} from "utils/analysis-campaign/image-marks";
import {
    DEFAULT_OPACITY,
    chosenImage,
    clampOpacity,
    frameCoordinateGesture,
    frameGesture,
    imagesOfRow,
    mapOffered,
    mapRefusalText,
    overlayOf,
} from "utils/analysis-campaign/map-overlay";
import { imageNote, imageValue } from "utils/analysis-campaign/image-step";
import { frameOf, framesOf } from "utils/analysis-campaign/place";
import { editable, stepComplete, whereTo } from "utils/analysis-campaign/run";
import { campaignStoreFor } from "utils/analysis-campaign/run-store";
import { t, tv } from "utils/i18n";
import { saveFailedAlert } from "utils/measurement-files/alerts";
import { campaignErrorText } from "utils/analysis-campaign/messages";
import { phase as phaseOf } from "utils/measurement-files/run-state";
import { stepNameOf } from "utils/measurement-files/steps";
import {
    heldOn,
    persistValue,
    whileSaving,
} from "utils/measurement-files/step-state";
import { createToaster } from "utils/measurement-files/toast";
import { createStepErrors } from "views/components/workflows/measurement-files-workflow/mf-step-errors";
import template from "templates/views/components/workflows/analysis-campaign-workflow/ac-image-step.htm";

const TOAST_MS = 7000;
/**
 * The viewer reads the annotations of every page in one batch when it gets its
 * manifest after its annotation nodes exist; the nodes it builds before the
 * manifest ask, 100 ms later, for every page one by one unless a batch has
 * answered. The manifest is therefore given `settle` ms after the nodes were
 * built (`wait` ms at most when they never are).
 */
export const annotationTiming = { settle: 150, wait: 3000 };
const SHOWN_PHASES = ["review", "writing", "written"];
const ZONE_STYLE = { className: "ac-draw" };

/** A refusal that says the row, or the run's state, is no longer what the list showed. */
const staleRow = (error) =>
    Boolean(error) && (error.reason === "gone" || error.reason === "busy");

let instances = 0;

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
    const errors = createStepErrors();
    instances += 1;
    let disposed = false;
    let rectangle = null;
    let wiredMap = null;
    let mapHandlers = null;
    let aimMarker = null;
    let markGroup = null;
    let zoneGroup = null;
    let zonesEffect = null;
    let marksEffect = null;
    let overlay = null;
    let overlayEffect = null;
    let frameToken = 0;

    // Held on the form: Arches rebuilds the step's component around a save.
    const held = heldOn(form, "msCampaignImage", () => ({
        tool: ko.observable("point"),
        mode: ko.observable(SINGLE),
        currentId: ko.observable(null),
        canvas: null,
        view: null,
        undo: [],
    }));

    // The points the viewer draws on the page shown: what a click can hit.
    const drawn = new Set();
    const noteFeature = (feature, layer) => {
        readOnlyZone(feature, layer);
        if (typeof layer.getLatLng === "function") {
            const properties = feature.properties || {};
            drawn.add({
                layer,
                resourceId: properties.resourceId,
                nodeId: properties.nodeId,
            });
        }
    };
    const drawnPoints = () => {
        const map = self.map();
        const found = [];
        for (const entry of [...drawn]) {
            if (!map || !map.hasLayer(entry.layer)) {
                drawn.delete(entry);
            } else {
                found.push({
                    resourceId: entry.resourceId,
                    nodeId: entry.nodeId,
                    latlng: entry.layer.getLatLng(),
                });
            }
        }
        return found;
    };

    IIIFViewerViewmodel.apply(self, [
        {
            activeTab: "measurements",
            showGallery: true,
            onEachFeature: noteFeature,
            ...(held.view
                ? { center: held.view.center, zoom: held.view.zoom }
                : {}),
        },
    ]);
    // Knockout 3.5 hands a subscriber of `manifestData` the old value of a
    // pure computed that started following it later: kept awake from here, the
    // pages are current when the annotation nodes ask for their batch.
    const keepPages = self.canvases.subscribe(() => {});
    self.showModeSelector(false);
    self.editManifest(false);
    self.expandGallery(false);

    self.complete = form?.complete || ko.observable(false);
    self.ready = ko.observable(false);
    self.error = errors.error;
    self.canDismiss = errors.canDismiss;
    self.dismissError = errors.dismiss;
    self.notice = ko.observable(null);
    self.busy = ko.observable(false);
    self.source = ko.observable(null);
    self.rows = ko.observable([]);
    self.pages = ko.observable([]);
    self.componentZones = ko.observable([]);
    self.zoneNode = ko.observable(null);
    self.toast = ko.observable(null);
    self.live = ko.observable("");
    self.aim = ko.observable(false);
    self.coordinates = ko.observable("");
    self.preciseOpen = ko.observable(false);
    self.togglePrecise = () => self.preciseOpen(!self.preciseOpen());
    self.frame = ko.observable(null);
    self.tool = held.tool;
    self.mode = held.mode;
    self.moving = ko.observable(null);
    self.selectedPosition = ko.observable(null);
    // The rectangle a map drag adjusts: only a position the person chose.
    self.adjustTarget = ko.observable(null);
    self.positionFocus = ko.observable(null);
    self.keepConfirm = ko.observable(null);
    self.noneConfirm = ko.observable(false);
    self.modeName = `campaign-image-mode-${instances}`;
    self.currentId = held.currentId;
    self.undoStack = ko.observable(held.undo);
    self.coordinatesId = `campaign-image-coordinates-${instances}`;
    self.mapImageId = `campaign-image-map-${instances}`;
    self.opacityId = `campaign-image-opacity-${instances}`;
    self.coordinatesHint = t("acImageCoordinatesHint", "x y   or   x y w h");

    const toaster = createToaster((value) => self.toast(value), TOAST_MS);
    self.dismissToast = toaster.dismiss;

    self.where = ko.pureComputed(() => whereTo(self.source(), "image"));
    self.note = ko.pureComputed(() => imageNote(self.where()));
    self.editable = ko.pureComputed(() => editable(self.source()));
    self.shown = ko.pureComputed(
        () => !self.where() && SHOWN_PHASES.includes(phaseOf(self.source())),
    );
    self.closedNote = ko.pureComputed(() =>
        self.shown() && !self.editable()
            ? t(
                  "acImageClosed",
                  "The campaign has been created: the positions can no longer be modified.",
              )
            : "",
    );
    self.noImage = ko.pureComputed(
        () => self.ready() && self.shown() && !self.pages().length,
    );
    self.showViewer = ko.pureComputed(
        () => self.ready() && self.shown() && self.pages().length > 0,
    );
    self.undoable = ko.pureComputed(() => self.undoStack().length > 0);
    self.opacity = ko.observable(DEFAULT_OPACITY);
    const imageChoice = ko.observable(null);

    const groupViews = ko.pureComputed(() =>
        groupsOf(self.rows(), self.pages()),
    );
    // A row listed under several pages carries its positions panel under the page shown, else under its first.
    const panelGroup = () => {
        const groups = groupViews();
        const id = self.currentId();
        const holding = groups.filter((group) =>
            group.rows.some((row) => row.id === id),
        );
        const shown = currentPage();
        return (
            holding.find((group) => group.page === shown) || holding[0] || null
        );
    };
    self.groups = ko.pureComputed(() => {
        const home = panelGroup();
        return groupViews().map((group) => ({
            key: group.key,
            page: group.page,
            label: groupLabel(group),
            countsLine: countsText(group.counts),
            noImage: Boolean(group.page && !group.page.placeable),
            lines: group.rows.map((row) => ({
                ...rowLine(row),
                panel: group === home && row.id === self.currentId(),
            })),
        }));
    });
    const foreignOfPage = () => {
        const group = pageGroup();
        return group ? foreignRows(group.rows) : [];
    };
    self.foreignCount = ko.pureComputed(() => foreignOfPage().length);
    self.foreignLabel = ko.pureComputed(() => foreignText(self.foreignCount()));
    const order = ko.pureComputed(() => rovingOrder(groupViews()));
    self.tabId = ko.pureComputed(() => self.currentId() || order()[0] || null);
    // A row with frames on several pages is listed under each: the id names the page group too.
    self.rowId = (id, group = 0) => `ac-image-row-${instances}-${group}-${id}`;

    const currentRow = () =>
        self.rows().find((row) => row.id === self.currentId()) || null;
    const currentPage = () =>
        pageOfCanvas(self.pages(), self.canvases(), self.canvas());
    self.mapOffered = ko.pureComputed(() => mapOffered(currentRow()));
    self.mapImages = ko.pureComputed(() => imagesOfRow(currentRow()));
    self.imageChoice = ko.pureComputed({
        read: () => chosenImage(currentRow(), imageChoice()),
        write: (id) => imageChoice(id),
    });
    const pageGroup = () => {
        const page = currentPage();
        return page
            ? groupViews().find((group) => group.page === page) || null
            : null;
    };
    self.toValidate = ko.pureComputed(() => {
        const group = pageGroup();
        const rows = group
            ? group.rows.filter(
                  (row) => placeable(row) && stateOf(row) === "to_check",
              ).length
            : 0;
        return rows + zonesToCheck(self.componentZones(), currentPage()).length;
    });

    // Positions -----------------------------------------------------------

    self.positionCount = ko.pureComputed(() =>
        positionCount(currentRow() || {}),
    );
    self.positionLines = ko.pureComputed(() =>
        positionLines(currentRow(), self.pages()),
    );
    self.modeSentence = ko.pureComputed(() =>
        modeText(self.mode(), {
            count: self.positionCount(),
            moving: self.moving(),
        }),
    );
    self.multiple = ko.pureComputed(
        () => modeOf(currentRow() || {}, self.mode()) === MULTIPLE,
    );
    self.panelOpen = ko.pureComputed(
        () => self.multiple() || self.positionCount() >= 2,
    );
    self.modeLocked = ko.pureComputed(() => {
        const row = currentRow();
        return Boolean(row) && !placeable(row);
    });
    self.modeLockedText = ko.pureComputed(() =>
        self.modeLocked()
            ? t(
                  "acImageModeLocked",
                  "Recorded positions are changed in the analysis record.",
              )
            : "",
    );
    self.modeEnabled = ko.pureComputed(
        () => self.editable() && !self.modeLocked(),
    );
    self.listShown = ko.pureComputed(
        () =>
            self.positionCount() > 0 &&
            (self.multiple() || self.positionCount() >= 2),
    );
    self.positionsLabel = ko.pureComputed(() =>
        tv("acImagePositionsOf", "Positions of {code}", {
            code: (currentRow() && rowLine(currentRow()).code) || "—",
        }),
    );
    self.noneQuestion = ko.pureComputed(() =>
        tv(
            "acImageNoneConfirm",
            "Remove the {n} positions of {code} and record « No position »? Press N again to confirm.",
            {
                n: self.positionCount(),
                code: (currentRow() && rowLine(currentRow()).code) || "—",
            },
        ),
    );
    self.positionId = (index) => `ac-position-${instances}-${index}`;
    self.modeId = (mode) => `${self.modeName}-${mode}`;
    self.modeChoice = ko.pureComputed({
        read: () => self.mode(),
        write: (next) => {
            self.setMode(next);
            // A refused switch puts the radio back where the mode is.
            self.mode.valueHasMutated();
        },
    });

    // Reading -------------------------------------------------------------

    const updateComplete = () => {
        if (form) self.complete(stepComplete("image", self.source()));
    };

    const setRows = (rows) => {
        self.rows(rows);
        store.put(rowsKey, { rows });
        held.undo = dropGone(held.undo, new Set(rows.map((row) => row.id)));
        self.undoStack(held.undo);
    };

    const replaceRows = (changed) => {
        const byRow = new Map(changed.map((row) => [row.id, row]));
        setRows(self.rows().map((row) => byRow.get(row.id) || row));
    };

    const loadRows = async ({ fresh = false } = {}) => {
        if (fresh) store.drop(rowsKey);
        const answer = await store.memo(rowsKey, () => api.rows(runId));
        if (disposed) return;
        const rows = answer.rows || [];
        self.rows(rows);
        held.undo = dropGone(held.undo, new Set(rows.map((row) => row.id)));
        self.undoStack(held.undo);
        if (
            self.currentId() &&
            !rows.some((row) => row.id === self.currentId())
        ) {
            self.currentId(null);
        }
    };

    // The viewer opens on the page of the first row that needs a position:
    // the pages are shown once the rows are read.
    const loadPages = async (rowsRead) => {
        const answer = await api.pages(runId);
        await rowsRead;
        if (disposed) return;
        self.pages(answer.manifest ? answer.pages || [] : []);
        self.componentZones(
            (answer.export && answer.export.component_zones) || [],
        );
        self.zoneNode(answer.zone_node || null);
        if (answer.viewer_manifest && self.pages().length) {
            await nodesSettled;
            if (disposed) return;
            watchManifest();
            self.manifest(answer.viewer_manifest);
            self.getManifestData();
        }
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

    /** The rows or the run changed under the list: reads them again and says so. */
    const recalculate = async () => {
        store.forgetRun();
        const run = await readRun();
        updateComplete();
        if (!run || !SHOWN_PHASES.includes(phaseOf(run))) return;
        try {
            await loadRows({ fresh: true });
        } catch (error) {
            errors.action(campaignErrorText(error));
            return;
        }
        self.notice(
            t(
                "acTableRecalculated",
                "The table has been recalculated: check this measurement again.",
            ),
        );
    };

    const failure = async (error) => {
        if (staleRow(error)) {
            await recalculate();
        } else {
            errors.action(campaignErrorText(error));
        }
    };

    // The page ------------------------------------------------------------

    const readFrame = async () => {
        frameToken += 1;
        const token = frameToken;
        self.frame(null);
        const layer = findLayer(self.map(), self.canvas());
        if (!layer) return;
        try {
            await layer._infoPromise;
        } catch {
            return;
        }
        if (token === frameToken && !disposed) self.frame(frameOf(layer));
    };

    // The page a row chosen before the viewer was ready asked for.
    let pendingPage = null;
    // The page and row the step opened on, until the person chooses another.
    let opening = null;

    const showPage = (page) => {
        if (!self.canvases().length) {
            pendingPage = page;
            return;
        }
        pendingPage = null;
        const canvas = canvasOfPage(self.pages(), self.canvases(), page);
        if (canvas && canvas.id !== self.canvas()) {
            self.zoomToCanvas = true;
            self.selectCanvas(canvas);
        }
    };

    // The row the step should open on: the first one to place on a page, else
    // the first position to check.
    const firstOpen = () => {
        const shown = groupViews().filter((group) => group.page);
        const id = nextToPlace(shown, null);
        if (id) return id;
        const group = shown.find((g) => g.counts.to_check > 0);
        const row = group
            ? group.rows.find((r) => stateOf(r) === "to_check")
            : null;
        return row ? row.id : null;
    };

    /** The current row follows the page shown: kept when it sits there, else the first row to place on it, or none. */
    const followPage = () => {
        const group = pageGroup();
        if (!group) return;
        const row = currentRow();
        if (row && group.rows.includes(row)) return;
        self.currentId(nextToPlace([group], null));
    };

    /** Shows the page of the first row to place and makes that row current. */
    const openOnFirst = () => {
        const id = firstOpen();
        const row = self.rows().find((r) => r.id === id);
        const group = id
            ? groupViews().find((g) => g.rows.includes(row))
            : null;
        if (!group) return;
        opening = { page: group.page, id };
        showPage(group.page);
        if (!self.currentId()) self.currentId(id);
    };

    /** Puts the opening page and row back when the viewer moved off them before the person chose anything. */
    const reopen = () => {
        if (!opening) return;
        const { page, id } = opening;
        opening = null;
        showPage(page);
        if (!self.currentId()) self.currentId(id);
    };

    let following = false;
    const subscriptions = [];
    /** A row holding two or more positions is in mode « multiple », whatever made it current. */
    const syncMode = () => {
        if (positionCount(currentRow() || {}) >= 2) self.mode(MULTIPLE);
    };
    // Another measurement starts in « Single position », unless it already holds two or more.
    subscriptions.push(
        self.currentId.subscribe(() => {
            self.moving(null);
            self.selectedPosition(null);
            self.keepConfirm(null);
            self.noneConfirm(false);
            self.positionFocus(null);
            self.adjustTarget(null);
            self.mode(SINGLE);
            syncMode();
        }),
    );
    subscriptions.push(self.rows.subscribe(syncMode));
    subscriptions.push(
        self.canvas.subscribe((canvas) => {
            if (following) held.canvas = canvas || null;
            readFrame();
            if (following) followPage();
        }),
    );
    // The core viewer shows the first page once the manifest is read and asks
    // to fit it: a held page and view are put back after it; a first visit
    // opens on the page of the first row that needs a position.
    const heldCanvas = held.canvas;
    const watchManifest = () => {
        subscriptions.push(
            self.manifestData.subscribe((manifestData) => {
                if (!manifestData) return;
                if (held.view) self.zoomToCanvas = false;
                const wanted = pendingPage;
                pendingPage = null;
                if (wanted) {
                    showPage(wanted);
                } else if (heldCanvas) {
                    const again = self
                        .canvases()
                        .find((c) => c.id === heldCanvas);
                    if (again && again.id !== self.canvas()) {
                        self.selectCanvas(again);
                    }
                } else {
                    openOnFirst();
                }
                held.canvas = self.canvas() || null;
                following = true;
            }),
        );
    };

    // The viewer draws every annotation node its user may read, on by default;
    // the manifest is given once they are built (`annotationTiming`).
    let settleTimer = null;
    let waitTimer = null;
    const nodesSettled = new Promise((resolve) => {
        const settled = () => {
            clearTimeout(settleTimer);
            clearTimeout(waitTimer);
            resolve();
        };
        waitTimer = setTimeout(settled, annotationTiming.wait);
        subscriptions.push(
            self.annotationNodes.subscribe((nodes) => {
                for (const node of nodes) node.active(true);
                clearTimeout(settleTimer);
                settleTimer = setTimeout(settled, annotationTiming.settle);
            }),
        );
    });

    // Gestures ------------------------------------------------------------

    const focusRow = (id) =>
        setTimeout(() => {
            const group = Math.max(self.groups().indexOf(pageGroup()), 0);
            const button =
                document.getElementById(self.rowId(id, group)) ||
                document.querySelector(
                    `[id^="ac-image-row-${instances}-"][id$="-${id}"]`,
                );
            if (button) button.focus();
        }, 0);

    const say = (text) => self.live(text);

    /** The next row to place after *fromId*: on this page, else on the next page that holds one. */
    const advance = (fromId) => {
        const group = pageGroup();
        if (!group) return;
        const groups = groupViews();
        const next = nextToPlace(groups, fromId);
        if (next) {
            self.currentId(next);
            if (!group.rows.some((row) => row.id === next)) {
                const target = groups.find((g) =>
                    g.rows.some((row) => row.id === next),
                );
                if (target) showPage(target.page);
            }
            focusRow(next);
        } else {
            focusRow(fromId);
        }
    };

    const cellSourceOf = (row) =>
        row && row.cells && row.cells.position && row.cells.position.source;

    const focusPosition = (index) =>
        setTimeout(() => {
            const button = document.getElementById(self.positionId(index));
            if (button) button.focus();
        }, 0);

    /** Puts the focus on the radio of the current mode and checks it: a refused switch leaves the DOM radio on the mode asked for, which no observable change redraws. */
    const focusMode = () =>
        setTimeout(() => {
            const radio = document.getElementById(self.modeId(self.mode()));
            if (!radio) return;
            radio.checked = true;
            radio.focus();
        }, 0);

    /** Focus and selection after a position was added, moved, removed or kept: an add leaves the focus where it is. */
    const leavePositions = (result) => {
        self.positionFocus(null);
        self.moving(null);
        self.keepConfirm(null);
        self.noneConfirm(false);
        if (result.action === "add") {
            self.selectedPosition(result.index);
        } else if (result.action === "move") {
            self.selectedPosition(result.index);
            focusPosition(result.index);
        } else if (result.kind === "keep") {
            self.adjustTarget(null);
            self.mode(SINGLE);
            self.selectedPosition(null);
            focusMode();
        } else if (result.count > 0) {
            const next = Math.min(result.index, result.count - 1);
            self.adjustTarget(null);
            self.selectedPosition(null);
            self.positionFocus(next);
            focusPosition(next);
        } else {
            self.adjustTarget(null);
            self.selectedPosition(null);
            focusMode();
        }
    };

    const FRAME_KEYS = ["image", "shape", "x", "y", "w", "h"];
    const sameFrame = (one, other) =>
        Boolean(one) &&
        Boolean(other) &&
        FRAME_KEYS.every((key) => one[key] === other[key]);

    /**
     * *result* with the count of positions the server answered for *row*; an
     * add or a move the server dropped as a duplicate of a position the row
     * held reads as that position selected: the frame sent is looked up in
     * the answer, and `deduped` says it was dropped.
     */
    const answered = (result, row) => {
        const held = row && self.rows().find((other) => other.id === row.id);
        if (!held || !["add", "move"].includes(result.action)) return result;
        const count = positionCount(held);
        const sentFrame = framesOf(result.items[0].position)[result.index];
        const found = positionsOf(held).find((one) =>
            sameFrame(one.position, sentFrame),
        );
        const index = found
            ? found.index
            : Math.min(result.index, Math.max(count - 1, 0));
        return { ...result, count, index, deduped: count < result.count };
    };
    const saidOf = (result) =>
        result.deduped
            ? { kind: "select", index: result.index, items: [] }
            : result;

    /** Whether the server's answer left the positions of *row* as they were before the gesture. */
    const unchangedPositions = (before, row) => {
        const of = (rows) => {
            const found = rows.find((other) => other.id === row.id);
            return JSON.stringify(
                framesOf(found && found.cells.position?.value),
            );
        };
        return of(before) === of(self.rows());
    };

    const afterGesture = (sent, row, before) => {
        const result = answered(sent, row);
        const text = liveText(saidOf(result), row, currentPage());
        const unchanged =
            ["add", "move"].includes(result.action) &&
            row &&
            unchangedPositions(before, row);
        if (unchanged) {
            toaster.show({ text, undo: false });
        } else {
            const entry = snapshot(before, result.items, text, result.zones);
            held.undo = pushUndo(held.undo, entry);
            self.undoStack(held.undo);
            toaster.show({ text, undo: true });
        }
        say(text);
        const added = result.action === "add";
        const moved = result.action === "move";
        if (
            moved ||
            added ||
            ["remove", "keep", "clear"].includes(result.kind)
        ) {
            leavePositions(result);
        } else if (["point", "zone", "same", "none"].includes(result.kind)) {
            advance(row ? row.id : null);
        } else {
            focusRow(row ? row.id : self.tabId());
        }
    };

    /** The component zones the server holds as checked, as the list of its answer says. */
    const checkZones = (answer) => {
        if (!Array.isArray(answer.confirmed_zones)) return;
        const checked = new Set(answer.confirmed_zones);
        self.componentZones(
            self.componentZones().map((zone) => ({
                ...zone,
                confirmed: checked.has(zone.key),
            })),
        );
    };

    /** Sends a gesture's items in one call; a refusal is said, not sent. `true` when the server took it. */
    const apply = async (result, row) => {
        if (result.kind === "select") {
            self.selectedPosition(result.index);
            self.adjustTarget(result.index);
            say(liveText(result, row, currentPage()));
            focusPosition(result.index);
            return true;
        }
        if (result.refusal) {
            errors.action(
                mapRefusalText(result.refusal, result.reason, result.names),
            );
            return false;
        }
        if (!self.editable()) return false;
        if (self.busy()) {
            const text = mapRefusalText("busy");
            say(text);
            errors.action(text);
            return false;
        }
        errors.action(null);
        self.notice(null);
        self.busy(true);
        let done = false;
        try {
            const before = self.rows();
            const answer = await api.place(runId, result.items, result.zones);
            if (disposed) return false;
            replaceRows(answer.rows || []);
            checkZones(answer);
            afterGesture(result, row, before);
            done = true;
        } catch (error) {
            if (!disposed) await failure(error);
        }
        self.busy(false);
        return done;
    };

    const context = () => ({
        rows: self.rows(),
        row: currentRow(),
        page: currentPage(),
        pages: self.pages(),
        frame: self.frame(),
        mode: modeOf(currentRow() || {}, self.mode()),
        moving: self.moving(),
        selected: self.adjustTarget(),
    });

    const place = (result) => apply(result, currentRow());

    // Esc during a drag cancels the drawing; the release that follows is part
    // of that gesture and its click places nothing.
    let pressed = false;
    let cancelledPress = false;

    const mapClick = (event) => {
        if (cancelledPress) {
            cancelledPress = false;
            return;
        }
        if (self.tool() !== "point") return;
        const map = self.map();
        place(
            pointGesture({
                ...context(),
                latlng: event.latlng,
                zoom: map.getZoom(),
                features: drawnPoints(),
                zoneNode: self.zoneNode(),
            }),
        );
    };

    const armZone = () => {
        if (!rectangle) return;
        if (
            ["zone", "map"].includes(self.tool()) &&
            self.editable() &&
            !disposed
        ) {
            rectangle.enable();
        } else {
            rectangle.disable();
        }
    };

    const zoneDrawn = (event) => {
        const bounds = event.layer.getBounds();
        const draw = self.tool() === "map" ? frameGesture : zoneGesture;
        place(
            draw({
                ...context(),
                a: bounds.getSouthWest(),
                b: bounds.getNorthEast(),
            }),
        );
        armZone();
    };

    self.chooseTool = (tool) => {
        self.tool(tool);
        armZone();
    };
    subscriptions.push(self.editable.subscribe(armZone));
    subscriptions.push(
        self.mapOffered.subscribe((offered) => {
            if (!offered && self.tool() === "map") self.chooseTool("point");
        }),
    );

    // The handlers return nothing: a truthy value would let the browser act.
    const codeOfRow = () => (currentRow() && rowLine(currentRow()).code) || "—";
    const focusById = (id) =>
        setTimeout(() => {
            const element = document.getElementById(id);
            if (element) element.focus();
        }, 0);

    self.placeNone = () => {
        const row = currentRow();
        if (
            row &&
            placeable(row) &&
            self.positionCount() >= 2 &&
            !self.noneConfirm()
        ) {
            self.keepConfirm(null);
            self.noneConfirm(true);
            say(self.noneQuestion());
            focusById(`${self.modeName}-none-confirm`);
            return;
        }
        self.noneConfirm(false);
        const result = noneGesture(context());
        if (result.refusal === "already_none") {
            say(mapRefusalText(result.refusal));
            advance(self.currentId());
            return;
        }
        place(result);
    };
    self.placeForeignNone = () => {
        apply(noneForeignGesture({ rows: foreignOfPage() }), null);
    };
    const validation = () => {
        const group = pageGroup();
        return validateGesture({
            rows: group ? group.rows : [],
            zones: self.componentZones(),
            page: currentPage(),
        });
    };
    // Offered only when the click would send something.
    self.canValidate = ko.pureComputed(() => !validation().refusal);
    self.validatePage = () => {
        apply(validation(), null);
    };
    self.placeAtCentre = () => {
        const map = self.map();
        if (!map) return;
        place(
            pointGesture({
                ...context(),
                latlng: map.getCenter(),
                zoom: map.getZoom(),
                features: drawnPoints(),
                zoneNode: self.zoneNode(),
            }),
        );
    };
    self.placeTyped = () => {
        const text = self.coordinates();
        const type =
            self.tool() === "map" ? frameCoordinateGesture : coordinateGesture;
        place(type({ ...context(), text })).then((done) => {
            if (done) self.coordinates("");
        });
    };

    const takeBack = async () => {
        if (self.busy() || !self.editable() || !held.undo.length) return;
        const entry = held.undo[held.undo.length - 1];
        toaster.dismiss();
        self.busy(true);
        try {
            const answer = await api.place(runId, entry.items, entry.zones);
            if (disposed) return;
            held.undo = held.undo.slice(0, -1);
            replaceRows(answer.rows || []);
            checkZones(answer);
            self.undoStack(held.undo);
            const text = t("mfToastUndone", "Last action undone");
            toaster.show({ text, undo: false });
            say(text);
            focusRow(entry.rows[0] || self.tabId());
        } catch (error) {
            if (!disposed) await failure(error);
        }
        self.busy(false);
    };
    self.undoLast = () => {
        takeBack();
    };

    // Positions: the mode, the panel ----------------------------------------

    const keepCancelledText = () =>
        t("acImageKeepCancelled", "Return cancelled.");

    const cancelPending = () => {
        const wasMoving = self.moving() !== null;
        const keeping = Boolean(self.keepConfirm());
        const asking = keeping || self.noneConfirm();
        const pending = wasMoving || asking;
        self.moving(null);
        self.keepConfirm(null);
        self.noneConfirm(false);
        self.adjustTarget(null);
        if (wasMoving) say(t("acImageMoveCancelled", "Move cancelled."));
        if (keeping) say(keepCancelledText());
        if (asking) focusMode();
        return pending;
    };
    self.cancelNone = () => {
        self.noneConfirm(false);
        focusMode();
    };

    /** Mode « multiple » turns on at once; « single » with two or more positions first asks which one to keep. */
    self.setMode = (next) => {
        if (next === self.mode() || ![SINGLE, MULTIPLE].includes(next)) return;
        if (!self.modeEnabled()) {
            if (self.modeLocked()) say(self.modeLockedText());
            return;
        }
        self.moving(null);
        self.noneConfirm(false);
        if (next === SINGLE && self.positionCount() >= 2) {
            const lines = self.positionLines();
            self.keepConfirm({
                choices: lines.map((line) => ({
                    index: line.index,
                    text: line.text,
                })),
                keep: ko.observable(
                    self.selectedPosition() !== null
                        ? self.selectedPosition()
                        : 0,
                ),
            });
            say(
                t(
                    "acImageKeepQuestion",
                    "Back to a single position keeps one.",
                ),
            );
            focusById(`${self.modeName}-keep-select`);
            return;
        }
        self.keepConfirm(null);
        self.mode(next);
        say(
            next === MULTIPLE
                ? tv(
                      "acImageModeOn",
                      "Multiple positions on for {code}: each click adds a position.",
                      { code: codeOfRow() },
                  )
                : t(
                      "acImageModeSingle",
                      "A click places or moves the position.",
                  ),
        );
    };
    self.toggleMode = () =>
        self.setMode(self.mode() === MULTIPLE ? SINGLE : MULTIPLE);
    self.confirmKeep = () => {
        const confirm = self.keepConfirm();
        if (!confirm) return;
        const result = keepGesture({
            row: currentRow(),
            index: Number(confirm.keep()),
        });
        place(result).then((done) => {
            if (done) {
                say(
                    tv(
                        "acImageModeOff",
                        "Multiple positions off for {code}: one position kept.",
                        { code: codeOfRow() },
                    ),
                );
            }
        });
    };
    self.cancelKeep = () => {
        self.keepConfirm(null);
        say(keepCancelledText());
        focusMode();
    };
    /** Esc in the toolbar closes the question being asked. */
    self.onToolbarKey = (data, event) => {
        if (event.key === "Escape" && cancelPending()) {
            event.preventDefault();
            return false;
        }
        return true;
    };

    self.showPosition = (index) => {
        self.positionFocus(null);
        self.selectedPosition(index);
        self.adjustTarget(index);
        say(
            tv("acImagePositionSelected", "Position {k} of {code} selected.", {
                k: index + 1,
                code: codeOfRow(),
            }),
        );
    };
    self.movePosition = (index, { later = false } = {}) => {
        if (!self.editable() || !placeable(currentRow())) return;
        self.selectedPosition(index);
        self.moving(index);
        say(modeText(self.mode(), { moving: index }));
        const focusMap = () => {
            const map = self.map();
            const container = map && map.getContainer && map.getContainer();
            if (container && container.focus) container.focus();
        };
        if (later) setTimeout(focusMap, 0);
        else focusMap();
    };
    self.removePosition = (index) => {
        place(removeGesture({ row: currentRow(), index }));
    };
    /** The pencil of a row of the list: the row's one position is moved by the next gesture; with two or more, its positions list opens. */
    self.editRow = (id) => {
        self.selectRow(id);
        const row = currentRow();
        if (!row || !self.editable() || !placeable(row)) return;
        if (positionCount(row) >= 2) {
            focusPosition(self.positionTab());
        } else if (positionCount(row) === 1) {
            self.movePosition(0, { later: true });
        }
    };
    /** The trash of a row of the list: takes every position of the row away (never « No position », which is the job of N). */
    self.deleteRow = (id) => {
        self.selectRow(id);
        const row = currentRow();
        if (!row || !self.editable() || !placeable(row)) return;
        if (cellSourceOf(row) === "annotations") return;
        if (positionCount(row) >= 2) {
            place(clearGesture({ row }));
        } else if (positionCount(row) === 1) {
            self.removePosition(0);
        }
    };
    self.nextToPlace = () => {
        self.moving(null);
        advance(self.currentId());
    };
    self.positionTab = ko.pureComputed(() => {
        const wanted =
            self.positionFocus() !== null
                ? self.positionFocus()
                : self.selectedPosition() !== null
                  ? self.selectedPosition()
                  : 0;
        return Math.min(wanted, Math.max(self.positionCount() - 1, 0));
    });
    self.onPositionKey = (data, event) => {
        const line = ko.dataFor(event.target);
        if (!line || typeof line.index !== "number") return true;
        if (!event.target.closest?.(".ac-position-text")) return true;
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            const step = event.key === "ArrowDown" ? 1 : -1;
            const next = Math.min(
                Math.max(line.index + step, 0),
                self.positionCount() - 1,
            );
            self.positionFocus(next);
            focusPosition(next);
            return false;
        }
        if (event.key === "Enter") {
            event.preventDefault();
            self.showPosition(line.index);
            return false;
        }
        if (event.key !== "Delete" && event.key !== "Backspace") return true;
        event.preventDefault();
        self.removePosition(line.index);
        return false;
    };

    // The list ------------------------------------------------------------

    self.selectRow = (id) => {
        opening = null;
        self.currentId(id);
        const group = groupViews().find((g) => g.rows.some((r) => r.id === id));
        if (group && group.page) showPage(group.page);
        focusRow(id);
    };
    self.goToGroup = (group) => {
        opening = null;
        if (group.page) showPage(group.page);
    };
    self.onListKey = (data, event) => {
        if (event.key === "Escape" && cancelPending()) {
            event.preventDefault();
            return false;
        }
        if (event.key === "Enter" && event.target.closest?.(".ac-image-row")) {
            event.preventDefault();
            if (!self.currentId()) self.currentId(self.tabId());
            self.placeAtCentre();
            return false;
        }
        if (event.target.closest?.(".ac-positions")) return true;
        const target = arrowTarget(order(), self.currentId(), event.key);
        if (target === null) return true;
        event.preventDefault();
        self.selectRow(target);
        return false;
    };
    self.onKey = (data, event) => {
        if (event.key === "Escape" && cancelPending()) {
            event.preventDefault();
            return false;
        }
        if (
            event.key === "Enter" &&
            event.target.closest?.(".leaflet-container")
        ) {
            event.preventDefault();
            self.placeAtCentre();
            return false;
        }
        const shortcut = shortcutOf(event);
        if (!shortcut) return true;
        event.preventDefault();
        if (shortcut === "point" || shortcut === "zone") {
            self.chooseTool(shortcut);
            say(
                shortcut === "point"
                    ? t("acImageToolPoint", "Point tool")
                    : t("acImageToolZone", "Zone tool"),
            );
        } else if (shortcut === "mode") {
            self.toggleMode();
        } else if (shortcut === "none") {
            self.placeNone();
        } else {
            self.validatePage();
        }
        return false;
    };

    // The map -------------------------------------------------------------

    const redrawMarks = () => {
        if (markGroup) {
            const page = currentPage();
            drawMarks(
                L,
                markGroup,
                marksOf(self.rows(), self.frame(), {
                    current: self.currentId(),
                    page: page ? page.canvas : null,
                    selected: self.selectedPosition(),
                    moving: self.moving(),
                }),
            );
        }
    };

    const removeOverlay = () => {
        if (overlay) overlay.remove();
        overlay = null;
    };

    /** The chosen image of the current row, laid in its frame on the page shown while the map tool is on. */
    const redrawOverlay = () => {
        removeOverlay();
        const map = self.map();
        const page = currentPage();
        const found =
            map && self.tool() === "map"
                ? overlayOf({
                      row: currentRow(),
                      frame: self.frame(),
                      page: page ? page.canvas : null,
                      choice: self.imageChoice(),
                      selected: self.selectedPosition(),
                      urlOf: (id, width) => api.imageUrl(runId, id, width),
                  })
                : null;
        if (!found) return;
        overlay = L.imageOverlay(found.url, found.bounds, {
            opacity: clampOpacity(self.opacity.peek()),
            interactive: false,
            className: "ac-map-overlay",
        }).addTo(map);
    };
    subscriptions.push(
        self.opacity.subscribe((value) => {
            if (overlay) overlay.setOpacity(clampOpacity(value));
        }),
    );

    const redrawZones = () => {
        if (zoneGroup) {
            drawZones(
                L,
                zoneGroup,
                zonesOf(self.componentZones(), self.frame(), currentPage()),
            );
        }
    };

    /** Takes every listener and layer the step put on the map it wired. */
    const unwireMap = () => {
        if (marksEffect) marksEffect.dispose();
        if (zonesEffect) zonesEffect.dispose();
        if (overlayEffect) overlayEffect.dispose();
        removeOverlay();
        marksEffect = null;
        zonesEffect = null;
        overlayEffect = null;
        if (wiredMap && mapHandlers) {
            for (const [name, handler] of Object.entries(mapHandlers)) {
                wiredMap.off(name, handler);
            }
        }
        if (rectangle) rectangle.disable();
        if (aimMarker) aimMarker.remove();
        for (const group of [zoneGroup, markGroup]) {
            if (group && wiredMap) wiredMap.removeLayer(group);
        }
        rectangle = null;
        aimMarker = null;
        zoneGroup = null;
        markGroup = null;
        wiredMap = null;
        mapHandlers = null;
    };

    const wireMap = (map) => {
        if (!map) return;
        unwireMap();
        wiredMap = map;
        zoneGroup = L.featureGroup().addTo(map);
        zonesEffect = ko.computed(redrawZones);
        markGroup = L.featureGroup().addTo(map);
        marksEffect = ko.computed(redrawMarks);
        overlayEffect = ko.computed(redrawOverlay);
        mapHandlers = {
            click: mapClick,
            "draw:created": zoneDrawn,
            mousedown: () => {
                pressed = true;
                cancelledPress = false;
            },
            mouseup: () => {
                pressed = false;
            },
            "draw:canceled": () => {
                cancelledPress = pressed;
                if (self.tool() === "zone") self.chooseTool("point");
            },
            moveend: () => {
                const center = map.getCenter();
                held.view = {
                    center: [center.lat, center.lng],
                    zoom: map.getZoom(),
                };
            },
            move: () => {
                if (aimMarker) aimMarker.setLatLng(map.getCenter());
            },
        };
        for (const [name, handler] of Object.entries(mapHandlers)) {
            map.on(name, handler);
        }
        rectangle = new L.Draw.Rectangle(map, { shapeOptions: ZONE_STYLE });
        aimMarker = L.marker(map.getCenter(), {
            interactive: false,
            keyboard: false,
            icon: L.divIcon({ className: "ac-aim", iconSize: [28, 28] }),
        });
        armZone();
        readFrame();
        reopen();
    };
    subscriptions.push(self.map.subscribe(wireMap));
    if (self.map()) wireMap(self.map());
    subscriptions.push(
        self.aim.subscribe((on) => {
            const map = self.map();
            if (!map || !aimMarker) return;
            if (on) {
                aimMarker.setLatLng(map.getCenter());
                aimMarker.addTo(map);
            } else {
                aimMarker.remove();
            }
        }),
    );

    // The step ------------------------------------------------------------

    self.goToDocument = () => params.goToStep?.(stepNameOf("document", "ac"));
    self.goTo = () => {
        const where = self.where();
        if (where && params.goToStep) {
            params.goToStep(stepNameOf(where.step, "ac"));
        }
    };

    if (form) {
        form.save = () =>
            whileSaving(form, async () => {
                form.error(null);
                try {
                    const run = await store.run({ fresh: true });
                    self.source(run);
                    persistValue(form, imageValue(runId, self.rows()));
                    updateComplete();
                } catch (error) {
                    const text = campaignErrorText(error);
                    saveFailedAlert(params, text);
                    form.error(text);
                }
            });
    }

    const coreDispose = self.dispose;
    self.dispose = () => {
        disposed = true;
        clearTimeout(settleTimer);
        clearTimeout(waitTimer);
        toaster.stop();
        subscriptions.forEach((subscription) => subscription.dispose());
        keepPages.dispose();
        unwireMap();
        if (typeof coreDispose === "function") coreDispose.call(self);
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
            if (SHOWN_PHASES.includes(phaseOf(run)) && !self.where()) {
                const rowsRead = loadRows();
                await Promise.all([rowsRead, loadPages(rowsRead)]);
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

ko.components.register("ac-image-step", {
    viewModel: viewModel,
    template: template,
});

export default viewModel;
