import type {
    AnalysisHit,
    AnalysisPayload,
    CharacterizationSummary,
    ContentStateLink,
    DocumentAnalysis,
    DocumentComponent,
    DocumentHit,
    DocumentMatch,
    DocumentPayload,
    Facet,
    FacetValue,
    FileEntry,
    FileLayer,
    EventsResponse,
    HomeResponse,
    LayerMethod,
    LayerUnit,
    MapEvent,
    MapPlace,
    ProductLink,
    RangeFacet,
    SampleSummary,
    SearchResponse,
    SharePayload,
    Technique,
    ValueRef,
} from "@/manuspectrum/pages/AnalysisExplorer/api/types.ts";
import type {
    Annotation,
    UnlocatedAnalysis,
} from "@/manuspectrum/pages/AnalysisExplorer/folio/document-view.ts";

export function uuid(n: number): string {
    return `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
}

export function label(value: string): { value: string; lang: string } {
    return { value, lang: "en" };
}

export function documentHit(
    n: number,
    overrides: Partial<DocumentHit> = {},
): DocumentHit {
    return {
        type: "document",
        id: uuid(n),
        name: label(`Manuscript ${n}`),
        holding: null,
        analysisCount: n,
        thumbnail: `/thumbnail/${uuid(n)}`,
        unpublished: false,
        shelfmark: null,
        dates: null,
        description: null,
        documentType: null,
        ...overrides,
    };
}

export function analysisHit(
    n: number,
    overrides: Partial<AnalysisHit> = {},
): AnalysisHit {
    return {
        type: "analysis",
        id: uuid(100 + n),
        name: label(`MS${n}_f12_XRF_03`),
        technique: technique("http://example.org/xrf", "XRF", 1, uuid(900)),
        document: {
            id: uuid(1),
            model: "document",
            name: label("Manuscript 1"),
        },
        components: [],
        canvas: null,
        date: "2023-05",
        dataKinds: ["xy"],
        materials: [],
        unpublished: false,
        ...overrides,
    };
}

const GROUP_OF: Record<Facet["key"], Facet["group"]> = {
    place: "document",
    partType: "part",
    part: "part",
    project: "analysis",
    technique: "analysis",
    operator: "analysis",
    year: "analysis",
    material: "characterization",
    colour: "characterization",
    layer: "part",
    element: "characterization",
};

/** One facet value without mark nor swatch. */
export function facetValue(
    id: string,
    text: string = id,
    overrides: Partial<FacetValue> = {},
): FacetValue {
    return {
        id,
        label: label(text),
        count: 1,
        mark: null,
        swatch: null,
        parents: [],
        narrower: false,
        unpublished: false,
        ...overrides,
    };
}

/** A facet of `count` values; technique values carry a mark (code = label, colour by value), colour values no swatch. */
export function facet(key: Facet["key"], count: number): Facet {
    return {
        key,
        group: GROUP_OF[key],
        values: Array.from({ length: count }, (_, n) => ({
            id: `${key}-${n}`,
            label: label(`${key} ${n}`),
            count: n + 1,
            mark:
                key === "technique"
                    ? { code: `T${n}`, colour: n + 1, family: `${key}-${n}` }
                    : null,
            swatch: null,
            parents: [],
            narrower: false,
            unpublished: false,
        })),
        total: count,
        found: null,
    };
}

/** The home: two techniques, one project, no document of the day. */
export function homeResponse(
    overrides: Partial<HomeResponse> = {},
): HomeResponse {
    return {
        documentCount: 3,
        techniques: facet("technique", 2).values,
        projects: facet("project", 1).values,
        featured: null,
        unpublishedCount: 0,
        ...overrides,
    };
}

/** The century histogram of 1030–1465: five centuries, three rows without a date. */
export function rangeFacet(overrides: Partial<RangeFacet> = {}): RangeFacet {
    return {
        key: "period",
        group: "document",
        event: "production",
        min: 1030,
        max: 1465,
        buckets: [
            { from: 1001, to: 1100, count: 2 },
            { from: 1101, to: 1200, count: 0 },
            { from: 1201, to: 1300, count: 1 },
            { from: 1301, to: 1400, count: 4 },
            { from: 1401, to: 1500, count: 7 },
        ],
        undated: 3,
        ...overrides,
    };
}

export function searchResponse(
    overrides: Partial<SearchResponse> = {},
): SearchResponse {
    const results = overrides.results ?? [documentHit(1), documentHit(2)];
    return {
        total: results.length,
        page: { number: 1, size: 50, count: results.length },
        results,
        facets: [],
        unpublishedCount: 0,
        withoutAnalyses: 0,
        period: null,
        ...overrides,
    };
}

export function documentPayload(
    overrides: Partial<DocumentPayload> = {},
): DocumentPayload {
    return {
        id: uuid(1),
        name: label("Manuscript 1"),
        holding: label("Avranches, BM"),
        manifest: null,
        manifestSource: null,
        canvases: [
            {
                id: "https://iiif.example/c1",
                label: "f. 12r",
                image: { service: null, url: null, width: 1, height: 1 },
                analysisCount: 3,
                characterizationCount: 0,
                zoneUnit: null,
            },
            {
                id: "https://iiif.example/c2",
                label: "f. 12v",
                image: { service: null, url: null, width: 1, height: 1 },
                analysisCount: 0,
                characterizationCount: 0,
                zoneUnit: null,
            },
        ],
        techniques: {},
        analyses: [],
        components: [],
        characterizations: [],
        history: [],
        unpublishedCount: 0,
        unpublished: false,
        certaintyScale: { levels: [] },
        samples: [],
        ...overrides,
    };
}

export function mapEvent(overrides: Partial<MapEvent> = {}): MapEvent {
    return {
        id: "production:d1:p1",
        type: "production",
        carrier: { id: uuid(1), model: "document", name: label("Ms 59") },
        document: { id: uuid(1), name: label("Ms 59") },
        component: null,
        place: uuid(10),
        placeSource: "place",
        date: { start: 1301, end: 1400, approximate: false },
        materials: [],
        analyses: [uuid(100)],
        ...overrides,
    };
}

export function mapPlace(overrides: Partial<MapPlace> = {}): MapPlace {
    return {
        id: uuid(10),
        name: label("Paris"),
        lngLat: [2.35, 48.85],
        geometryKind: "point",
        extentKm: null,
        parent: null,
        unpublished: false,
        authorities: {},
        ...overrides,
    };
}

export function eventsResponse(
    overrides: Partial<EventsResponse> = {},
): EventsResponse {
    return {
        events: [mapEvent()],
        places: { [uuid(10)]: mapPlace() },
        unplaced: 0,
        period: null,
        materials: {},
        coveringMaterials: {},
        colours: {},
        analysisNames: { [uuid(100)]: label("X01") },
        analysisTechniques: {},
        certaintyScale: { levels: [] },
        ...overrides,
    };
}

export function documentMatch(
    overrides: Partial<DocumentMatch> = {},
): DocumentMatch {
    return {
        facets: [],
        kept: { analyses: [], characterizations: [] },
        total: 0,
        period: null,
        ...overrides,
    };
}

export interface DocumentShown extends Partial<DocumentPayload> {
    /** Zones drawn on the pages; their canvases must be canvases of the payload. */
    annotations?: Annotation[];
    unlocated?: UnlocatedAnalysis[];
    /** Identified materials the filters do not keep. */
    dimmed?: string[];
    facets?: Facet[];
    /** The range facet of the document's analyses. */
    period?: RangeFacet | null;
}

/**
 * The document payload and the match the server sends for a document that
 * shows `annotations` and `unlocated` (in the order of their analyses' first
 * entry), each analysis kept when its entries match.
 */
export function documentResponses({
    annotations = [],
    unlocated = [],
    dimmed = [],
    facets = [],
    period = null,
    ...overrides
}: DocumentShown = {}): { payload: DocumentPayload; match: DocumentMatch } {
    const payload = documentPayload(overrides);
    const analyses = new Map<string, DocumentAnalysis>();
    const techniques: Record<string, Technique> = {};
    const kept = new Set<string>();
    for (const entry of [...annotations, ...unlocated]) {
        if (entry.technique) techniques[entry.technique.uri] = entry.technique;
        if (entry.match) kept.add(entry.analysis);
        if (!analyses.has(entry.analysis)) {
            analyses.set(entry.analysis, {
                id: entry.analysis,
                name: entry.name,
                technique: entry.technique?.uri ?? null,
                dataKind: entry.dataKind,
                unpublished: entry.unpublished,
                components: entry.components,
                zones: [],
            });
        }
    }
    for (const entry of annotations) {
        const canvas = payload.canvases.findIndex(
            (candidate) => candidate.id === entry.canvas,
        );
        if (canvas < 0) throw new Error(`no canvas ${entry.canvas}`);
        analyses.get(entry.analysis)!.zones.push({
            canvas,
            shape: entry.shape,
            unit: entry.unit,
            feature: entry.key,
        });
    }
    return {
        payload: { ...payload, techniques, analyses: [...analyses.values()] },
        match: documentMatch({
            facets,
            period,
            kept: {
                analyses: [...kept],
                characterizations: payload.characterizations
                    .map((summary) => summary.id)
                    .filter((id) => !dimmed.includes(id)),
            },
            total: kept.size,
        }),
    };
}

/** A technique as the server sends it: `code` defaults to the label, `family` to its own uri. */
export function technique(
    uri: string,
    text: string,
    colour: number | null = 1,
    id: string = uri,
    code: string = text,
    family: string = uri,
): Technique {
    return { id, uri, label: label(text), code, colour, family };
}

export function valueRef(uri: string, text: string): ValueRef {
    return { id: uri, uri, label: label(text) };
}

/** A band unit as the server sends it: the item's label (« Nanometre ») and its symbol, the alternative label (« nm »). */
export function layerUnit(
    text = "Nanometre",
    symbol: string | null = "nm",
    lang = "en",
): LayerUnit {
    return {
        ...valueRef("http://example.org/unit-nm", text),
        label: { value: text, lang },
        symbol,
    };
}

/** A processing method as the server sends it: the item's label (« Principal component analysis ») and its symbol, the alternative label (« PCA »). */
export function layerMethod(
    text = "Principal component analysis",
    symbol: string | null = "PCA",
    uri = "http://example.org/pca",
): LayerMethod {
    return { ...valueRef(uri, text), symbol };
}

export function annotation(
    n: number,
    overrides: Partial<Annotation> = {},
): Annotation {
    return {
        key: `an:${uuid(100 + n)}:f${n}`,
        analysis: uuid(100 + n),
        canvas: "https://iiif.example/c1",
        shape: { type: "point", x: 100 * n, y: 50 * n },
        unit: null,
        technique: technique("http://example.org/xrf", "XRF"),
        name: label(`MS1_f12_XRF_0${n}`),
        dataKind: "xy",
        unpublished: false,
        components: [],
        match: true,
        ...overrides,
    };
}

export function documentComponent(
    n: number,
    overrides: Partial<DocumentComponent> = {},
): DocumentComponent {
    return {
        id: uuid(700 + n),
        name: label(`Component ${n}`),
        zones: [
            {
                canvas: 0,
                unit: null,
                shape: { type: "rect", x: 30 * n, y: 40 * n, w: 50, h: 60 },
                feature: uuid(950 + n),
            },
        ],
        unpublished: false,
        ...overrides,
    };
}

export function sample(
    n: number,
    overrides: Partial<SampleSummary> = {},
): SampleSummary {
    return {
        id: uuid(600 + n),
        name: label(`Sample ${n}`),
        zone: {
            canvas: "https://iiif.example/c1",
            unit: null,
            shape: { type: "rect", x: 40 * n, y: 60 * n, w: 20, h: 10 },
        },
        analyses: [],
        unpublished: false,
        ...overrides,
    };
}

export function characterization(
    n: number,
    overrides: Partial<CharacterizationSummary> = {},
): CharacterizationSummary {
    return {
        id: uuid(500 + n),
        name: label(`Characterization ${n}`),
        objects: [],
        components: [],
        materials: [
            {
                value: valueRef("http://example.org/vermilion", "Vermilion"),
                confidence: null,
                proportion: null,
            },
        ],
        colours: [
            { ...valueRef("http://example.org/red", "Red"), swatch: null },
        ],
        layers: [],
        elements: [],
        zone: null,
        evidence: [],
        note: null,
        sources: [],
        authors: [],
        date: { start: null, end: null },
        reportUrl: `/en/report/${uuid(500 + n)}`,
        unpublished: false,
        ...overrides,
    };
}

export function fileEntry(overrides: Partial<FileEntry> = {}): FileEntry {
    return {
        id: uuid(700),
        name: "X01_f1v.csv",
        size: 4200,
        format: "text/csv",
        role: "readable",
        pairedWith: null,
        dataKind: "xy",
        viewer: {
            rendererConfigId: uuid(800),
            presetKey: "xrf",
            configName: "XRF — energy / counts",
            xLabel: "Energy (keV)",
            yLabel: "Counts",
            axisKey: "xrf:energy",
            points: null,
            decimated: false,
        },
        layers: [],
        license: {
            id: "cc-by",
            url: "https://creativecommons.org/licenses/by/4.0/",
            label: label("CC BY 4.0"),
            attribution: null,
            noDerivatives: false,
            inRightsRegistry: true,
            isDefault: false,
        },
        downloadUrl: "http://testserver/files/x01.csv",
        previewUrl: `http://testserver/api/spectrum-preview/${uuid(700)}`,
        zone: null,
        ...overrides,
    };
}

