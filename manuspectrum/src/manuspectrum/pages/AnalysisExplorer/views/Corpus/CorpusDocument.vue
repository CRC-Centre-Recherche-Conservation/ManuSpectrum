<script setup lang="ts">
import {
    computed,
    inject,
    nextTick,
    onScopeDispose,
    provide,
    ref,
    useTemplateRef,
    watch,
} from "vue";
import { useMediaQuery } from "@vueuse/core";
import Drawer from "openvue/drawer";
import { useGettext } from "vue3-gettext";

import BusyStatus from "@/manuspectrum/pages/AnalysisExplorer/components/BusyStatus.vue";
import DraftBanner from "@/manuspectrum/pages/AnalysisExplorer/components/DraftBanner.vue";
import ReturnPill from "@/manuspectrum/pages/AnalysisExplorer/components/ReturnPill.vue";
import UnavailableState from "@/manuspectrum/pages/AnalysisExplorer/components/UnavailableState.vue";
import FacetRail from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/components/FacetRail.vue";
import RailPanel from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/components/RailPanel.vue";
import AnalysisCard from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/AnalysisCard.vue";
import CanvasStrip from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/CanvasStrip.vue";
import ComponentCard from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/ComponentCard.vue";
import CharacterizationCard from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/CharacterizationCard.vue";
import FolioLegend from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/FolioLegend.vue";
import FolioMap from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/FolioMap.vue";
import FolioViewSwitch from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/FolioViewSwitch.vue";
import OutsideFiltersToggle from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/OutsideFiltersToggle.vue";
import OnThisPage from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/OnThisPage.vue";
import SampleCard from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/SampleCard.vue";

import { searchOf } from "@/manuspectrum/public/useUrlState.ts";
import { useAnalysis } from "@/manuspectrum/pages/AnalysisExplorer/composables/useAnalysis.ts";
import { useDocument } from "@/manuspectrum/pages/AnalysisExplorer/composables/useDocument.ts";
import {
    facetQueryOf,
    useDocumentMatch,
} from "@/manuspectrum/pages/AnalysisExplorer/composables/useDocumentMatch.ts";
import { useFacetLabels } from "@/manuspectrum/pages/AnalysisExplorer/composables/useFacetLabels.ts";
import { useRegistration } from "@/manuspectrum/pages/AnalysisExplorer/composables/useRegistration.ts";
import { useScreenHeading } from "@/manuspectrum/pages/AnalysisExplorer/composables/useScreenHeading.ts";
import { useSelectionToggle } from "@/manuspectrum/pages/AnalysisExplorer/composables/useSelectionToggle.ts";
import { filterQuery } from "@/manuspectrum/pages/AnalysisExplorer/composables/useSearch.ts";
import {
    characterizationComponents,
    componentAnalyses,
    componentMaterials,
} from "@/manuspectrum/pages/AnalysisExplorer/folio/component-analyses.ts";
import { probeTurn } from "@/manuspectrum/pages/AnalysisExplorer/folio/capture.ts";
import { documentView } from "@/manuspectrum/pages/AnalysisExplorer/folio/document-view.ts";
import { formatProductionDate } from "@/manuspectrum/pages/AnalysisExplorer/format.ts";
import { shapeBounds } from "@/manuspectrum/pages/AnalysisExplorer/folio/geometry.ts";
import {
    firstMatchingPage,
    pageCounts,
} from "@/manuspectrum/pages/AnalysisExplorer/folio/page-counts.ts";
import { folioOverlays } from "@/manuspectrum/pages/AnalysisExplorer/folio/overlays.ts";
import {
    boxOfBounds,
    turn,
} from "@/manuspectrum/pages/AnalysisExplorer/folio/registration.ts";
import {
    techniqueKey,
    techniqueStyles,
} from "@/manuspectrum/pages/AnalysisExplorer/folio/techniques.ts";
import {
    ANNOUNCE_KEY,
    CURTAIN_KEY,
    DOCUMENT_NAME_KEY,
    FOLIO_CANVAS_KEY,
    FOLIO_ZONES_KEY,
    RESULTS_MEMO_KEY,
} from "@/manuspectrum/pages/AnalysisExplorer/injection-keys.ts";
import {
    INTRO_BAR_ID,
    introBar,
} from "@/manuspectrum/pages/AnalysisExplorer/intro-bar.ts";
import { analysisKey } from "@/manuspectrum/pages/AnalysisExplorer/selection/entries.ts";
import { slotLabel } from "@/manuspectrum/pages/AnalysisExplorer/store/basket.ts";
import { isViewAvailable } from "@/manuspectrum/pages/AnalysisExplorer/views/registry.ts";
import { warmViewer } from "@/manuspectrum/pages/AnalysisExplorer/viewers/registry.ts";
import {
    hasActiveFilters,
    selectedFacets,
    useExplorerStore,
} from "@/manuspectrum/pages/AnalysisExplorer/store/explorer.ts";
import { liveFor } from "@/manuspectrum/pages/AnalysisExplorer/folio/live-unit.ts";
import {
    snapshotOf,
    toQuery,
} from "@/manuspectrum/pages/AnalysisExplorer/store/url.ts";

import type { LiveReport } from "@/manuspectrum/pages/AnalysisExplorer/folio/live-unit.ts";
import type {
    CharacterizationSummary,
    DocumentCanvas,
    FacetKey,
    Label,
} from "@/manuspectrum/pages/AnalysisExplorer/api/types.ts";
import type {
    DocumentOrigin,
    Focus,
    FolioView,
} from "@/manuspectrum/pages/AnalysisExplorer/store/types.ts";
import type { FolioOverlay } from "@/manuspectrum/pages/AnalysisExplorer/folio/overlays.ts";
import type { PageCount } from "@/manuspectrum/pages/AnalysisExplorer/folio/page-counts.ts";
import type { TechniqueStyle } from "@/manuspectrum/pages/AnalysisExplorer/folio/techniques.ts";
import type { CaptureFailure } from "@/manuspectrum/pages/AnalysisExplorer/folio/capture.ts";
import type {
    Box,
    Frame,
} from "@/manuspectrum/pages/AnalysisExplorer/folio/registration.ts";
import type { ResultsMemo } from "@/manuspectrum/pages/AnalysisExplorer/injection-keys.ts";
import type { LegendEntry } from "@/manuspectrum/pages/AnalysisExplorer/views/Corpus/document/FolioLegend.vue";

const NARROW_QUERY = "(max-width: 48rem)";
const PHONE_QUERY = "(max-width: 30rem)";
const CARD_HEADING_ID = "explorer-card-heading";

const props = defineProps<{ documentId: string }>();

