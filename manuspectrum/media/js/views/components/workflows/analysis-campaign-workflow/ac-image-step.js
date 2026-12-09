/**
 * Analysis campaign workflow, step "On the image".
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
    coordinateGesture,
    countsText,
    dropGone,
    findLayer,
    groupLabel,
    liveText,
    noneGesture,
    placeable,
    pointGesture,
    pushUndo,
    readOnlyZone,
    rowLine,
    shortcutOf,
    snapshot,
    validateGesture,
    zoneGesture,
} from "utils/analysis-campaign/gestures";
import {
    groupsOf,
    nextToPlace,
    rovingOrder,
    stateOf,
} from "utils/analysis-campaign/image-list";
import { drawMarks, marksOf } from "utils/analysis-campaign/image-marks";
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
import { frameOf } from "utils/analysis-campaign/place";
import { editable, stepComplete, whereTo } from "utils/analysis-campaign/run";
import { campaignStoreFor } from "utils/analysis-campaign/run-store";
import { t } from "utils/i18n";
import { saveFailedAlert } from "utils/measurement-files/alerts";
import { errorText } from "utils/measurement-files/messages";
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
const SHOWN_PHASES = ["review", "writing", "written"];
const ZONE_STYLE = { color: "#1b6ec2", weight: 2, fillOpacity: 0.15 };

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
    let aimMarker = null;
    let markGroup = null;
    let marksEffect = null;
    let overlay = null;
    let overlayEffect = null;
    let frameToken = 0;

    // Held on the form: Arches rebuilds the step's component around a save.
    const held = heldOn(form, "msCampaignImage", () => ({
        tool: ko.observable("point"),
        currentId: ko.observable(null),
        canvas: null,
        view: null,
        undo: [],
    }));

    IIIFViewerViewmodel.apply(self, [
        {
            activeTab: "measurements",
            showGallery: true,
            onEachFeature: readOnlyZone,
            ...(held.view
                ? { center: held.view.center, zoom: held.view.zoom }
                : {}),
        },
    ]);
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
    self.toast = ko.observable(null);
    self.live = ko.observable("");
    self.aim = ko.observable(false);
    self.coordinates = ko.observable("");
    self.frame = ko.observable(null);
    self.tool = held.tool;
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
                  "The campaign has been written: the positions can no longer be changed.",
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
    self.groups = ko.pureComputed(() =>
        groupViews().map((group) => ({
            key: group.key,
            page: group.page,
            label: groupLabel(group),
            countsLine: countsText(group.counts),
            lines: group.rows.map(rowLine),
        })),
    );
    const order = ko.pureComputed(() => rovingOrder(groupViews()));
    self.tabId = ko.pureComputed(() => self.currentId() || order()[0] || null);
    // A row with frames on several pages is listed under each: the id names the page group too.
    self.rowId = (id, group = 0) => `ac-image-row-${instances}-${group}-${id}`;

    const currentRow = () =>
        self.rows().find((row) => row.id === self.currentId()) || null;
    const currentPage = () =>
        self.pages().find((page) => page.service === self.canvas()) || null;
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
        return group
            ? group.rows.filter(
                  (row) => placeable(row) && stateOf(row) === "to_check",
              ).length
            : 0;
    });

    // Reading -------------------------------------------------------------

    const updateComplete = () => {
        if (form) self.complete(stepComplete("image", self.source()));
    };

    const documentId = () => {
        const value = ko.unwrap(params.documentStep);
        return value && typeof value === "object" ? value.document_id : null;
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

    const loadPages = async () => {
        const key = keys.pages(documentId());
        const answer = await store.memo(key, () => api.pages(runId));
        if (!answer.manifest) store.drop(key);
        if (disposed) return;
        self.pages(answer.manifest ? answer.pages || [] : []);
        if (answer.viewer_manifest && self.pages().length) {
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
                errors.action(errorText(error));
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
            errors.action(errorText(error));
            return;
        }
        self.notice(
            t(
                "acTableRecalculated",
                "The table was recalculated: check the row again.",
            ),
        );
    };

    const failure = async (error) => {
        if (staleRow(error)) {
            await recalculate();
        } else {
            errors.action(errorText(error));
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

    const pageCanvas = (page) =>
        page
            ? self.canvases().find((canvas) => canvas.id === page.service) ||
              null
            : null;

    const showPage = (page) => {
        const canvas = pageCanvas(page);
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

    let following = false;
    const subscriptions = [];
    subscriptions.push(
        self.canvas.subscribe((canvas) => {
            held.canvas = canvas || null;
            readFrame();
            if (following) followPage();
        }),
    );
    // The core viewer shows the first page once the manifest is read and asks
    // to fit it: a held page and view are put back after it; a first visit
    // opens on the page of the first row that needs a position.
    const heldCanvas = held.canvas;
    subscriptions.push(
        self.manifestData.subscribe((manifestData) => {
            if (!manifestData) return;
            if (held.view) self.zoomToCanvas = false;
            if (heldCanvas) {
                const again = self.canvases().find((c) => c.id === heldCanvas);
                if (again && again.id !== self.canvas()) {
                    self.selectCanvas(again);
                }
            } else {
                const id = firstOpen();
                const row = self.rows().find((r) => r.id === id);
                const group = id
                    ? groupViews().find((g) => g.rows.includes(row))
                    : null;
                if (group) showPage(group.page);
            }
            following = true;
        }),
    );

    // The viewer draws every annotation node its user may read, on by default.
    subscriptions.push(
        self.annotationNodes.subscribe((nodes) => {
            for (const node of nodes) node.active(true);
        }),
    );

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

    const advance = (fromId) => {
        const group = pageGroup();
        if (!group) return;
        const next = nextToPlace([group], fromId);
        if (next) {
            self.currentId(next);
            focusRow(next);
        } else {
            focusRow(fromId);
        }
    };

    const afterGesture = (result, row, before) => {
        const text = liveText(result, row, currentPage());
        const entry = snapshot(before, result.items, text);
        held.undo = pushUndo(held.undo, entry);
        self.undoStack(held.undo);
        toaster.show({ text, undo: true });
        say(text);
        if (["point", "zone", "same"].includes(result.kind)) {
            advance(row ? row.id : null);
        } else if (row) {
            focusRow(row.id);
        }
    };

    /** Sends a gesture's items in one call; a refusal is said, not sent. */
    const apply = async (result, row) => {
        if (result.refusal) {
            const text = mapRefusalText(result.refusal);
            say(text);
            errors.action(text);
            return;
        }
        if (self.busy() || !self.editable()) return;
        errors.action(null);
        self.notice(null);
        self.busy(true);
        try {
            const before = self.rows();
            const answer = await api.place(runId, result.items);
            if (disposed) return;
            replaceRows(answer.rows || []);
            afterGesture(result, row, before);
        } catch (error) {
            if (!disposed) await failure(error);
        }
        self.busy(false);
    };

    const context = () => ({
        rows: self.rows(),
        row: currentRow(),
        page: currentPage(),
        frame: self.frame(),
    });

    const place = (result) => apply(result, currentRow());

    const mapClick = (event) => {
        if (self.tool() !== "point") return;
        const map = self.map();
        place(
            pointGesture({
                ...context(),
                latlng: event.latlng,
                zoom: map.getZoom(),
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
    self.placeNone = () => {
        place(noneGesture(context()));
    };
    self.validatePage = () => {
        const group = pageGroup();
        apply(validateGesture({ rows: group ? group.rows : [] }), null);
    };
    self.placeAtCentre = () => {
        const map = self.map();
        if (!map) return;
        place(
            pointGesture({
                ...context(),
                latlng: map.getCenter(),
                zoom: map.getZoom(),
            }),
        );
    };
    self.placeTyped = () => {
        const text = self.coordinates();
        const type =
            self.tool() === "map" ? frameCoordinateGesture : coordinateGesture;
        place(type({ ...context(), text })).then(() => {
            if (!self.error()) self.coordinates("");
        });
    };

    const takeBack = async () => {
        if (self.busy() || !self.editable() || !held.undo.length) return;
        const entry = held.undo[held.undo.length - 1];
        toaster.dismiss();
        self.busy(true);
        try {
            const answer = await api.place(runId, entry.items);
            if (disposed) return;
            held.undo = held.undo.slice(0, -1);
            replaceRows(answer.rows || []);
            self.undoStack(held.undo);
            const text = t("mfToastUndone", "Last action cancelled");
            toaster.show({ text, undo: false });
            say(text);
        } catch (error) {
            if (!disposed) await failure(error);
        }
        self.busy(false);
    };
    self.undoLast = () => {
        takeBack();
    };

    // The list ------------------------------------------------------------

    self.selectRow = (id) => {
        self.currentId(id);
        const group = groupViews().find((g) => g.rows.some((r) => r.id === id));
        if (group && group.page) showPage(group.page);
        focusRow(id);
    };
    self.goToGroup = (group) => {
        if (group.page) showPage(group.page);
    };
    self.onListKey = (data, event) => {
        if (event.key === "Enter" && event.target.closest?.(".ac-image-row")) {
            event.preventDefault();
            if (!self.currentId()) self.currentId(self.tabId());
            self.placeAtCentre();
            return false;
        }
        const target = arrowTarget(order(), self.currentId(), event.key);
        if (target === null) return true;
        event.preventDefault();
        self.selectRow(target);
        return false;
    };
    self.onKey = (data, event) => {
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
            const group = pageGroup();
            const here = new Set(group ? group.rows.map((r) => r.id) : []);
            drawMarks(
                L,
                markGroup,
                marksOf(self.rows(), self.frame(), {
                    current: self.currentId(),
                    onPage: (row) => here.has(row.id),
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
        const found =
            map && self.tool() === "map"
                ? overlayOf({
                      row: currentRow(),
                      frame: self.frame(),
                      choice: self.imageChoice(),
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

    const wireMap = (map) => {
        if (!map) return;
        if (marksEffect) marksEffect.dispose();
        if (overlayEffect) overlayEffect.dispose();
        overlayEffect = ko.computed(redrawOverlay);
        markGroup = L.featureGroup().addTo(map);
        marksEffect = ko.computed(redrawMarks);
        map.on("click", mapClick);
        map.on("moveend", () => {
            const center = map.getCenter();
            held.view = {
                center: [center.lat, center.lng],
                zoom: map.getZoom(),
            };
        });
        map.on("move", () => {
            if (aimMarker) aimMarker.setLatLng(map.getCenter());
        });
        rectangle = new L.Draw.Rectangle(map, { shapeOptions: ZONE_STYLE });
        map.on("draw:created", zoneDrawn);
        aimMarker = L.marker(map.getCenter(), {
            interactive: false,
            keyboard: false,
            icon: L.divIcon({ className: "ac-aim", iconSize: [28, 28] }),
        });
        armZone();
        readFrame();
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
                    const text = errorText(error);
                    saveFailedAlert(params, text);
                    form.error(text);
                }
            });
    }

    const coreDispose = self.dispose;
    self.dispose = () => {
        disposed = true;
        toaster.stop();
        subscriptions.forEach((subscription) => subscription.dispose());
        if (marksEffect) marksEffect.dispose();
        if (overlayEffect) overlayEffect.dispose();
        removeOverlay();
        const map = self.map();
        if (map) {
            map.off("click", mapClick);
            map.off("draw:created", zoneDrawn);
        }
        if (rectangle) rectangle.disable();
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
                await Promise.all([loadRows(), loadPages()]);
            }
        } catch (error) {
            if (error && ["gone", "forbidden"].includes(error.reason)) {
                self.source(error);
                updateComplete();
            } else {
                errors.action(errorText(error));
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