/** A layer with no tile (situation A, spec §7); `overrides` lays a mapping on it. */
export function layerOf(
    overrides: Partial<FileLayer> & { index: number },
): FileLayer {
    return {
        id: `http://testserver/iiif/canvas/${overrides.index}`,
        label: "",
        image: {
            service: "https://iiif.example/image/pb",
            url: null,
            width: 2000,
            height: 3000,
        },
        content: null,
        elements: [],
        emissionLine: null,
        band: null,
        processing: null,
        note: null,
        ...overrides,
    };
}

export function imagingEntry(overrides: Partial<FileEntry> = {}): FileEntry {
    const image = {
        service: "https://iiif.example/image/pb",
        url: null,
        width: 2000,
        height: 3000,
    };
    return fileEntry({
        id: `${uuid(101)}:imaging:0`,
        name: "maXRF f. 1v",
        size: null,
        format: "application/ld+json",
        role: "other",
        dataKind: "chemical-imaging",
        viewer: {
            rendererConfigId: null,
            presetKey: null,
            configName: null,
            xLabel: null,
            yLabel: null,
            axisKey: null,
            points: null,
            decimated: false,
        },
        layers: [
            layerOf({ index: 0, label: "Pb", image }),
            layerOf({
                index: 1,
                label: "Hg",
                image: { ...image, service: "https://iiif.example/image/hg" },
            }),
        ],
        previewUrl: null,
        ...overrides,
    });
}