const store = useExplorerStore();
const gettext = useGettext();
const { $gettext, $ngettext, interpolate } = gettext;
const payload = useDocument(() => props.documentId);
const match = useDocumentMatch(
    () => props.documentId,
    () => filterQuery(store.filters),
);
const resultsMemo = inject(
    RESULTS_MEMO_KEY,
    () => ref<ResultsMemo | null>(null),
    true,
);
/** The match of this document; a match of the document shown before is not taken. */
const currentMatch = computed(() =>
    match.data.value?.documentId === props.documentId
        ? match.data.value.match
        : null,
);
/** The query the rail searches its facets with: the filters of the match shown, on this document. */
const facetQuery = computed(() => {
    const loaded = match.loaded.value;
    return currentMatch.value && loaded ? facetQueryOf(loaded) : null;
});
useFacetLabels(() => currentMatch.value?.facets);
const focusedAnalysis = computed(() =>
    store.focus?.kind === "analysis" ? store.focus.id : null,
);
const analysis = useAnalysis(() => focusedAnalysis.value);
const registration = useRegistration();
const selection = useSelectionToggle();
const narrow = useMediaQuery(NARROW_QUERY);
const phone = useMediaQuery(PHONE_QUERY);
const heading = useTemplateRef<HTMLElement>("heading");
const backPill = useTemplateRef<{ element: HTMLElement | null }>("back-pill");
const folio = useTemplateRef<{
    focusTarget: (id: string) => void;
    focusCurrent: () => void;
}>("folio");
const card = useTemplateRef<{ focusHeading: () => void }>("card");
const rail = useTemplateRef<{ focusFilters: () => void }>("rail");
const side = useTemplateRef<HTMLElement>("side");

const hasIntroBar = introBar() !== null;
const curtain = ref<string | null>(null);
/** The key of the laid layer being adjusted on the folio. */
const adjusting = ref<string | null>(null);
/** The key of the laid layer whose capture is being taken. */
const capturing = ref<string | null>(null);
/** Whether a capture was just saved: the status line offers Compare. */
const captureSaved = ref(false);
/** Whether a turn is being checked with the image server. */
const turning = ref(false);
let mounted = true;
onScopeDispose(() => {
    mounted = false;
});
const announce = inject(ANNOUNCE_KEY, () => undefined);
const documentName = inject(
    DOCUMENT_NAME_KEY,
    () => ref<string | null>(null),
    true,
);
let pageToFollow = store.focus !== null;
/** The document whose first payload has placed the page. */
let landedOn: string | null = null;
let openedOver: string | null = null;
/** The identified material lit on the folio and in the list: under the pointer or the focus in one of them. */
const preview = ref<string | null>(null);
/** The `data-focus` of the list entry that opened the card, if a list entry did. */
let openedFrom: string | null = null;

/** The document's payload under the match of the current filters (every analysis kept until the first match). */
const data = computed(() =>
    payload.data.value?.id === props.documentId
        ? documentView(payload.data.value, currentMatch.value)
        : null,
);
watch(
    () => data.value?.name.value ?? null,
    (name) => {
        documentName.value = name;
    },
    { immediate: true },
);
onScopeDispose(() => {
    documentName.value = null;
});
/** The publisher's manifest URL, only when it is an http(s) address. */
const manifestSourceHref = computed(() => {
    const source = data.value?.manifestSource;
    if (!source) return null;
    try {
        const { protocol } = new URL(source);
        return protocol === "http:" || protocol === "https:" ? source : null;
    } catch {
        return null;
    }
});
const busy = computed(
    () =>
        payload.status.value === "loading" || match.status.value === "loading",
);
function hasFailed(status: string): boolean {
    return status === "error" || status === "unavailable";
}
const failed = computed(
    () => hasFailed(payload.status.value) || hasFailed(match.status.value),
);
const failedStatus = computed(() =>
    payload.status.value === "error" || match.status.value === "error"
        ? "error"
        : "unavailable",
);
/** S7 replaces the screen only when this document was never shown; a failed reload is reported inline. */
const isUnavailable = computed(
    () => hasFailed(payload.status.value) && data.value === null,
);
const certaintyScale = computed(
    () => data.value?.certaintyScale ?? { levels: [] },
);
const canvases = computed(() => data.value?.canvases ?? []);
/** A result names a page by its canvas id or by its image service (as Arches annotations do). */
function isCanvas(
    canvas: DocumentCanvas,
    name: string | null | undefined,
): boolean {
    return (
        Boolean(name) &&
        (canvas.id === name ||
            canvas.image.service?.replace(/\/$/, "") ===
                name?.replace(/\/$/, ""))
    );
}

