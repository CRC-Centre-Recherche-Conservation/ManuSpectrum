import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const source = vi.hoisted(() => async () => {
    const fs = await import("fs");
    return fs.readFileSync(
        "manuspectrum/templates/views/components/workflows/analysis-campaign-workflow/ac-image-step.htm",
        "utf8",
    );
});
vi.mock("arches", () => ({
    default: {
        activeLanguage: "en",
        translations: {},
        urls: {
            transaction_reverse: (id) => "/tx/" + id,
            analysis_runs: "/api/analysis-batches/runs",
            analysis_fields: "/api/analysis-batches/fields",
            analysis_techniques: "/api/analysis-batches/techniques",
            analysis_settings: "/api/analysis-batches/settings",
            measurement_runs: "/api/measurement-files/runs",
            measurement_codes: "/api/measurement-files/codes",
            measurement_documents: "/api/measurement-files/documents",
            iiifannotationnodes: "/iiifannotationnodes",
            iiifannotations: "/iiifannotations",
            iiifannotations_batch: "/iiifannotations/batch",
        },
    },
}));
vi.mock("js-cookie", () => ({ default: { get: vi.fn() } }));
vi.mock(
    "templates/views/components/workflows/analysis-campaign-workflow/ac-image-step.htm",
    () => ({ default: '<div class="probe"></div>' }),
);

const fakes = vi.hoisted(() => ({
    viewers: [],
    rectangles: [],
    groups: [],
    overlays: [],
    cached: {},
    lateWake: false,
}));

vi.mock("views/components/iiif-viewer", async () => {
    const ko = (await import("knockout")).default;
    const PAGES = [1, 2].map((n) => ({
        id: `https://iiif.test/image/${n}`,
        label: `canvas ${n}`,
    }));
    return {
        default: function (params) {
            fakes.viewers.push(this);
            this.params = params;
            this.map = ko.observable();
            this.canvas = ko.observable();
            this.manifest = ko.observable();
            this.manifestData = ko.observable();
            this.annotationNodes = ko.observableArray();
            this.showModeSelector = ko.observable(true);
            this.editManifest = ko.observable(true);
            this.expandGallery = ko.observable(true);
            this.zoomToCanvas = !(params.zoom && params.center);
            this.canvases = ko.pureComputed(() =>
                this.manifestData() ? PAGES : [],
            );
            this.manifestData.subscribe((data) => {
                if (data) this.canvas(PAGES[0].id);
            });
            this.getCanvasService = (canvas) => canvas.id;
            // The annotation loading of Arches' viewer (iiif-viewer.js 8.2,
            // `buildAnnotationNodes`): a batch when the manifest is read, the
            // per-canvas preload 100 ms after a call that found no canvas.
            this.annotationCounts = ko.observable({});
            let batch = null;
            const batchOnce = () => {
                const ids = this.canvases().map((c) => c.id);
                if (!ids.length) return Promise.resolve(false);
                batch =
                    batch ||
                    window
                        .fetch("/iiifannotations/batch", {
                            method: "POST",
                            body: JSON.stringify({ canvases: ids }),
                        })
                        .then(() => {
                            ids.forEach((id) => (fakes.cached[id] = true));
                            return true;
                        });
                return batch;
            };
            window
                .fetch("/iiifannotationnodes")
                .then((response) => response.text())
                .then((text) =>
                    this.annotationNodes(
                        JSON.parse(text).map((node) => {
                            const preloadAll = () =>
                                this.canvases().forEach((canvas) => {
                                    if (!fakes.cached[canvas.id]) {
                                        window.fetch(
                                            `/iiifannotations?canvas=${canvas.id}&nodeid=${node.nodeid}`,
                                        );
                                    }
                                });
                            const initialise = async () => {
                                const preloading = batchOnce();
                                if (!(await preloading)) {
                                    setTimeout(preloadAll, 100);
                                }
                            };
                            this.manifestData.subscribe(initialise);
                            initialise();
                            return { active: ko.observable(false) };
                        }),
                    ),
                )
                .then(() => {
                    // A binding rendered after the nodes reads the pages.
                    if (fakes.lateWake) this.canvases.subscribe(() => {});
                });
            this.getManifestData = vi.fn(() => this.manifestData({ read: 1 }));
            this.selectCanvas = vi.fn((canvas) => this.canvas(canvas.id));
        },
    };
});
vi.mock("leaflet-draw", () => ({}));
vi.mock("leaflet", () => {
    const layer = (kind) =>
        vi.fn((geometry, options) => ({
            kind,
            geometry,
            options,
            bindTooltip() {
                return this;
            },
        }));
    class Rectangle {
        constructor(map, options) {
            this.map = map;
            this.options = options;
            this.enabled = false;
            this.enables = 0;
            fakes.rectangles.push(this);
        }
        enable() {
            this.enabled = true;
            this.enables += 1;
        }
        disable() {
            this.enabled = false;
        }
    }
    return {
        default: {
            featureGroup: () => {
                const group = {
                    layers: [],
                    addTo() {
                        return this;
                    },
                    clearLayers() {
                        this.layers = [];
                    },
                    addLayer(item) {
                        this.layers.push(item);
                    },
                };
                fakes.groups.push(group);
                return group;
            },
            circleMarker: layer("point"),
            rectangle: layer("rect"),
            marker: () => ({
                setLatLng: vi.fn(),
                addTo: vi.fn(),
                remove: vi.fn(),
            }),
            divIcon: (options) => options,
            imageOverlay: (url, bounds, options) => {
                const overlay = {
                    url,
                    bounds,
                    options,
                    opacity: options.opacity,
                    removed: false,
                    addTo() {
                        return this;
                    },
                    remove() {
                        this.removed = true;
                    },
                    setOpacity(value) {
                        this.opacity = value;
                    },
                };
                fakes.overlays.push(overlay);
                return overlay;
            },
            Draw: { Rectangle },
        },
    };
});

import ko from "knockout";
import { createCampaignApi } from "utils/analysis-campaign/api";
import { campaignStores } from "utils/analysis-campaign/run-store";
import { annotationTiming } from "./ac-image-step";