/** The content state of zone `feature` of `analysis`, as the server lists it. */
export function contentStateLink(
    analysis: string,
    feature: string,
): ContentStateLink {
    return {
        feature,
        url: `http://testserver/iiif/v3/content-state/${analysis}/${feature}`,
    };
}

export function analysisPayload(
    overrides: Partial<AnalysisPayload> = {},
): AnalysisPayload {
    return {
        id: uuid(101),
        name: label("MS1_f12_XRF_03"),
        technique: technique("http://example.org/xrf", "XRF"),
        instrument: null,
        operators: [],
        projects: [],
        date: { start: "2023-05-02", end: null },
        document: {
            id: uuid(1),
            model: "document",
            name: label("Manuscript 1"),
        },
        components: [],
        sample: null,
        files: [fileEntry()],
        conditions: [],
        evidenceOf: [],
        dataset: null,
        bibliography: [],
        citation: {
            text: `MS1_f12_XRF_03 [Dataset]. ManuSpectrum. http://testserver/report/${uuid(101)}. Accessed 2026-09-26.`,
            bibtex: "@dataset{manuspectrumnd000000,\n\ttitle = {MS1_f12_XRF_03}\n}\n",
        },
        availability: `The data are available in ManuSpectrum (http://testserver/report/${uuid(101)}).`,
        manifest: `http://testserver/iiif/v3/explorer-manifest?ids=an:${uuid(101)}:-`,
        contentStates: [contentStateLink(uuid(101), uuid(901))],
        permalink: `http://testserver/report/${uuid(101)}`,
        reportUrl: `/en/report/${uuid(101)}`,
        certaintyScale: { levels: [] },
        unpublished: false,
        ...overrides,
    };
}

/** A share payload of a document with one analysis, no dataset, within the export bounds. */
export function sharePayload(
    overrides: Partial<SharePayload> = {},
): SharePayload {
    const query = `document=${uuid(1)}`;
    const product = (route: string, lang = "&lang=en"): ProductLink => {
        const path = `/${route}?${query}${lang}`;
        return { url: `http://testserver${path}`, path };
    };
    return {
        scope: {
            kind: "document",
            key: query,
            analyses: 1,
            characterizations: 0,
            spectra: 1,
            drafts: 0,
            missing: [],
        },
        citations: [analysisPayload().citation],
        availability: `The data are available in ManuSpectrum (http://testserver/report/${uuid(1)}).`,
        export: { files: 2, bytes: 2_400_000, overLimit: false, documents: [] },
        links: {
            manifest: product("iiif/v3/explorer-manifest", ""),
            manifestTooLarge: false,
            seriesCsv: null,
            export: product("api/explorer/export"),
        },
        ...overrides,
    };
}