const perPage = computed(() =>
    data.value ? pageCounts(data.value) : new Map<string, PageCount>(),
);
const filtered = computed(() => hasActiveFilters(store.filters));
const currentCanvas = computed(
    () =>
        canvases.value.find((canvas) =>
            isCanvas(canvas, store.document?.canvas),
        ) ??
        canvases.value.find((canvas) => canvas.analysisCount > 0) ??
        canvases.value[0] ??
        null,
);
/** Feature id of the focused analysis's zone for its IIIF link: its zone on the page shown, else its first one; null when unlocated. */
const focusedFeature = computed(() => {
    const loaded = payload.data.value;
    const id = focusedAnalysis.value;
    if (!id || loaded?.id !== props.documentId) return null;
    const zones = loaded.analyses.find((entry) => entry.id === id)?.zones;
    if (!zones || zones.length === 0) return null;
    const here = currentCanvas.value?.id;
    const zone =
        zones.find((entry) => loaded.canvases[entry.canvas]?.id === here) ??
        zones[0];
    return zone.feature;
});
const pageAnnotations = computed(() =>
    (data.value?.annotations ?? []).filter(
        (entry) => entry.canvas === currentCanvas.value?.id,
    ),
);
/** Whether the analyses and identified materials the filters leave out are left out of the folio and the lists. */
const hideOutside = computed(() => filtered.value && !store.showOutside);
/** The analyses of this page and those without a position that the filters leave out, once each. */
const excludedAnalyses = computed(
    () =>
        new Set(
            [...pageAnnotations.value, ...(data.value?.unlocated ?? [])]
                .filter((entry) => !entry.match)
                .map((entry) => entry.analysis),
        ),
);
const excludedCount = computed(() => excludedAnalyses.value.size);
/** The identified materials of this page and without a zone that the filters leave out. */
const excludedMaterialsCount = computed(
    () =>
        (data.value?.characterizations ?? []).filter(
            (summary) =>
                (!summary.zone ||
                    summary.zone.canvas === currentCanvas.value?.id) &&
                !(data.value?.keptCharacterizations.has(summary.id) ?? true),
        ).length,
);
/** Whether the switch is offered: a filter is active and something is left out, or the outside is hidden (it must stay reachable). Without a filter the outside is shown, whatever `outside=hide` says. */
const outsideSwitchShown = computed(
    () =>
        filtered.value &&
        (excludedCount.value > 0 ||
            excludedMaterialsCount.value > 0 ||
            !store.showOutside),
);
/** Whether an analysis is listed and drawn: kept by the filters, shown while outside ones are shown, or the one in focus. */
function isShownAnalysis(entry: { analysis: string; match: boolean }): boolean {
    return (
        entry.match ||
        !hideOutside.value ||
        entry.analysis === focusedAnalysis.value
    );
}
function isShownMaterial(summary: CharacterizationSummary): boolean {
    return (
        !hideOutside.value ||
        (data.value?.keptCharacterizations.has(summary.id) ?? true) ||
        (store.focus?.kind === "characterization" &&
            store.focus.id === summary.id)
    );
}
const shownAnnotations = computed(() =>
    pageAnnotations.value.filter(isShownAnalysis),
);
const shownUnlocated = computed(() =>
    (data.value?.unlocated ?? []).filter(isShownAnalysis),
);
/** How many analyses outside the filters the lists leave out. */
const hiddenCount = computed(
    () =>
        [...excludedAnalyses.value].filter(
            (id) =>
                ![...shownAnnotations.value, ...shownUnlocated.value].some(
                    (entry) => entry.analysis === id,
                ),
        ).length,
);
const pageCharacterizations = computed(() =>
    (data.value?.characterizations ?? []).filter(
        (summary) =>
            summary.zone?.canvas === currentCanvas.value?.id &&
            isShownMaterial(summary),
    ),
);
/** The identified materials drawn on this page and those without a zone. */
const listedCharacterizations = computed(() =>
    (data.value?.characterizations ?? []).filter(
        (summary) =>
            (!summary.zone ||
                summary.zone.canvas === currentCanvas.value?.id) &&
            isShownMaterial(summary),
    ),
);
/** Every identified material of this page and without a zone, shown or not: what the views offered depend on. */
const availableCharacterizations = computed(() =>
    (data.value?.characterizations ?? []).filter(
        (summary) =>
            !summary.zone || summary.zone.canvas === currentCanvas.value?.id,
    ),
);
/** The samples drawn on this page. */
const pageSamples = computed(() =>
    (data.value?.samples ?? []).filter(
        (entry) => entry.zone?.canvas === currentCanvas.value?.id,
    ),
);
/** The samples drawn on this page and those without a zone. */
const listedSamples = computed(() =>
    (data.value?.samples ?? []).filter(
        (entry) => !entry.zone || entry.zone.canvas === currentCanvas.value?.id,
    ),
);
/** The index of the page shown among the document's pages, -1 without one. */
const currentCanvasIndex = computed(() =>
    currentCanvas.value ? canvases.value.indexOf(currentCanvas.value) : -1,
);
/** The Components with a zone on this page, each reduced to its zones here: what the folio outlines. */
const pageComponents = computed(() =>
    (data.value?.components ?? []).flatMap((entry) => {
        const zones = entry.zones.filter(
            (zone) => zone.canvas === currentCanvasIndex.value,
        );
        return zones.length > 0 ? [{ ...entry, zones }] : [];
    }),
);
/** The Components of this page and those observed by one of its analyses (or an analysis without a position), in the payload's order. */
const listedComponents = computed(() => {
    const observed = new Set(
        [...pageAnnotations.value, ...(data.value?.unlocated ?? [])].flatMap(
            (entry) => (entry.component ? [entry.component] : []),
        ),
    );
    const placed = new Set(pageComponents.value.map((entry) => entry.id));
    return (data.value?.components ?? []).filter(
        (entry) => placed.has(entry.id) || observed.has(entry.id),
    );
});
/** The folio views that have something on this page, in the order of the switch. */
const availableViews = computed(() => {
    const views: FolioView[] = [];
    if (
        pageAnnotations.value.length > 0 ||
        (data.value?.unlocated ?? []).length > 0
    )
        views.push("analyses");
    if (availableCharacterizations.value.length > 0)
        views.push("characterizations");
    if (listedSamples.value.length > 0) views.push("samples");
    return views;
});
/** The view the folio and the page list show: the one chosen, or the first this page has. */
const folioView = computed<FolioView>(() =>
    availableViews.value.includes(store.folioView)
        ? store.folioView
        : availableViews.value[0] ?? "analyses",
);
/** Names of the document's analyses, by id. */
const analysisNames = computed(
    () =>
        new Map<string, Label>(
            [
                ...(data.value?.annotations ?? []),
                ...(data.value?.unlocated ?? []),
            ].map((entry) => [entry.analysis, entry.name]),
        ),
);
const styles = computed(() =>
    techniqueStyles(
        [
            ...(data.value?.annotations ?? []).map((entry) => entry.technique),
            ...(data.value?.unlocated ?? []).map((entry) => entry.technique),
        ],
        { value: $gettext("Analysis"), lang: "" },
    ),
);
/** The technique style of each analysis of the document, by id. */
const analysisStyles = computed(() => {
    const byAnalysis = new Map<string, TechniqueStyle>();
    for (const entry of [
        ...(data.value?.annotations ?? []),
        ...(data.value?.unlocated ?? []),
    ]) {
        const style = styles.value.get(techniqueKey(entry.technique));
        if (style) byAnalysis.set(entry.analysis, style);
    }
    return byAnalysis;
});
/** The techniques drawn on this page (in the analyses view, or lit as evidence), with their number of analyses. */
const pageLegend = computed<LegendEntry[]>(() => {
    const drawn =
        folioView.value === "analyses"
            ? shownAnnotations.value
            : shownAnnotations.value.filter(
                  (entry) => lit.value?.has(entry.analysis) ?? false,
              );
    const analyses = new Map<string, Set<string>>();
    for (const entry of drawn) {
        const key = techniqueKey(entry.technique);
        analyses.set(key, (analyses.get(key) ?? new Set()).add(entry.analysis));
    }
    return [...styles.value.values()]
        .filter((style) => analyses.has(style.key))
        .map((style) => ({
            key: style.key,
            code: style.code,
            colour: style.colour,
            label: style.label,
            count: analyses.get(style.key)!.size,
        }));
});
/** The Selection slots of each analysis or identified material, by id. */
const slots = computed(() => {
    const map = new Map<string, string[]>();
    for (const item of store.basket) {
        const id = item.key.split(":")[1];
        map.set(id, [...(map.get(id) ?? []), slotLabel(item.slot)]);
    }
    return map;
});
const openCharacterization = computed(() => {
    const focus = store.focus;
    if (focus?.kind !== "characterization") return null;
    return (
        data.value?.characterizations.find(
            (summary) => summary.id === focus.id,
        ) ?? null
    );
});
const openSample = computed(() => {
    const focus = store.focus;
    if (focus?.kind !== "sample") return null;
    return data.value?.samples.find((entry) => entry.id === focus.id) ?? null;
});
const openComponent = computed(() => {
    const focus = store.focus;
    if (focus?.kind !== "component") return null;
    return (
        data.value?.components.find((entry) => entry.id === focus.id) ?? null
    );
});
/** The analyses of the open Component that this document holds. */
const openComponentAnalyses = computed(() =>
    data.value && openComponent.value
        ? componentAnalyses(data.value, openComponent.value.id, styles.value)
        : [],
);
/** The identified materials linked to the open Component. */
const openComponentMaterials = computed(() =>
    data.value && openComponent.value
        ? componentMaterials(data.value, openComponent.value.id)
        : [],
);
/** The Components the open identified material is linked to. */
const openCharacterizationComponents = computed(() =>
    data.value && openCharacterization.value
        ? characterizationComponents(data.value, openCharacterization.value)
        : [],
);
const cardOpen = computed(
    () =>
        focusedAnalysis.value !== null ||
        openCharacterization.value !== null ||
        openSample.value !== null ||
        openComponent.value !== null,
);
const lit = computed(() =>
    openCharacterization.value
        ? new Set(openCharacterization.value.evidence.map((entry) => entry.id))
        : null,
);
const dimmedMaterials = computed(
    () =>
        new Set(
            (data.value?.characterizations ?? [])
                .filter(
                    (summary) =>
                        !data.value?.keptCharacterizations.has(summary.id),
                )
                .map((summary) => summary.id),
        ),
);
const zones = computed<ReadonlySet<string>>(
    () =>
        new Set(
            pageAnnotations.value
                .filter((entry) => shapeBounds(entry.shape) !== null)
                .map((entry) => entry.analysis),
        ),
);
/** What `FolioMap` last read of its live layer; it counts only for the canvas it was read on (`liveFor`). */
const liveReport = ref<LiveReport | null>(null);
const overlays = computed(() =>
    folioOverlays(
        analysis.data.value?.id === focusedAnalysis.value
            ? analysis.data.value
            : null,
        store.overlays,
        pageAnnotations.value,
        {
            canvas: currentCanvas.value?.id ?? null,
            unit: currentCanvas.value?.zoneUnit ?? null,
            live: liveFor(currentCanvas.value?.id ?? null, liveReport.value),
            registration:
                focusedAnalysis.value === null
                    ? null
                    : registration.get(focusedAnalysis.value),
        },
    ),
);
const pageCount = computed(() => {
    const matches = new Map(
        pageAnnotations.value.map((entry) => [entry.analysis, entry.match]),
    );
    const total = matches.size;
    return interpolate(
        $ngettext(
            "%{n} / %{total} analysis on this page",
            "%{n} / %{total} analyses on this page",
            total,
        ),
        { n: [...matches.values()].filter(Boolean).length, total },
        true,
    );
});
/** « Production: 15th century · Le Mont-Saint-Michel »: the date and the places of the production line, either one alone; empty without a line. */
const production = computed(() => {
    const line = data.value?.history.find(
        (entry) =>
            entry.type === "production" && entry.carrier.model === "document",
    );
    if (!line) return "";
    const date = formatProductionDate(
        line.date,
        $gettext,
        interpolate,
        gettext.current,
    );
    const places = line.places.map((place) => place.name.value).join(", ");
    const text = [date, places].filter((part) => part !== "").join(" · ");
    return text
        ? interpolate($gettext("Production: %{text}"), { text }, true)
        : "";
});
const counts = computed(() => {
    const analyses = new Set([
        ...(data.value?.annotations ?? []).map((entry) => entry.analysis),
        ...(data.value?.unlocated ?? []).map((entry) => entry.analysis),
    ]).size;
    const materials = data.value?.characterizations.length ?? 0;
    return [
        interpolate(
            $ngettext("%{n} analysis", "%{n} analyses", analyses),
            { n: analyses },
            true,
        ),
        interpolate(
            $ngettext(
                "%{n} identified material",
                "%{n} identified materials",
                materials,
            ),
            { n: materials },
            true,
        ),
    ].join(" · ");
});
/** The label of the button that closes the filter drawer: the document's analyses the filters keep. */
const showLabel = computed(() => {
    const kept = new Set(
        [...(data.value?.annotations ?? []), ...(data.value?.unlocated ?? [])]
            .filter((entry) => entry.match)
            .map((entry) => entry.analysis),
    ).size;
    return interpolate(
        $ngettext("See %{n} analysis", "See %{n} analyses", kept),
        { n: kept },
        true,
    );
});
/** The line under the page: document, page label, position among the pages. */
const folioCaption = computed(() => {
    const canvas = currentCanvas.value;
    if (!data.value || !canvas) return "";
    const position = interpolate(
        $gettext("page %{n} / %{total}"),
        {
            n: canvases.value.indexOf(canvas) + 1,
            total: canvases.value.length,
        },
        true,
    );
    return [data.value.name.value, canvas.label, position].join(" · ");
});
/** « Results · n documents » when the results left are known, « Results » when not, « Explorer home » from the home. */
const resultsLabel = computed(() => {
    const shown = resultsMemo.value;
    if (!shown) return $gettext("Results");
    const text =
        shown.grain === "analyses"
            ? $ngettext(
                  "Results · %{n} analysis",
                  "Results · %{n} analyses",
                  shown.total,
              )
            : $ngettext(
                  "Results · %{n} document",
                  "Results · %{n} documents",
                  shown.total,
              );
    return interpolate(text, { n: shown.total }, true);
});
/** Where the back link leads: Compare while that view is available, else the Corpus screen `backToCompare` falls back to. */
const backTarget = computed<DocumentOrigin>(() => {
    if (store.documentOrigin !== "compare" || isViewAvailable("compare"))
        return store.documentOrigin;
    return hasActiveFilters(store.filters) ? "results" : "home";
});
const backLabel = computed(() => {
    if (backTarget.value === "compare") return $gettext("Back to Compare");
    return backTarget.value === "results"
        ? resultsLabel.value
        : $gettext("Data Lab home");
});
const drawerVisible = computed({
    get: () => narrow.value && cardOpen.value,
    set: (visible: boolean) => {
        if (!visible) void closeCard();
    },
});