const settle = async () => {
    for (let i = 0; i < 30; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const reply = (status, body) => ({
    ok: status < 400,
    status,
    text: async () => (body === undefined ? "" : JSON.stringify(body)),
});

const IMAGE = (n) => `https://iiif.test/image/${n}`;
const UNIT = 2 ** 5;
const FRAME = { width: 4429, height: 6074 };
const PAGES = [1, 2].map((n) => ({
    canvas: `https://iiif.test/canvas/${n}`,
    label: n === 1 ? "f. 31v" : "f. 32r",
    folio: n === 1 ? "31v" : "32r",
    service: IMAGE(n),
    width: FRAME.width,
    height: FRAME.height,
    placeable: true,
    reason: null,
}));

const cell = (value, degree = "typed", source = "typed") => ({
    value,
    degree,
    source,
    conflict: false,
});
const spot = (x, y, image = 1) => ({
    image: IMAGE(image),
    width: FRAME.width,
    height: FRAME.height,
    shape: "point",
    x,
    y,
});
const bare = (service) =>
    String(service || "")
        .replace(/\/info\.json$/, "")
        .replace(/\/+$/, "");

/** The server's rule of the page a row sits on: its position's image, else its folio. */
const pageRule = (cells, pages = PAGES) => {
    const position = cells.position && cells.position.value;
    if (position && ["point", "rect"].includes(position.shape)) {
        const there = pages.find(
            (page) =>
                page.service && bare(page.service) === bare(position.image),
        );
        if (there) return { page: there.canvas, page_by: "image" };
    }
    const folio = cells.folio && cells.folio.value;
    const named = pages.find((page) => folio && page.folio === folio);
    return named
        ? { page: named.canvas, page_by: "folio" }
        : { page: null, page_by: null };
};
const makeRow = (id, cells, extra = {}) => {
    const all = { code: cell(`code-${id}`, "read", "name"), ...cells };
    return {
        id,
        position: 0,
        key: `k-${id}`,
        kind: "point",
        origin: "sources",
        state: "ready",
        placement: "to_place",
        ...pageRule(all),
        cells: all,
        ...extra,
    };
};
const rowsOf = () => [
    makeRow("a", { folio: cell("31v", "read", "name") }),
    makeRow(
        "b",
        {
            folio: cell("31v", "read", "name"),
            point: cell("P03"),
            position: cell(spot(320, 640)),
        },
        { placement: "placed" },
    ),
    makeRow(
        "c",
        {
            folio: cell("31v", "read", "name"),
            position: cell(spot(900, 900), "read", "annotations"),
        },
        { placement: "to_check" },
    ),
    makeRow("d", {}),
    makeRow("e", { folio: cell("32r", "read", "name") }),
];

/** A fake server holding one run; `placements` applies what the real one does to the cells. */
const server = ({
    state = "review",
    rows = rowsOf(),
    manifest = "https://iiif.test/manifest/d1",
    viewerManifest = manifest,
    pages = PAGES,
    zones = [],
    zoneNode = "zone-node",
} = {}) => {
    const calls = [];
    const fail = new Map();
    const world = { state, rows, zones: zones.map((zone) => ({ ...zone })) };
    const runBody = () => ({
        run: {
            id: "r1",
            state: world.state,
            document_id: "d1",
            project_id: null,
            options: {},
            rows: {},
        },
        counts: { measure: 1 },
        rows: { total: world.rows.length, ready: world.rows.length },
    });
    const place = (item) => {
        const target = world.rows.find((r) => r.id === item.row);
        if (!target) return null;
        const cells = { ...target.cells };
        if (item.confirm) {
            cells.position = {
                ...cells.position,
                ...cell(cells.position.value),
            };
            target.placement = "placed";
        }
        if ("position" in item) {
            if (item.position === null) {
                cells.position = target.export
                    ? cell(target.export, "read", "annotations")
                    : undefined;
                target.placement = target.export ? "to_check" : "to_place";
            } else {
                cells.position = cell(item.position);
                target.placement =
                    item.position.shape === "none" ? "none" : "placed";
            }
            if (!cells.position) delete cells.position;
        }
        for (const field of ["point", "folio"]) {
            if (!(field in item)) continue;
            if (item[field] === null) delete cells[field];
            else cells[field] = cell(item[field]);
        }
        target.cells = cells;
        Object.assign(target, pageRule(cells, pages));
        return target;
    };
    window.fetch = vi.fn(async (url, init = {}) => {
        if (url.startsWith("/iiifannotation")) {
            return reply(200, url === "/iiifannotationnodes" ? [] : {});
        }
        const method = init.method || "GET";
        const body = init.body ? JSON.parse(init.body) : undefined;
        const path = url.split("?")[0].replace("/api/analysis-batches", "");
        calls.push({ url, method, body, path });
        const key = `${method} ${path}`;
        if (fail.has(key)) {
            const status = fail.get(key);
            fail.delete(key);
            return reply(
                status,
                status === 409
                    ? { error: "busy", message: "Busy." }
                    : undefined,
            );
        }
        if (method === "GET" && path === "/runs/r1") {
            return reply(200, runBody());
        }
        if (method === "GET" && path === "/runs/r1/rows") {
            return reply(200, { rows: world.rows });
        }
        if (method === "GET" && path === "/runs/r1/pages") {
            return reply(
                200,
                manifest
                    ? {
                          manifest,
                          viewer_manifest: viewerManifest,
                          pages,
                          zone_node: zoneNode,
                          export: {
                              zones: 1,
                              matched: 1,
                              component_zones: world.zones,
                          },
                      }
                    : {
                          manifest: null,
                          viewer_manifest: null,
                          pages: [],
                          export: { zones: 0, matched: 0 },
                      },
            );
        }
        if (method === "POST" && path === "/runs/r1/placements") {
            const changed = body.items.map(place).filter(Boolean);
            for (const [key, on] of Object.entries(body.zones || {})) {
                const zone = world.zones.find((z) => z.key === key);
                if (zone) zone.confirmed = on;
            }
            return reply(200, {
                rows: changed,
                confirmed_zones: world.zones
                    .filter((zone) => zone.confirmed)
                    .map((zone) => zone.key),
            });
        }
        return reply(200, {});
    });
    return { calls, world, fail };
};

const stored = (form) => form;

const mount = async ({ form = null, shared = null, goToStep } = {}) => {
    const held =
        form ||
        stored({
            workflowId: "r1",
            complete: ko.observable(false),
            value: ko.observable(null),
            savedData: ko.observable(null),
            error: ko.observable(null),
            dirty: ko.observable(false),
        });
    const api = createCampaignApi({
        transactionReverseUrl: (id) => "/tx/" + id,
    });
    const runStore = shared || campaignStores(api);
    const documentStep = { document_id: "d1", document_name: "Codex" };
    const el = document.createElement("div");
    el.innerHTML =
        '<ac-image-step params="form: form, runStore: runStore, documentStep: documentStep, goToStep: goToStep"></ac-image-step>';
    document.body.appendChild(el);
    ko.applyBindings(
        { form: held, runStore, documentStep, goToStep: goToStep || vi.fn() },
        el,
    );
    await settle();
    const model = ko.dataFor(el.querySelector(".probe"));
    return { el, form: held, model, runStore };
};

/** Gives the viewer a map holding the tile layer of the page shown, as Arches' viewer would. */
const giveMap = async (model, { ready = true } = {}) => {
    const handlers = {};
    const layer = {
        _infoUrl: `${IMAGE(1)}/info.json`,
        _infoPromise: Promise.resolve(),
        ...(ready ? { x: FRAME.width, y: FRAME.height, maxNativeZoom: 5 } : {}),
    };
    const map = {
        handlers,
        layer,
        on: (event, handler) => {
            handlers[event] = handler;
        },
        off: vi.fn(),
        hasLayer: () => true,
        removeLayer: vi.fn(),
        getZoom: () => 5,
        getCenter: () => ({ lat: -200 / UNIT, lng: 100 / UNIT }),
        eachLayer: (visit) => visit(layer),
    };
    model.map(map);
    await settle();
    return map;
};

const clickAt = async (map, x, y) => {
    map.handlers.click({ latlng: { lat: -y / UNIT, lng: x / UNIT } });
    await settle();
};

const writes = (calls) =>
    calls.filter((c) => c.method !== "GET").map((c) => `${c.method} ${c.path}`);
const placementsOf = (calls) =>
    calls.filter((c) => c.path === "/runs/r1/placements");
const stateOf = (model, id) =>
    model
        .groups()
        .flatMap((g) => g.lines)
        .find((l) => l.id === id).state;

describe("the step « Location »", () => {
    const timing = { ...annotationTiming };
    beforeEach(() => {
        annotationTiming.settle = 0;
        annotationTiming.wait = 0;
        fakes.cached = {};
        fakes.lateWake = false;
        fakes.viewers.length = 0;
        fakes.rectangles.length = 0;
        fakes.groups.length = 0;
    });
    afterEach(() => {
        Object.assign(annotationTiming, timing);
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
    });

    it("gives the viewer its manifest after its annotation nodes, so it reads the annotations of every page in one batch", async () => {
        Object.assign(annotationTiming, timing);
        server();
        const seen = [];
        const wrapped = window.fetch;
        window.fetch = vi.fn(async (url, init = {}) => {
            if (url === "/iiifannotationnodes") {
                return reply(200, [{ nodeid: "n1" }, { nodeid: "n2" }]);
            }
            if (url.startsWith("/iiifannotations")) {
                seen.push(`${init.method || "GET"} ${url}`);
                if (init.method === "POST") {
                    await new Promise((resolve) => setTimeout(resolve, 300));
                }
                return reply(200, {});
            }
            return wrapped(url, init);
        });
        await mount();
        await new Promise((resolve) => setTimeout(resolve, 700));
        expect(seen.filter((call) => call.startsWith("POST"))).toEqual([
            "POST /iiifannotations/batch",
        ]);
        expect(seen.filter((call) => call.startsWith("GET"))).toEqual([]);
    });

    it("keeps the viewer's pages current for its annotation nodes when a binding reads them after the nodes exist", async () => {
        Object.assign(annotationTiming, timing);
        fakes.lateWake = true;
        server();
        const seen = [];
        const wrapped = window.fetch;
        window.fetch = vi.fn(async (url, init = {}) => {
            if (url === "/iiifannotationnodes") {
                return reply(200, [{ nodeid: "n1" }, { nodeid: "n2" }]);
            }
            if (url.startsWith("/iiifannotations")) {
                seen.push(`${init.method || "GET"} ${url}`);
                return reply(200, {});
            }
            return wrapped(url, init);
        });
        await mount();
        await new Promise((resolve) => setTimeout(resolve, 700));
        expect(seen).toEqual(["POST /iiifannotations/batch"]);
    });

    it("reads the run, the rows and the pages once each and lists the rows by page", async () => {
        const { calls } = server();
        const { model } = await mount();
        expect(calls.map((c) => `${c.method} ${c.path}`).sort()).toEqual([
            "GET /runs/r1",
            "GET /runs/r1/pages",
            "GET /runs/r1/rows",
        ]);
        expect(
            model.groups().map((g) => [g.label, g.lines.map((l) => l.id)]),
        ).toEqual([
            ["f. 31v", ["a", "b", "c"]],
            ["f. 32r", ["e"]],
            ["No folio", ["d"]],
        ]);
        expect(model.groups()[0].countsLine).toBe("1 to place · 1 to check");
        expect(model.showViewer()).toBe(true);
        expect(model.noImage()).toBe(false);
    });

    it("applies the viewer to the Presentation 2 manifest the server names, with the step's own settings", async () => {
        server();
        const { model } = await mount();
        const viewer = fakes.viewers[0];
        expect(viewer.params.activeTab).toBe("measurements");
        const zoneLayer = { options: { interactive: true } };
        viewer.params.onEachFeature({ properties: {} }, zoneLayer);
        expect(zoneLayer.options.interactive).toBe(false);
        expect(viewer.params).not.toHaveProperty("canvas");
        expect(viewer.params).not.toHaveProperty("manifest");
        expect(model.manifest()).toBe("https://iiif.test/manifest/d1");
        expect(model.getManifestData).toHaveBeenCalledTimes(1);
        expect(model.showModeSelector()).toBe(false);
        expect(model.editManifest()).toBe(false);
        expect(model.expandGallery()).toBe(false);
        model.annotationNodes([{ active: ko.observable(false) }]);
        expect(model.annotationNodes()[0].active()).toBe(true);
    });

    it("says there is no page image, and reads the pages again next time, for a Document without a manifest", async () => {
        const { calls } = server({ manifest: null });
        const first = await mount();
        expect(first.model.noImage()).toBe(true);
        expect(first.model.showViewer()).toBe(false);
        [...document.body.childNodes].forEach((node) => ko.removeNode(node));
        await mount({ shared: first.runStore });
        expect(calls.filter((c) => c.path === "/runs/r1/pages")).toHaveLength(
            2,
        );
    });

    it("sends back to the Document step from the empty state", async () => {
        server({ manifest: null });
        const goToStep = vi.fn();
        const { model } = await mount({ goToStep });
        model.goToDocument();
        expect(goToStep).toHaveBeenCalledWith("ac-document");
    });

    it("shows the table's note and loads nothing while the files are not read", async () => {
        const { calls } = server({ state: "collecting" });
        const { model } = await mount();
        expect(model.note().step).toBe("data");
        expect(model.note().text).toContain("this step opens once they are");
        expect(calls.map((c) => c.path)).toEqual(["/runs/r1"]);
        expect(model.showViewer()).toBe(false);
    });

    describe("the point", () => {
        it("sends the clicked pixel of the served image and the page's folio, then moves to the next row to place", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            await clickAt(map, 4000, 5000);
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                {
                    items: [
                        {
                            row: "a",
                            position: {
                                image: IMAGE(1),
                                width: FRAME.width,
                                height: FRAME.height,
                                shape: "point",
                                x: 4000,
                                y: 5000,
                            },
                        },
                    ],
                },
            ]);
            expect(stateOf(model, "a")).toBe("placed");
            expect(model.currentId()).toBe("e");
        });

        it("types the folio of a row that has none, and advances to the next row to place", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("d");
            await clickAt(map, 1000, 2000);
            const [body] = placementsOf(calls).map((c) => c.body);
            expect(body.items[0]).toMatchObject({ row: "d", folio: "31v" });
            expect(stateOf(model, "d")).toBe("placed");
            expect(model.groups().map((g) => g.label)).toEqual([
                "f. 31v",
                "f. 32r",
            ]);
        });

        it("sends nothing before the image answered, and says so", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model, { ready: false });
            model.selectRow("a");
            await clickAt(map, 100, 100);
            expect(writes(calls)).toEqual([]);
            expect(model.error()).toContain("still loading");
        });

        it("sends nothing for a click outside the image or with no row chosen", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.currentId(null);
            await clickAt(map, 100, 100);
            expect(model.error()).toContain("Choose a measurement");
            model.selectRow("a");
            await clickAt(map, 9000, 100);
            expect(model.error()).toContain("outside the image");
            expect(writes(calls)).toEqual([]);
        });

        it("does nothing on a click while the zone tool is chosen", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            model.chooseTool("zone");
            await clickAt(map, 4000, 5000);
            expect(writes(calls)).toEqual([]);
        });
    });

    describe("the zone", () => {
        it("sends the dragged rectangle and arms the tool again", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            model.chooseTool("zone");
            const [tool] = fakes.rectangles;
            expect(tool.enabled).toBe(true);
            const enables = tool.enables;
            map.handlers["draw:created"]({
                layer: {
                    getBounds: () => ({
                        getSouthWest: () => ({
                            lat: -900 / UNIT,
                            lng: 300 / UNIT,
                        }),
                        getNorthEast: () => ({
                            lat: -400 / UNIT,
                            lng: 500 / UNIT,
                        }),
                    }),
                },
            });
            await settle();
            expect(placementsOf(calls).map((c) => c.body.items[0])).toEqual([
                {
                    row: "a",
                    position: {
                        image: IMAGE(1),
                        width: FRAME.width,
                        height: FRAME.height,
                        shape: "rect",
                        x: 300,
                        y: 400,
                        w: 200,
                        h: 500,
                    },
                },
            ]);
            expect(stateOf(model, "a")).toBe("placed");
            expect(tool.enables).toBeGreaterThan(enables);
            expect(tool.enabled).toBe(true);
            model.chooseTool("point");
            expect(tool.enabled).toBe(false);
        });
    });

    describe("place the map", () => {
        const PREVIEW = (id) =>
            `/api/analysis-batches/runs/r1/files/${id}/image?w=1024`;
        const imagingRow = (id, cells = {}, extra = {}) =>
            makeRow(
                id,
                { folio: cell("31v", "read", "name"), ...cells },
                {
                    kind: "imaging",
                    files: [
                        { id: "f1", name: "map-a.png", nature: "image" },
                        { id: "f2", name: "map-b.png", nature: "image" },
                        { id: "t1", name: "list.csv", nature: "table" },
                    ],
                    ...extra,
                },
            );
        const frameOn = (image, x, y, w, h) => ({
            image: IMAGE(image),
            width: FRAME.width,
            height: FRAME.height,
            shape: "rect",
            x,
            y,
            w,
            h,
        });
        const drag = async (map, x1, y1, x2, y2) => {
            map.handlers["draw:created"]({
                layer: {
                    getBounds: () => ({
                        getSouthWest: () => ({
                            lat: -y2 / UNIT,
                            lng: x1 / UNIT,
                        }),
                        getNorthEast: () => ({
                            lat: -y1 / UNIT,
                            lng: x2 / UNIT,
                        }),
                    }),
                },
            });
            await settle();
        };
        const open = async (rows) => {
            const fake = server({ rows });
            fakes.overlays.length = 0;
            const mounted = await mount();
            const map = await giveMap(mounted.model);
            mounted.model.selectRow("m");
            mounted.model.chooseTool("map");
            return { ...fake, ...mounted, map };
        };

        it("is offered for an imaging row with an image only", async () => {
            server({ rows: [imagingRow("m"), makeRow("p", {})] });
            const { model } = await mount();
            await giveMap(model);
            model.selectRow("m");
            expect(model.mapOffered()).toBe(true);
            model.selectRow("p");
            expect(model.mapOffered()).toBe(false);
        });

        it("falls back to the point tool when the row no longer offers it", async () => {
            const { model } = await open([imagingRow("m"), makeRow("p", {})]);
            expect(model.tool()).toBe("map");
            model.selectRow("p");
            expect(model.tool()).toBe("point");
        });

        it("arms the rectangle and sends the drawn frame as the page's frame", async () => {
            const { calls, map, model } = await open([imagingRow("m")]);
            const [tool] = fakes.rectangles.slice(-1);
            expect(tool.enabled).toBe(true);
            await drag(map, 300, 400, 500, 900);
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                {
                    items: [
                        {
                            row: "m",
                            position: {
                                frames: [frameOn(1, 300, 400, 200, 500)],
                            },
                        },
                    ],
                },
            ]);
            expect(model.rows().find((r) => r.id === "m").placement).toBe(
                "placed",
            );
        });

        it("keeps one frame per page: a second drag on the page replaces its frame", async () => {
            const { calls, map } = await open([imagingRow("m")]);
            await drag(map, 300, 400, 500, 900);
            await drag(map, 100, 100, 200, 300);
            const sent = placementsOf(calls).map(
                (c) => c.body.items[0].position.frames,
            );
            expect(sent[0]).toEqual([frameOn(1, 300, 400, 200, 500)]);
            expect(sent[1]).toEqual([frameOn(1, 100, 100, 100, 200)]);
        });

        it("lays the chosen image from the private preview in the frame, never from the image service", async () => {
            const { calls, map, model } = await open([imagingRow("m")]);
            expect(fakes.overlays).toEqual([]);
            await drag(map, 300, 400, 500, 900);
            const [overlay] = fakes.overlays.filter((o) => !o.removed);
            expect(overlay.url).toBe(PREVIEW("f1"));
            expect(overlay.bounds).toEqual([
                [-900 / UNIT, 300 / UNIT],
                [-400 / UNIT, 500 / UNIT],
            ]);
            expect(overlay.options.interactive).toBe(false);
            model.imageChoice("f2");
            await settle();
            const live = fakes.overlays.filter((o) => !o.removed);
            expect(live.map((o) => o.url)).toEqual([PREVIEW("f2")]);
            for (const created of fakes.overlays) {
                expect(created.url).toMatch(
                    /^\/api\/analysis-batches\/runs\/r1\/files\/f\d\/image\?w=1024$/,
                );
            }
            for (const call of calls) {
                expect(call.url).not.toContain("iiif.test/image");
                expect(call.url).not.toContain("iiifserver");
            }
        });

        it("changes the opacity without laying the image again", async () => {
            const { map, model } = await open([imagingRow("m")]);
            await drag(map, 300, 400, 500, 900);
            const before = fakes.overlays.length;
            model.opacity("0.25");
            await settle();
            expect(fakes.overlays.length).toBe(before);
            expect(fakes.overlays.at(-1).opacity).toBe(0.25);
            model.opacity("9");
            await settle();
            expect(fakes.overlays.at(-1).opacity).toBe(1);
        });

        it("lays the image of a row already framed on this page, and takes it off with the tool", async () => {
            const { model } = await open([
                imagingRow("m", {
                    position: cell({
                        frames: [frameOn(1, 300, 400, 200, 500)],
                    }),
                }),
            ]);
            expect(fakes.overlays.filter((o) => !o.removed)).toHaveLength(1);
            model.chooseTool("zone");
            await settle();
            expect(fakes.overlays.filter((o) => !o.removed)).toEqual([]);
        });

        it("sends a typed frame, and refuses a typed point", async () => {
            const { calls, model } = await open([imagingRow("m")]);
            model.coordinates("300 400");
            model.placeTyped();
            await settle();
            expect(placementsOf(calls)).toEqual([]);
            expect(model.error()).toBe(
                "Type x and y, or x y width height, in pixels of the image.",
            );
            model.coordinates("300 400 200 500");
            model.placeTyped();
            await settle();
            expect(placementsOf(calls).map((c) => c.body.items[0])).toEqual([
                {
                    row: "m",
                    position: { frames: [frameOn(1, 300, 400, 200, 500)] },
                },
            ]);
        });
    });

    describe("the same place", () => {
        it("writes the point of the row clicked on both rows and copies its position, in one call", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            await clickAt(map, 324, 643);
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                {
                    items: [
                        {
                            row: "a",
                            position: spot(320, 640),
                            point: "P03",
                            folio: "31v",
                        },
                    ],
                },
            ]);
            expect(stateOf(model, "a")).toBe("placed");
        });

        it("names the target's code on both rows when it has no point", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            await clickAt(map, 4000, 5000);
            model.selectRow("b");
            const back = await giveMap(model);
            model.selectRow("d");
            await clickAt(back, 4002, 5001);
            const [, second] = placementsOf(calls).map((c) => c.body);
            expect(second.items).toEqual([
                {
                    row: "d",
                    position: expect.objectContaining({ x: 4000 }),
                    point: "code-a",
                    folio: "31v",
                },
                { row: "a", point: "code-a" },
            ]);
        });
    });

    describe("no position", () => {
        it("decides it for the row", async () => {
            const { calls } = server();
            const { model } = await mount();
            model.selectRow("a");
            model.placeNone();
            await settle();
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                { items: [{ row: "a", position: { shape: "none" } }] },
            ]);
            expect(stateOf(model, "a")).toBe("none");
        });

        it("moves to the next row to place afterwards", async () => {
            server({
                rows: [
                    makeRow("a", { folio: cell("31v", "read", "name") }),
                    makeRow("z", { folio: cell("31v", "read", "name") }),
                ],
            });
            const { model } = await mount();
            model.selectRow("a");
            model.placeNone();
            await settle();
            expect(model.currentId()).toBe("z");
        });

        it("moves on to the first row of the next page after the last one of a page", async () => {
            server();
            const { model } = await mount();
            model.selectRow("a");
            model.placeNone();
            await settle();
            expect(model.currentId()).toBe("e");
            expect(model.canvas()).toBe(IMAGE(2));
        });

        it("sends nothing for a row that already has no position, and moves on", async () => {
            const { calls } = server();
            const { model } = await mount();
            model.selectRow("a");
            model.placeNone();
            await settle();
            model.selectRow("a");
            model.placeNone();
            await settle();
            expect(placementsOf(calls)).toHaveLength(1);
            expect(model.live()).toBe(
                "This measurement already has no position.",
            );
            expect(model.currentId()).toBe("e");
        });
    });

    describe("the validation of a page", () => {
        it("is offered when a row waits for its check on the page", async () => {
            server();
            const { model } = await mount();
            await giveMap(model);
            expect(model.canValidate()).toBe(true);
        });

        it("is not offered when every row waiting is drawn on another image, which it can only refuse", async () => {
            server({
                rows: [
                    makeRow(
                        "x",
                        {
                            folio: cell("31v", "read", "name"),
                            position: cell(
                                { ...spot(900, 900), image: IMAGE(9) },
                                "read",
                                "annotations",
                            ),
                        },
                        { placement: "to_check" },
                    ),
                ],
            });
            const { model } = await mount();
            await giveMap(model);
            expect(model.toValidate()).toBe(1);
            expect(model.canValidate()).toBe(false);
        });
    });

    describe("rows drawn on another image", () => {
        const foreign = (id) =>
            makeRow(
                id,
                {
                    folio: cell("31v", "read", "name"),
                    position: cell(
                        { ...spot(900, 900), image: IMAGE(9) },
                        "read",
                        "annotations",
                    ),
                },
                { placement: "to_check" },
            );

        it("offers one « No position » for all of them and sends one call", async () => {
            const { calls } = server({ rows: [foreign("x"), foreign("y")] });
            const { model } = await mount();
            await giveMap(model);
            expect(model.foreignCount()).toBe(2);
            expect(model.foreignLabel()).toBe(
                "No position for the 2 measurements drawn on another image",
            );
            model.placeForeignNone();
            await settle();
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                {
                    items: [
                        { row: "x", position: { shape: "none" } },
                        { row: "y", position: { shape: "none" } },
                    ],
                },
            ]);
            expect(stateOf(model, "x")).toBe("none");
            expect(model.foreignCount()).toBe(0);
        });

        it("says a refusal once, in the banner, not again in the live line", async () => {
            server({ rows: [foreign("x")] });
            const { model } = await mount();
            await giveMap(model);
            model.validatePage();
            await settle();
            expect(model.error()).toContain("drawn on another image");
            expect(model.live()).toBe("");
        });
    });

    describe("validate the page", () => {
        it("confirms the rows of the page shown that are to check, in one call", async () => {
            const { calls } = server();
            const { model } = await mount();
            await giveMap(model);
            expect(model.toValidate()).toBe(1);
            model.validatePage();
            await settle();
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                { items: [{ row: "c", confirm: true }] },
            ]);
            expect(stateOf(model, "c")).toBe("placed");
            expect(model.toValidate()).toBe(0);
            model.validatePage();
            await settle();
            expect(placementsOf(calls)).toHaveLength(1);
            expect(model.error()).toContain("waiting to be checked");
        });
    });

    describe("undo", () => {
        it("takes the last gesture back with the previous typed values", async () => {
            const { calls, world } = server();
            world.rows.find((r) => r.id === "c").export = spot(900, 900);
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            await clickAt(map, 4000, 5000);
            expect(model.undoable()).toBe(true);
            expect(model.toast().undo).toBe(true);
            model.undoLast();
            await settle();
            const [, back] = placementsOf(calls).map((c) => c.body);
            expect(back).toEqual({
                items: [{ row: "a", position: null }],
            });
            expect(stateOf(model, "a")).toBe("to_place");
            expect(model.undoable()).toBe(false);
            expect(model.toast().text).toBe("Last action undone");
        });

        it("takes away the folio the gesture typed", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("d");
            await clickAt(map, 1000, 2000);
            model.undoLast();
            await settle();
            expect(placementsOf(calls)[1].body).toEqual({
                items: [{ row: "d", position: null, folio: null }],
            });
            expect(model.groups().map((g) => g.label)).toContain("No folio");
        });

        it("puts back what a validation changed", async () => {
            const { calls } = server();
            const { model } = await mount();
            await giveMap(model);
            model.validatePage();
            await settle();
            model.undoLast();
            await settle();
            expect(placementsOf(calls)[1].body).toEqual({
                items: [{ row: "c", position: null }],
            });
        });

        it("drops the entries of rows that are gone once the list is read again", async () => {
            const { world, fail } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            await clickAt(map, 4000, 5000);
            expect(model.undoable()).toBe(true);
            world.rows = world.rows.filter((row) => row.id !== "a");
            fail.set("POST /runs/r1/placements", 404);
            model.selectRow("b");
            const back = await giveMap(model);
            model.selectRow("d");
            await clickAt(back, 100, 100);
            expect(model.undoable()).toBe(false);
        });
    });

    describe("the page shown", () => {
        const onPageTwo = () => [
            makeRow(
                "a",
                {
                    folio: cell("31v", "read", "name"),
                    position: cell(spot(320, 640)),
                },
                { placement: "placed" },
            ),
            makeRow("e", { folio: cell("32r", "read", "name") }),
            makeRow("f", { folio: cell("32r", "read", "name") }),
        ];

        it("opens on the page of the first row to place, with that row current", async () => {
            server({ rows: onPageTwo() });
            const { model } = await mount();
            expect(model.canvas()).toBe(IMAGE(2));
            expect(model.currentId()).toBe("e");
        });

        it("opens on that page again when the viewer falls back to its first canvas as the map appears, until the person chooses", async () => {
            server({ rows: onPageTwo() });
            const { model } = await mount();
            model.canvas(IMAGE(1));
            model.currentId(null);
            await giveMap(model);
            expect(model.canvas()).toBe(IMAGE(2));
            expect(model.currentId()).toBe("e");
            model.selectRow("a");
            model.canvas(IMAGE(1));
            model.currentId(null);
            await giveMap(model);
            expect(model.canvas()).toBe(IMAGE(1));
        });

        it("goes to the page of a row chosen before the viewer is ready, once it is, and not before", async () => {
            server({ rows: onPageTwo() });
            const { model } = await mount();
            model.canvas(IMAGE(1));
            model.manifestData(undefined);
            model.selectRow("e");
            expect(model.currentId()).toBe("e");
            expect(model.canvas()).toBe(IMAGE(1));
            model.manifestData({ read: 1 });
            expect(model.canvas()).toBe(IMAGE(2));
        });

        it("refuses a typed place for a row whose page is not the one shown", async () => {
            const { calls } = server({ rows: onPageTwo() });
            const { model } = await mount();
            await giveMap(model);
            model.canvas(IMAGE(1));
            model.currentId("e");
            await settle();
            model.coordinates("10 10");
            model.placeTyped();
            await settle();
            expect(writes(calls)).toEqual([]);
            expect(model.error()).toContain("another page than the one shown");
            expect(model.coordinates()).toBe("10 10");
        });

        it("opens on the page of the first position to check when no row is left to place", async () => {
            const rows = [
                makeRow(
                    "a",
                    {
                        folio: cell("31v", "read", "name"),
                        position: cell(spot(1, 1)),
                    },
                    { placement: "placed" },
                ),
                makeRow(
                    "e",
                    {
                        folio: cell("32r", "read", "name"),
                        position: cell(spot(2, 2, 2), "read", "annotations"),
                    },
                    { placement: "to_check" },
                ),
            ];
            server({ rows });
            const { model } = await mount();
            expect(model.canvas()).toBe(IMAGE(2));
        });

        it("keeps the held page and row when Arches builds the component again", async () => {
            server({ rows: onPageTwo() });
            const first = await mount();
            first.model.selectRow("f");
            first.model.canvas(IMAGE(1));
            [...document.body.childNodes].forEach((node) =>
                ko.removeNode(node),
            );
            const second = await mount({
                form: first.form,
                shared: first.runStore,
            });
            expect(second.model.canvas()).toBe(IMAGE(1));
        });

        it("makes the current row follow a page changed through the gallery: the first row to place there, or none", async () => {
            server({ rows: onPageTwo() });
            const { model } = await mount();
            await giveMap(model);
            model.canvas(IMAGE(1));
            expect(model.currentId()).toBe(null);
            model.canvas(IMAGE(2));
            expect(model.currentId()).toBe("e");
        });

        it("keeps the current row when it sits on the page shown", async () => {
            server({ rows: onPageTwo() });
            const { model } = await mount();
            model.selectRow("f");
            expect(model.currentId()).toBe("f");
            model.canvas(IMAGE(2));
            expect(model.currentId()).toBe("f");
        });

        it("does not move a placed row to the page shown by a click", async () => {
            const { calls } = server({ rows: onPageTwo() });
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            map.layer._infoUrl = `${IMAGE(2)}/info.json`;
            model.canvas(IMAGE(2));
            model.currentId("a");
            await settle();
            await clickAt(map, 4000, 5000);
            expect(writes(calls)).toEqual([]);
            expect(model.error()).toContain("already placed on another page");
        });
    });

    describe("the marks of a position to check", () => {
        it("are drawn on the page their row sits on even when the export named another image", async () => {
            const foreign = { ...spot(900, 900), image: IMAGE(9) };
            server({
                rows: [
                    makeRow(
                        "c",
                        {
                            folio: cell("31v", "read", "name"),
                            position: cell(foreign, "read", "annotations"),
                        },
                        { placement: "to_check" },
                    ),
                    makeRow(
                        "x",
                        {
                            folio: cell("32r", "read", "name"),
                            position: cell(foreign, "read", "annotations"),
                        },
                        { placement: "to_check" },
                    ),
                ],
            });
            const { model } = await mount();
            await giveMap(model);
            const drawn = fakes.groups[fakes.groups.length - 1].layers;
            expect(drawn).toHaveLength(1);
        });
    });

    describe("the viewer's manifest", () => {
        it("is the one the server names for the viewer, not the stored one", async () => {
            const { calls } = server({
                manifest: "https://iiif.test/iiif/v3/manifest/d1",
                viewerManifest: "https://iiif.test/iiif/v2/manifest/d1",
            });
            const { model } = await mount();
            expect(model.manifest()).toBe(
                "https://iiif.test/iiif/v2/manifest/d1",
            );
            expect(calls.length).toBeGreaterThan(0);
        });
    });

    describe("the page a row sits on is the server's", () => {
        const foreign = (image) => ({
            ...spot(900, 900),
            image,
        });
        const exported = (id, image, folio = "31v") =>
            makeRow(
                id,
                {
                    folio: cell(folio, "read", "name"),
                    position: cell(foreign(image), "read", "annotations"),
                },
                { placement: "to_check" },
            );

        it("keeps drawing and moving a validated position whose export named another spelling of the image", async () => {
            const { calls } = server({
                rows: [exported("c", `${IMAGE(1)}/info.json`)],
            });
            const { model } = await mount();
            const map = await giveMap(model);
            const marks = () => fakes.groups[fakes.groups.length - 1].layers;
            expect(marks()).toHaveLength(1);
            model.validatePage();
            await settle();
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                { items: [{ row: "c", confirm: true }] },
            ]);
            expect(stateOf(model, "c")).toBe("placed");
            expect(marks()).toHaveLength(1);
            expect(marks()[0].options.className).toContain("ac-mark--placed");
            model.selectRow("c");
            await clickAt(map, 4000, 5000);
            expect(placementsOf(calls)).toHaveLength(2);
            expect(model.error()).toBeNull();
        });

        it("refuses to validate a position drawn on another image than the page's, and sends nothing", async () => {
            const { calls } = server({ rows: [exported("c", IMAGE(9))] });
            const { model } = await mount();
            await giveMap(model);
            model.validatePage();
            await settle();
            expect(writes(calls)).toEqual([]);
            expect(model.error()).toContain("code-c: drawn on another image");
            expect(stateOf(model, "c")).toBe("to_check");
        });

        it("finds every page of the server among the viewer's canvases (D5)", async () => {
            server();
            const { model } = await mount();
            const services = model.canvases().map((canvas) => canvas.id);
            for (const page of PAGES) expect(services).toContain(page.service);
        });
    });

    describe("a component zone of the export", () => {
        const zone = (extra = {}) => ({
            key: "31v|initial",
            label: "Initial",
            folio: "31v",
            canvas: PAGES[0].canvas,
            by: "image",
            confirmed: false,
            position: {
                ...spot(100, 100),
                shape: "rect",
                w: 50,
                h: 80,
            },
            ...extra,
        });
        const zonesDrawn = () =>
            fakes.groups
                .flatMap((group) => group.layers)
                .filter((layer) =>
                    layer.options.className?.startsWith("ac-zone"),
                );

        it("is drawn dashed, checked with the page in one call and taken back with the page", async () => {
            const { calls } = server({ zones: [zone()] });
            const { model } = await mount();
            await giveMap(model);
            expect(zonesDrawn().map((l) => l.options.className)).toContain(
                "ac-zone",
            );
            expect(model.toValidate()).toBe(2);
            model.validatePage();
            await settle();
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                {
                    items: [{ row: "c", confirm: true }],
                    zones: { "31v|initial": true },
                },
            ]);
            expect(model.componentZones()[0].confirmed).toBe(true);
            expect(model.toValidate()).toBe(0);
            expect(zonesDrawn().map((l) => l.options.className)).toContain(
                "ac-zone ac-zone--checked",
            );
            model.undoLast();
            await settle();
            expect(placementsOf(calls)[1].body).toEqual({
                items: [{ row: "c", position: null }],
                zones: { "31v|initial": false },
            });
            expect(model.componentZones()[0].confirmed).toBe(false);
        });

        it("can be the only thing a page has to validate", async () => {
            const { calls } = server({
                rows: [makeRow("a", { folio: cell("31v", "read", "name") })],
                zones: [zone()],
            });
            const { model } = await mount();
            await giveMap(model);
            expect(model.toValidate()).toBe(1);
            model.validatePage();
            await settle();
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                { items: [], zones: { "31v|initial": true } },
            ]);
        });

        it("on another image than the page's is left out of the validation, which goes on for the rows", async () => {
            const { calls } = server({ zones: [zone({ by: "folio" })] });
            const { model } = await mount();
            await giveMap(model);
            expect(model.toValidate()).toBe(1);
            model.validatePage();
            await settle();
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                { items: [{ row: "c", confirm: true }] },
            ]);
            expect(model.toValidate()).toBe(0);
        });

        it("on another image alone leaves nothing to validate, and is drawn as not written", async () => {
            const { calls } = server({
                rows: [makeRow("a", { folio: cell("31v", "read", "name") })],
                zones: [zone({ by: "folio" })],
            });
            const { model } = await mount();
            await giveMap(model);
            expect(model.toValidate()).toBe(0);
            expect(zonesDrawn().map((l) => l.options.className)).toEqual([
                "ac-zone ac-zone--foreign",
            ]);
            model.validatePage();
            await settle();
            expect(writes(calls)).toEqual([]);
        });
    });

    describe("a page without an image service", () => {
        const bare = {
            canvas: "https://iiif.test/canvas/3",
            label: "f. 33r",
            folio: "33r",
            service: null,
            width: null,
            height: null,
            placeable: false,
            reason: "no_service",
        };

        it("is marked in the list, never shown in place of another and refuses the placement with its reason", async () => {
            const { calls } = server({
                pages: [...PAGES, bare],
                rows: [
                    makeRow("a", { folio: cell("31v", "read", "name") }),
                    makeRow(
                        "z",
                        { folio: cell("33r", "read", "name") },
                        { page: bare.canvas, page_by: "folio" },
                    ),
                ],
            });
            const { model } = await mount();
            const map = await giveMap(model);
            const group = model.groups().find((g) => g.label === "f. 33r");
            expect(group.noImage).toBe(true);
            expect(model.groups()[0].noImage).toBe(false);
            const shown = model.canvas();
            model.selectRow("z");
            expect(model.canvas()).toBe(shown);
            await clickAt(map, 4000, 5000);
            expect(writes(calls)).toEqual([]);
            expect(model.error()).toContain("no image service");
        });
    });

    describe("a stored analysis of the run (D4)", () => {
        const stored = () =>
            makeRow(
                "s",
                {
                    folio: cell("31v", "read", "name"),
                    code: cell("PT-S", "read", "name"),
                },
                {
                    placement: "stored",
                    analysis_id: "an-1",
                    stored_position: spot(700, 800),
                    page_by: "image",
                },
            );

        it("is a target of the same place, and is not rewritten", async () => {
            const { calls } = server({
                rows: [
                    makeRow("a", { folio: cell("31v", "read", "name") }),
                    stored(),
                ],
            });
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            await clickAt(map, 703, 802);
            expect(placementsOf(calls).map((c) => c.body)).toEqual([
                {
                    items: [
                        {
                            row: "a",
                            position: spot(700, 800),
                            point: "PT-S",
                            folio: "31v",
                        },
                    ],
                },
            ]);
        });

        const drawnAt = (viewer, feature) =>
            viewer.params.onEachFeature(
                { properties: feature },
                {
                    options: {},
                    getLatLng: () => ({ lat: -5000 / UNIT, lng: 4000 / UNIT }),
                },
            );

        it("says to take the analyses up when the point hit is the zone of an analysis that is not a row of the run", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            drawnAt(fakes.viewers[0], {
                resourceId: "someone-else",
                nodeId: "zone-node",
            });
            model.selectRow("a");
            await clickAt(map, 4002, 5001);
            expect(writes(calls)).toEqual([]);
            expect(model.error()).toContain("outside this campaign");
        });

        it("lets the click through on the point of a record of another node", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            drawnAt(fakes.viewers[0], {
                resourceId: "a-sample",
                nodeId: "sample-node",
            });
            model.selectRow("a");
            await clickAt(map, 4002, 5001);
            expect(writes(calls)).toHaveLength(1);
        });
    });

    describe("what the person does while the step is busy", () => {
        it("is told, and keeps the pixels typed", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            model.busy(true);
            model.coordinates("10 20");
            model.placeTyped();
            await clickAt(map, 4000, 5000);
            expect(writes(calls)).toEqual([]);
            expect(model.error()).toContain("still being saved");
            expect(model.coordinates()).toBe("10 20");
        });

        it("puts the focus back on a row after validating or taking back", async () => {
            server();
            const { model } = await mount();
            await giveMap(model);
            const asked = vi.spyOn(document, "getElementById");
            model.validatePage();
            await settle();
            expect(asked).toHaveBeenCalledWith(model.rowId(model.tabId()));
            asked.mockClear();
            model.undoLast();
            await settle();
            expect(asked).toHaveBeenCalledWith(
                expect.stringContaining("ac-image-row-"),
            );
            asked.mockRestore();
        });
    });

    describe("the zone tool", () => {
        it("goes back to the point tool when Esc cancels the drawing", async () => {
            server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.chooseTool("zone");
            map.handlers["draw:canceled"]();
            expect(model.tool()).toBe("point");
            map.handlers["draw:canceled"]();
            expect(model.tool()).toBe("point");
        });
    });

    describe("Esc while a zone is being drawn", () => {
        it("cancels the whole gesture: the release that follows places nothing", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            model.chooseTool("zone");
            map.handlers.mousedown();
            map.handlers["draw:canceled"]();
            map.handlers.mouseup();
            await clickAt(map, 4000, 5000);
            expect(writes(calls)).toEqual([]);
            expect(model.tool()).toBe("point");
            await clickAt(map, 4000, 5000);
            expect(writes(calls)).toHaveLength(1);
        });

        it("swallows no click when no button was down", async () => {
            const { calls } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            model.chooseTool("zone");
            map.handlers["draw:canceled"]();
            await clickAt(map, 4000, 5000);
            expect(writes(calls)).toHaveLength(1);
        });
    });

    describe("leaving the step", () => {
        it("takes every listener and layer off the map", async () => {
            server();
            const { model, el } = await mount();
            const map = await giveMap(model);
            ko.cleanNode(el);
            ko.removeNode(el);
            await settle();
            const off = map.off.mock.calls.map(([name]) => name);
            for (const name of [
                "click",
                "draw:created",
                "draw:canceled",
                "moveend",
                "move",
            ]) {
                expect(off).toContain(name);
            }
            expect(map.removeLayer).toHaveBeenCalledTimes(2);
        });
    });

    describe("the keyboard", () => {
        const key = (name, extra = {}) => ({
            key: name,
            ctrlKey: false,
            metaKey: false,
            altKey: false,
            target: { tagName: "BUTTON" },
            preventDefault: vi.fn(),
            ...extra,
        });

        it("chooses the tools with P and Z, and says it", async () => {
            server();
            const { model } = await mount();
            await giveMap(model);
            const event = key("z");
            expect(model.onKey({}, event)).toBe(false);
            expect(event.preventDefault).toHaveBeenCalled();
            expect(model.tool()).toBe("zone");
            expect(model.live()).toBe("Zone tool");
            model.onKey({}, key("p"));
            expect(model.tool()).toBe("point");
        });

        it("decides no position with N and validates the page with V", async () => {
            const { calls } = server();
            const { model } = await mount();
            await giveMap(model);
            model.selectRow("a");
            model.onKey({}, key("n"));
            await settle();
            model.selectRow("c");
            model.onKey({}, key("v"));
            await settle();
            expect(placementsOf(calls).map((c) => c.body.items[0])).toEqual([
                { row: "a", position: { shape: "none" } },
                { row: "c", confirm: true },
            ]);
            expect(model.live()).toBe("1 position validated on f. 31v.");
        });

        it("moves on after a click on the « No position » button exactly as after N", async () => {
            const { calls } = server();
            const { model } = await mount();
            await giveMap(model);
            const html = (await source()).match(
                /<button[^>]*click: placeNone[^>]*>/,
            )[0];
            const holder = document.createElement("div");
            holder.innerHTML = `${html}</button>`;
            ko.applyBindings(model, holder);
            model.selectRow("a");
            holder.querySelector("button").click();
            await settle();
            const afterClick = model.currentId();
            model.selectRow("a");
            model.onKey({}, key("n"));
            await settle();
            expect(model.currentId()).toBe(afterClick);
            expect(afterClick).not.toBe("a");
            expect(placementsOf(calls).map((c) => c.body.items[0])).toEqual([
                { row: "a", position: { shape: "none" } },
            ]);
        });

        it("places the selected measure, not the first, when the « No position » button is clicked", async () => {
            const folio = () => ({ folio: cell("31v", "read", "name") });
            const { calls } = server({
                rows: ["p", "q", "r", "s", "t"].map((id) =>
                    makeRow(id, folio()),
                ),
            });
            const { model } = await mount();
            await giveMap(model);
            const html = (await source()).match(
                /<button[^>]*click: placeNone[^>]*>/,
            )[0];
            const holder = document.createElement("div");
            holder.innerHTML = `${html}</button>`;
            ko.applyBindings(model, holder);
            model.selectRow("p");
            holder.querySelector("button").click();
            await settle();
            model.selectRow("r");
            holder.querySelector("button").click();
            await settle();
            expect(placementsOf(calls).map((c) => c.body.items[0])).toEqual([
                { row: "p", position: { shape: "none" } },
                { row: "r", position: { shape: "none" } },
            ]);
            expect(stateOf(model, "r")).toBe("none");
            expect(model.currentId()).toBe("s");
        });

        it("leaves a key typed in a field alone", async () => {
            server();
            const { model } = await mount();
            expect(
                model.onKey({}, key("z", { target: { tagName: "INPUT" } })),
            ).toBe(true);
            expect(model.tool()).toBe("point");
        });

        it("moves through the list with the arrows and shows the page of the row", async () => {
            server();
            const { model } = await mount();
            await giveMap(model);
            model.selectRow("c");
            const event = key("ArrowDown");
            expect(model.onListKey({}, event)).toBe(false);
            expect(model.currentId()).toBe("e");
            expect(model.selectCanvas).toHaveBeenCalledWith(
                expect.objectContaining({ id: IMAGE(2) }),
            );
            expect(model.onListKey({}, key("x"))).toBe(true);
        });

        it("places the current row at the centre of the view with Enter on the list", async () => {
            const { calls } = server();
            const { model } = await mount();
            await giveMap(model);
            model.selectRow("a");
            const event = key("Enter", {
                target: { tagName: "BUTTON", closest: () => ({}) },
            });
            expect(model.onListKey({}, event)).toBe(false);
            expect(event.preventDefault).toHaveBeenCalled();
            await settle();
            expect(placementsOf(calls)[0].body.items[0]).toMatchObject({
                row: "a",
                position: { shape: "point", x: 100, y: 200 },
            });
        });

        it("places a point at the centre of the view", async () => {
            const { calls } = server();
            const { model } = await mount();
            await giveMap(model);
            model.selectRow("a");
            model.placeAtCentre();
            await settle();
            expect(placementsOf(calls)[0].body.items[0].position).toMatchObject(
                {
                    shape: "point",
                    x: 100,
                    y: 200,
                },
            );
        });

        it("places the pixels typed, and keeps what does not parse in the field", async () => {
            const { calls } = server();
            const { model } = await mount();
            await giveMap(model);
            model.selectRow("a");
            model.coordinates("12 abc");
            model.placeTyped();
            await settle();
            expect(writes(calls)).toEqual([]);
            expect(model.error()).toContain("Type x and y");
            expect(model.coordinates()).toBe("12 abc");
            model.coordinates("10 20 30 40");
            model.placeTyped();
            await settle();
            expect(placementsOf(calls)[0].body.items[0].position).toMatchObject(
                {
                    shape: "rect",
                    x: 10,
                    y: 20,
                    w: 30,
                    h: 40,
                },
            );
            expect(model.coordinates()).toBe("");
        });
    });

    describe("a list that moved under the gesture", () => {
        it("reads the run and the rows again and says to check the row", async () => {
            const { calls, fail } = server();
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            fail.set("POST /runs/r1/placements", 404);
            await clickAt(map, 4000, 5000);
            expect(
                calls.filter((c) => c.path === "/runs/r1/rows"),
            ).toHaveLength(2);
            expect(model.notice()).toContain("recalculated");
            expect(model.busy()).toBe(false);
        });
    });

    describe("a campaign that can no longer change", () => {
        it("places nothing and says so", async () => {
            const { calls } = server({ state: "written" });
            const { model } = await mount();
            const map = await giveMap(model);
            model.selectRow("a");
            await clickAt(map, 4000, 5000);
            model.placeNone();
            await settle();
            expect(writes(calls)).toEqual([]);
            expect(model.closedNote()).toContain("can no longer be modified");
            expect(model.editable()).toBe(false);
        });
    });

    describe("what the step holds", () => {
        it("keeps the tool and the row when Arches builds the component again", async () => {
            server();
            const first = await mount();
            first.model.chooseTool("zone");
            first.model.selectRow("c");
            [...document.body.childNodes].forEach((node) =>
                ko.removeNode(node),
            );
            const second = await mount({
                form: first.form,
                shared: first.runStore,
            });
            expect(second.model.tool()).toBe("zone");
            expect(second.model.currentId()).toBe("c");
        });

        it("puts the viewer back on the held view", async () => {
            server();
            const first = await mount();
            const map = await giveMap(first.model);
            first.model.selectRow("a");
            map.getCenter = () => ({ lat: -3, lng: 4 });
            map.handlers.moveend();
            [...document.body.childNodes].forEach((node) =>
                ko.removeNode(node),
            );
            await mount({ form: first.form, shared: first.runStore });
            const viewer = fakes.viewers[fakes.viewers.length - 1];
            expect(viewer.params.center).toEqual([-3, 4]);
            expect(viewer.params.zoom).toBe(5);
            expect(viewer.zoomToCanvas).toBe(false);
        });

        it("saves the run and what the rows still need as the step's value", async () => {
            server();
            const { form, model } = await mount();
            await form.save();
            expect(form.value()).toEqual({
                run_id: "r1",
                rows: 5,
                to_place: 3,
                to_check: 1,
            });
            expect(model.complete()).toBe(true);
        });
    });

    describe("the toolbar", () => {
        it("keeps the placement by centre and by typed pixels behind one toggle, closed at first, bound by the template", async () => {
            server();
            const { model } = await mount();
            const text = await source();
            expect(model.preciseOpen()).toBe(false);
            model.togglePrecise();
            expect(model.preciseOpen()).toBe(true);
            model.togglePrecise();
            expect(model.preciseOpen()).toBe(false);
            expect(text).toMatch(
                /class="ac-image-precise[^"]*" data-bind="[^"]*visible: preciseOpen"/,
            );
            expect(text).toMatch(/click: togglePrecise/);
            expect(text).toMatch(/aria-expanded/);
        });
    });

    describe("the template", () => {
        it("extends the viewer's template through its blocks and binds what the step holds", async () => {
            const text = await source();
            expect(text).toContain(
                '{% extends "views/components/iiif-viewer.htm" %}',
            );
            for (const block of [
                "workbench",
                "tabs",
                "sidepanel",
                "content_management",
                "gallery_header",
            ]) {
                expect(text).toContain(`{% block ${block} %}`);
                expect(text).toContain(`{% endblock ${block} %}`);
            }
            expect(text).not.toMatch(/html:\s/);
            expect(text).not.toMatch(/style=/);
            server();
            const { model } = await mount();
            for (const name of [
                "onKey",
                "onListKey",
                "goTo",
                "undoLast",
                "dismissToast",
                "dismissError",
                "selectRow",
                "goToGroup",
                "placeNone",
                "validatePage",
                "placeAtCentre",
                "placeTyped",
                "chooseTool",
                "rowId",
                "tabId",
                "currentId",
                "groups",
                "canValidate",
                "undoable",
                "editable",
                "busy",
                "aim",
                "coordinates",
                "preciseOpen",
                "togglePrecise",
                "coordinatesId",
                "coordinatesHint",
                "live",
                "note",
                "notice",
                "closedNote",
                "noImage",
                "showViewer",
                "toast",
                "error",
                "canDismiss",
                "ready",
                "tool",
                "mapOffered",
                "mapImages",
                "imageChoice",
                "opacity",
            ]) {
                expect(text, name).toContain(name);
                expect(model[name], name).toBeDefined();
            }
        });
    });
});