provide(CURTAIN_KEY, curtain);
provide(FOLIO_ZONES_KEY, zones);
provide(
    FOLIO_CANVAS_KEY,
    computed(() => currentCanvas.value?.id ?? null),
);

useScreenHeading(
    () =>
        heading.value ??
        (isUnavailable.value ? backPill.value?.element ?? null : null),
);

/**
 * An analysis or identified material opened elsewhere (S1, a card link)
 * brings its page with it, when the focus changes or when the payload first
 * arrives for a focus; a reload never moves the page. The page stays when the
 * focus has a zone on it; otherwise an analysis goes to the page of its first
 * zone.
 */
watch(
    () => store.focus,
    (focus) => {
        pageToFollow = focus !== null;
        followFocus();
    },
);
watch([() => currentCanvas.value?.id, focusedAnalysis], () => {
    captureSaved.value = false;
});
watch([() => currentCanvas.value?.id, folioView, () => store.focus], () => {
    preview.value = null;
});
watch(overlays, (laid) => {
    if (
        adjusting.value &&
        !laid.some((entry) => entry.key === adjusting.value)
    ) {
        adjusting.value = null;
    }
});
watch(data, () => {
    if (pageToFollow) followFocus();
});

/**
 * A document opened with active filters and no page named opens on the first
 * page with an analysis they keep, once their match has arrived; later filter
 * changes do not move the page.
 */
watch(data, (current) => {
    if (!current || landedOn === current.id) return;
    if (filtered.value && currentMatch.value === null) return;
    landedOn = current.id;
    if (store.document?.canvas || store.focus !== null || !filtered.value)
        return;
    const first = firstMatchingPage(current.canvases, perPage.value);
    if (first) store.setCanvas(first);
});

/** The preview of a focused analysis (Plotly for a spectrum) loads alongside its payload. */
watch(
    () => {
        const id = focusedAnalysis.value;
        const current = data.value;
        if (id === null || current === null) return null;
        return (
            [...current.annotations, ...current.unlocated].find(
                (entry) => entry.analysis === id,
            )?.dataKind ?? null
        );
    },
    (kind) => {
        if (kind !== null) warmViewer(kind);
    },
    { immediate: true },
);

/**
 * Keeps the address of the history entry a card was opened over (the one
 * current when the focus goes from none to some, before the URL records it)
 * and the list entry that opened it, if one did.
 */
watch(
    () => store.focus,
    (next, previous) => {
        if (next === null) {
            openedOver = null;
        } else if (previous === null) {
            openedOver = window.location.search;
            openedFrom =
                window.document.activeElement?.closest<HTMLElement>(
                    "[data-focus]",
                )?.dataset.focus ?? null;
        }
    },
    { flush: "sync" },
);

/**
 * On a wide screen, the heading of a newly focused card takes the keyboard
 * focus when the control that opened it is gone (the list of the page, a card
 * of the other kind). In the drawer, the drawer places the focus.
 */
watch(
    () => store.focus,
    (focus) => {
        if (!focus || narrow.value) return;
        const active = window.document.activeElement;
        if (!active || active === window.document.body)
            card.value?.focusHeading();
        window.document
            .getElementById(CARD_HEADING_ID)
            ?.scrollIntoView?.({ block: "nearest" });
    },
    { flush: "post" },
);

function followFocus(): void {
    const focus = store.focus;
    const current = data.value;
    if (!focus || !current) return;
    pageToFollow = false;
    const zoned =
        focus.kind === "sample" ? current.samples : current.characterizations;
    const pages =
        focus.kind === "analysis"
            ? current.annotations
                  .filter((entry) => entry.analysis === focus.id)
                  .map((entry) => entry.canvas)
            : focus.kind === "component"
              ? (
                    current.components.find((entry) => entry.id === focus.id)
                        ?.zones ?? []
                ).flatMap((zone) => current.canvases[zone.canvas]?.id ?? [])
              : [
                    zoned.find((entry) => entry.id === focus.id)?.zone?.canvas,
                ].filter((canvas): canvas is string => Boolean(canvas));
    const here = currentCanvas.value?.id;
    if (pages.length > 0 && !pages.some((canvas) => canvas === here)) {
        store.setCanvas(pages[0]);
    }
}

/** Reloads what failed: the document, its match, or both. */
function retry(): void {
    if (hasFailed(payload.status.value)) payload.retry();
    if (hasFailed(match.status.value)) match.retry();
}

function laidLayer(key: string): FolioOverlay | undefined {
    return overlays.value.find((entry) => entry.key === key);
}

function onLayerAdjust(key: string, on: boolean): void {
    adjusting.value = on ? key : null;
}

/**
 * Turns the layer a quarter about the centre of the box it lies in (the
 * registered one, else the zone's), once the image server has shown it can
 * serve the turned image; otherwise the layer stays as it was.
 */
async function onLayerTurn(key: string, by: 1 | -1): Promise<void> {
    if (turning.value) return;
    const layer = laidLayer(key);
    const canvas = currentCanvas.value?.id;
    if (!layer || !canvas || !layer.canTurn) return;
    const turned = turn(boxOfBounds(layer.bounds), layer.quarter, by);
    if (turned.quarter !== 0 && layer.image) {
        turning.value = true;
        let ok: boolean;
        try {
            ok = await probeTurn(layer.image, turned.quarter);
        } finally {
            turning.value = false;
        }
        const now = laidLayer(key);
        if (
            !mounted ||
            !now ||
            now.analysis !== layer.analysis ||
            now.quarter !== layer.quarter ||
            !sameBounds(now.bounds, layer.bounds) ||
            currentCanvas.value?.id !== canvas
        ) {
            return;
        }
        if (!ok) {
            announce($gettext("This image server cannot turn this layer."));
            return;
        }
    }
    registration.setPlace(layer.analysis, canvas, turned.box, turned.quarter);
}

function sameBounds(a: FolioOverlay["bounds"], b: FolioOverlay["bounds"]) {
    return a.every((corner, index) => {
        const other = b[index];
        return corner[0] === other[0] && corner[1] === other[1];
    });
}

/** Keeps the box the reader gave the layer, with the turn it has. */
function onLayerPlace(key: string, box: Box): void {
    const layer = laidLayer(key);
    const canvas = currentCanvas.value?.id;
    if (!layer || !canvas) return;
    registration.setPlace(layer.analysis, canvas, box, layer.quarter);
}

function onLayerOpacity(key: string, value: number): void {
    const layer = laidLayer(key);
    const setting = store.overlays[key];
    if (!layer || !setting) return;
    store.setOverlay(key, { ...setting, opacity: value });
}

function onLayerCurtain(key: string, on: boolean): void {
    curtain.value = on ? key : null;
}

function onLayerCapture(key: string): void {
    capturing.value = key;
    captureSaved.value = false;
}

/**
 * Keeps the capture under the analysis and the page it was taken for; one that
 * finished after the page changed or the layer went is dropped, and says so.
 */
function onCaptured(
    key: string,
    capture: {
        url: string;
        width: number;
        height: number;
        frame?: Frame;
    },
    origin: { analysis: string; canvas: string },
): void {
    capturing.value = null;
    if (
        !laidLayer(key) ||
        currentCanvas.value?.id !== origin.canvas ||
        focusedAnalysis.value !== origin.analysis
    ) {
        announce($gettext("Capture dropped: the page changed."));
        return;
    }
    registration.setCapture(origin.analysis, {
        ...capture,
        canvas: origin.canvas,
        at: Date.now(),
    });
    captureSaved.value = true;
    announce($gettext("Capture saved in this browser."));
}

function onCaptureFailed(_key: string, reason: CaptureFailure): void {
    capturing.value = null;
    announce(
        reason === "off-page"
            ? $gettext(
                  "The layer is entirely off the page: nothing to capture.",
              )
            : reason === "no-page"
              ? $gettext("The page is not loaded yet: try again in a moment.")
              : $gettext(
                    "The capture could not be taken: the image server did not answer.",
                ),
    );
}

/** Shows the capture in Compare, which lists only the Selection's analyses: adds the analysis when it is not held. */
function seeCaptureInCompare(): void {
    const id = focusedAnalysis.value;
    const name = id === null ? undefined : analysisNames.value.get(id);
    if (id !== null && !selection.isHeld(analysisKey(id))) {
        selection.toggle(
            analysisKey(id),
            name ? { title: name, kind: $gettext("analysis") } : undefined,
        );
    }
    store.setView("compare");
}

/** Whether Compare can show the capture: its analysis is in the Selection or fits in it. */
const compareReachable = computed(
    () =>
        focusedAnalysis.value !== null &&
        (selection.isHeld(analysisKey(focusedAnalysis.value)) ||
            store.basketFree > 0),
);

function onLayerReset(key: string): void {
    const layer = laidLayer(key);
    if (layer) registration.reset(layer.analysis);
}

function onSelect(focus: Focus): void {
    store.focusOn(focus);
}

/**
 * Clears the focus and gives the keyboard focus back to what opened the card:
 * the list entry, else the marker of the analysis or sample the card showed,
 * or the tag of the identified material; the document name takes it when
 * none is there (an analysis without a zone on this page). The page does not scroll to it.
 * When the card was opened over an entry that is this screen without a card,
 * the history steps back to it, so Back does not show the same screen twice.
 */
async function closeCard(): Promise<void> {
    const returnTo =
        focusedAnalysis.value ??
        (openSample.value ? `sample:${openSample.value.id}` : null) ??
        (openCharacterization.value
            ? `material:${openCharacterization.value.id}`
            : null);
    const entry = openedFrom;
    openedFrom = null;
    const goBack = openedOver !== null && openedOver === addressWithoutCard();
    store.focusOn(null);
    await nextTick();
    if (goBack) window.history.back();
    const item = [
        ...(side.value?.querySelectorAll<HTMLElement>("[data-focus]") ?? []),
    ].find((element) => element.dataset.focus === entry);
    if (item) {
        item.focus({ preventScroll: true });
        item.scrollIntoView?.({ block: "nearest" });
        return;
    }
    if (returnTo) folio.value?.focusTarget(returnTo);
    const active = window.document.activeElement;
    if (!active || active === window.document.body)
        heading.value?.focus({ preventScroll: true });
}

/** Escape closes an open card on a wide screen (the drawer closes itself). */
function onWorkspaceKeydown(event: KeyboardEvent): void {
    if (event.key !== "Escape" || !cardOpen.value || narrow.value) return;
    event.preventDefault();
    void closeCard();
}

function skipToPage(): void {
    folio.value?.focusCurrent();
}

function skipToFilters(): void {
    rail.value?.focusFilters();
}

function skipToCard(): void {
    side.value?.querySelector<HTMLElement>("h3[tabindex='-1']")?.focus();
}

/** The address of this screen with no card open. */
function addressWithoutCard(): string {
    return searchOf(toQuery({ ...snapshotOf(store), focus: null }));
}

function onFacetChange(key: FacetKey, ids: string[]): void {
    store.setFacet(key, ids);
}

function onFolioView(view: FolioView): void {
    store.setFolioView(view);
}

function selectCanvas(canvasId: string): void {
    store.setCanvas(canvasId);
}

function back(): void {
    if (store.documentOrigin === "compare") {
        store.backToCompare();
        return;
    }
    store.setCorpusScreen(store.documentOrigin);
}

function goHome(): void {
    store.setCorpusScreen("home");
}
</script>

<template>
    <div class="corpus-document">
        <nav
            v-if="data"
            class="skip-links"
            :aria-label="$gettext('Skip links')"
        >
            <button
                type="button"
                class="skip"
                @click="skipToPage"
            >
                <span>{{ $gettext("Go to the page") }}</span>
            </button>
            <button
                type="button"
                class="skip"
                @click="skipToFilters"
            >
                <span>{{ $gettext("Go to the filters") }}</span>
            </button>
            <button
                type="button"
                class="skip"
                @click="skipToCard"
            >
                <span>{{ $gettext("Go to the card") }}</span>
            </button>
        </nav>
        <BusyStatus
            :busy="busy"
            :first="data === null"
        />
        <Teleport
            :to="`#${INTRO_BAR_ID}`"
            :disabled="!hasIntroBar"
        >
            <ReturnPill
                ref="back-pill"
                :label="backLabel"
                @click="back"
            />
        </Teleport>
        <UnavailableState
            v-if="isUnavailable"
            :status="payload.status.value === 'error' ? 'error' : 'unavailable'"
            :hide-home="store.documentOrigin !== 'results'"
            @retry="retry"
            @home="goHome"
        />
        <div
            v-else-if="!data"
            class="document-skeleton"
            aria-hidden="true"
        >
            <span class="ms-skeleton title"></span>
            <span class="ms-skeleton meta"></span>
            <div class="columns">
                <span class="ms-skeleton rail-block"></span>
                <span class="ms-skeleton folio-block"></span>
                <span class="ms-skeleton side-block"></span>
            </div>
        </div>
        <template v-else>
            <header class="document-bar">
                <h2
                    ref="heading"
                    class="name"
                    tabindex="-1"
                    :lang="data.name.lang"
                >
                    <span>{{ data.name.value }}</span>
                </h2>
                <p
                    v-if="data.holding"
                    class="holding"
                    :lang="data.holding.lang"
                >
                    <span>{{ data.holding.value }}</span>
                </p>
                <p
                    v-if="manifestSourceHref"
                    class="manifest-source"
                >
                    <a
                        rel="noopener"
                        target="_blank"
                        :href="manifestSourceHref"
                    >
                        <span>{{ $gettext("Source IIIF manifest") }}</span>
                        <span class="visually-hidden">
                            {{ $gettext("(new tab)") }}
                        </span>
                        <span aria-hidden="true">↗</span>
                    </a>
                </p>
                <p class="chips">
                    <span class="chip counts">{{ counts }}</span>
                    <span
                        v-if="production"
                        class="chip production"
                        >{{ production }}</span
                    >
                    <span
                        v-if="currentCanvas"
                        class="chip page"
                        >{{ currentCanvas.label }}</span
                    >
                </p>
            </header>
            <DraftBanner :count="data.unpublishedCount" />
            <UnavailableState
                v-if="failed"
                :status="failedStatus"
                :hide-home="true"
                @retry="retry"
            />
            <div
                class="workspace"
                :aria-busy="busy ? 'true' : 'false'"
                @keydown="onWorkspaceKeydown"
            >
                <RailPanel
                    ref="rail"
                    class="rail"
                    :title="$gettext('Filters of this document')"
                    :show-label="showLabel"
                >
                    <FacetRail
                        :facets="currentMatch?.facets ?? []"
                        :selected="selectedFacets(store.filters)"
                        :count-hint="$gettext('%{n} in this document')"
                        :term-count-hint="
                            $gettext(
                                '%{n} in this document, with this term or a narrower one',
                            )
                        "
                        :facet-query="facetQuery"
                        :document-group="false"
                        @change="onFacetChange"
                    />
                    <p
                        v-if="store.activeFilterCount > 0"
                        class="rail-foot"
                    >
                        <button
                            type="button"
                            class="clear"
                            @click="store.clearFilters()"
                        >
                            <span>{{ $gettext("Clear") }}</span>
                        </button>
                    </p>
                </RailPanel>
                <section
                    class="stage"
                    :aria-label="$gettext('Page')"
                >
                    <div class="stage-head">
                        <FolioViewSwitch
                            :view="folioView"
                            :available="availableViews"
                            @change="onFolioView"
                        />
                        <OutsideFiltersToggle
                            v-if="outsideSwitchShown"
                            :shown="store.showOutside"
                            :hidden-count="excludedCount"
                            :hidden-materials="excludedMaterialsCount"
                            @change="store.setShowOutside"
                        />
                        <p
                            class="page-count"
                            aria-live="polite"
                        >
                            <span>{{ pageCount }}</span>
                        </p>
                    </div>
                    <div class="viewer">
                        <FolioMap
                            ref="folio"
                            :canvas="currentCanvas"
                            :annotations="shownAnnotations"
                            :characterizations="pageCharacterizations"
                            :styles="styles"
                            :focus="store.focus"
                            :slots="slots"
                            :lit="lit"
                            :dimmed-materials="dimmedMaterials"
                            :layers="store.layers"
                            :view="folioView"
                            :samples="pageSamples"
                            :components="pageComponents"
                            :overlays="overlays"
                            :curtain="curtain"
                            :adjusting="adjusting"
                            :capturing="capturing"
                            :turning="turning"
                            :caption="folioCaption"
                            :preview="preview"
                            stage="soft"
                            @select="onSelect"
                            @preview="preview = $event"
                            @live-unit="liveReport = $event"
                            @layer-adjust="onLayerAdjust"
                            @layer-turn="onLayerTurn"
                            @layer-place="onLayerPlace"
                            @layer-opacity="onLayerOpacity"
                            @layer-curtain="onLayerCurtain"
                            @layer-capture="onLayerCapture"
                            @captured="onCaptured"
                            @capture-failed="onCaptureFailed"
                            @layer-reset="onLayerReset"
                        />
                        <FolioLegend
                            class="legend"
                            :entries="pageLegend"
                        />
                    </div>
                    <p
                        v-if="captureSaved"
                        class="capture-status"
                    >
                        {{ $gettext("Capture saved in this browser.") }}
                        <button
                            v-if="compareReachable"
                            type="button"
                            class="capture-compare"
                            @click="seeCaptureInCompare"
                        >
                            {{ $gettext("See it in Compare") }}
                        </button>
                        <template v-else>
                            {{
                                $gettext(
                                    "Add the analysis to the Selection to see the capture in Compare.",
                                )
                            }}
                        </template>
                    </p>
                    <CanvasStrip
                        :canvases="canvases"
                        :current="currentCanvas?.id ?? null"
                        :counts="perPage"
                        :filtered="filtered"
                        @select="selectCanvas"
                    />
                </section>
                <aside
                    ref="side"
                    class="side"
                    :aria-label="$gettext('Details')"
                >
                    <AnalysisCard
                        v-if="!narrow && focusedAnalysis !== null"
                        ref="card"
                        :handle="analysis"
                        :analysis-id="focusedAnalysis"
                        :heading-id="CARD_HEADING_ID"
                        :feature="focusedFeature"
                        @close="closeCard"
                    />
                    <CharacterizationCard
                        v-else-if="!narrow && openCharacterization"
                        ref="card"
                        :summary="openCharacterization"
                        :scale="certaintyScale"
                        :analysis-styles="analysisStyles"
                        :components="openCharacterizationComponents"
                        :heading-id="CARD_HEADING_ID"
                        @close="closeCard"
                    />
                    <SampleCard
                        v-else-if="!narrow && openSample"
                        ref="card"
                        :sample="openSample"
                        :analysis-names="analysisNames"
                        :heading-id="CARD_HEADING_ID"
                        @close="closeCard"
                    />
                    <ComponentCard
                        v-else-if="!narrow && openComponent"
                        ref="card"
                        :component="openComponent"
                        :analyses="openComponentAnalyses"
                        :materials="openComponentMaterials"
                        :heading-id="CARD_HEADING_ID"
                        @close="closeCard"
                    />
                    <OnThisPage
                        v-else
                        :annotations="shownAnnotations"
                        :unlocated="shownUnlocated"
                        :hidden-count="hiddenCount"
                        :characterizations="listedCharacterizations"
                        :samples="listedSamples"
                        :components="listedComponents"
                        :styles="styles"
                        :view="folioView"
                        :page-label="currentCanvas?.label ?? ''"
                        :document-name="data.name.value"
                        :preview="preview"
                        @select="onSelect"
                        @preview="preview = $event"
                    />
                </aside>
            </div>
            <Drawer
                v-model:visible="drawerVisible"
                class="explorer-card-drawer"
                :position="phone ? 'bottom' : 'right'"
                :header="$gettext('Details')"
                :pt="{
                    root: {
                        role: 'dialog',
                        'aria-labelledby': CARD_HEADING_ID,
                    },
                }"
            >
                <AnalysisCard
                    v-if="focusedAnalysis !== null"
                    :handle="analysis"
                    :analysis-id="focusedAnalysis"
                    :heading-id="CARD_HEADING_ID"
                    :closable="false"
                    :feature="focusedFeature"
                    @close="closeCard"
                />
                <CharacterizationCard
                    v-else-if="openCharacterization"
                    :summary="openCharacterization"
                    :scale="certaintyScale"
                    :analysis-styles="analysisStyles"
                    :components="openCharacterizationComponents"
                    :heading-id="CARD_HEADING_ID"
                    :closable="false"
                    @close="closeCard"
                />
                <SampleCard
                    v-else-if="openSample"
                    :sample="openSample"
                    :analysis-names="analysisNames"
                    :heading-id="CARD_HEADING_ID"
                    :closable="false"
                    @close="closeCard"
                />
                <ComponentCard
                    v-else-if="openComponent"
                    :component="openComponent"
                    :analyses="openComponentAnalyses"
                    :materials="openComponentMaterials"
                    :heading-id="CARD_HEADING_ID"
                    :closable="false"
                    @close="closeCard"
                />
            </Drawer>
        </template>
    </div>
</template>

<style scoped>
.corpus-document {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 0.75rem;
    padding-block: 0.5rem 2rem;
}

.corpus-document .skip-links {
    position: absolute;
    display: flex;
    gap: 0.5rem;
}

.corpus-document .skip {
    position: absolute;
    inline-size: 0.0625rem;
    block-size: 0.0625rem;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
}

.corpus-document .skip:focus {
    position: fixed;
    inset-block-start: var(--explorer-top);
    inset-inline-start: 1rem;
    z-index: 1100;
    inline-size: auto;
    block-size: auto;
    padding: 0.5rem 1rem;
    overflow: visible;
    clip-path: none;
    border: 0.125rem solid var(--blue-text);
    border-radius: 0.375rem;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    font-weight: 600;
}

.corpus-document .document-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 0.25rem 0.75rem;
}

.corpus-document .document-bar .name {
    font-family: var(--font-display);
    font-size: 1.5rem;
    font-weight: 500;
    line-height: 1.2;
}

.corpus-document .document-bar .holding {
    color: var(--ink-muted);
}

.corpus-document .document-bar .manifest-source {
    font-size: 0.875rem;
}

.corpus-document .document-bar .manifest-source .visually-hidden {
    position: absolute;
    inline-size: 0.0625rem;
    block-size: 0.0625rem;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
}

.corpus-document .document-bar .chips {
    display: flex;
    flex-wrap: wrap;
    gap: 0.375rem;
}

.corpus-document .document-bar .chip {
    padding: 0.0625rem 0.5rem;
    border: 0.0625rem solid var(--border-hover);
    border-radius: 0.375rem;
    color: var(--ink-muted);
    font-family: var(--font-mono);
    font-size: 0.6875rem;
}

.corpus-document .document-skeleton {
    display: grid;
    gap: 0.75rem;
}

.corpus-document .document-skeleton .title {
    inline-size: min(28rem, 70%);
    block-size: 1.75rem;
}

.corpus-document .document-skeleton .meta {
    inline-size: min(18rem, 50%);
    block-size: 1rem;
}

.corpus-document .document-skeleton .columns {
    display: grid;
    grid-template-columns:
        var(--explorer-rail-track-staged, var(--explorer-rail))
        minmax(0, 1fr) var(--explorer-side);
    gap: 1rem;
}

.corpus-document .document-skeleton .rail-block,
.corpus-document .document-skeleton .side-block {
    block-size: 24rem;
}

.corpus-document .document-skeleton .folio-block {
    block-size: 36rem;
}

.corpus-document .workspace {
    display: grid;
    grid-template-columns:
        var(--explorer-rail-track-staged, var(--explorer-rail))
        minmax(0, 1fr) var(--explorer-side);
    grid-template-areas: "rail stage side";
    gap: 1rem;
    align-items: start;
}

.corpus-document .rail {
    grid-area: rail;
}

.corpus-document .stage,
.corpus-document .side {
    position: sticky;
    inset-block-start: var(--explorer-top);
    max-block-size: calc(100dvh - var(--explorer-top) - 1rem);
    min-inline-size: 0;
    scroll-margin-block-start: var(--explorer-top);
    border: 0.0625rem solid var(--border);
    border-radius: var(--explorer-radius);
    background: var(--surface);
}

.corpus-document .stage {
    grid-area: stage;
    display: grid;
    grid-template-rows: auto minmax(0, 1fr) auto;
    gap: 0.5rem;
    block-size: calc(100dvh - var(--explorer-top) - 1rem);
    min-block-size: 30rem;
    padding: 0.5rem;
}

.corpus-document .stage-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.25rem 1rem;
}

.corpus-document .stage-head .page-count {
    color: var(--ink-muted);
    font-family: var(--font-mono);
    font-size: 0.75rem;
}

.corpus-document .capture-status {
    margin: 0;
    padding: 0.25rem 0.75rem;
    font-size: var(--p-text-sm-font-size, 0.875rem);
}

.corpus-document .capture-compare {
    padding: 0;
    border: 0;
    background: none;
    color: inherit;
    font: inherit;
    text-decoration: underline;
    cursor: pointer;
}

.corpus-document .viewer {
    position: relative;
    display: grid;
    min-block-size: 0;
}

.corpus-document .viewer .legend {
    position: absolute;
    inset-block-start: 0.75rem;
    inset-inline-start: 0.75rem;
    z-index: 1000;
    max-inline-size: calc(100% - 5rem);
}

.corpus-document .side {
    grid-area: side;
    display: grid;
    align-content: start;
    gap: 1.25rem;
    padding: 1rem;
    overflow-y: auto;
    overscroll-behavior: contain;
}

.corpus-document .rail-foot {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem 1rem;
    padding-block-start: 0.75rem;
    border-block-start: 0.0625rem solid var(--border);
    color: var(--ink-muted);
    font-size: 0.8125rem;
}

.corpus-document .rail-foot .clear {
    min-block-size: var(--explorer-target);
    padding-inline: 0.75rem;
    border: 0.0625rem solid var(--border-hover);
    border-radius: 999rem;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    cursor: pointer;
}

.corpus-document button:focus-visible,
.corpus-document .name:focus-visible {
    outline: 0.125rem solid var(--blue-text);
    outline-offset: 0.125rem;
}

@media (max-width: 80rem) {
    .corpus-document .workspace,
    .corpus-document .document-skeleton .columns {
        grid-template-columns: minmax(0, 1fr) var(--explorer-side);
        grid-template-areas:
            "rail rail"
            "stage side";
    }

    .corpus-document .document-skeleton .rail-block {
        display: none;
    }
}

@media (max-width: 48rem) {
    .corpus-document .workspace,
    .corpus-document .document-skeleton .columns {
        grid-template-columns: minmax(0, 1fr);
        grid-template-areas:
            "rail"
            "stage"
            "side";
    }

    .corpus-document .stage,
    .corpus-document .side {
        position: static;
        max-block-size: none;
    }

    .corpus-document .stage {
        block-size: min(75dvh, 40rem);
        min-block-size: 22rem;
    }

    .corpus-document .document-skeleton .side-block {
        display: none;
    }
}
</style>
