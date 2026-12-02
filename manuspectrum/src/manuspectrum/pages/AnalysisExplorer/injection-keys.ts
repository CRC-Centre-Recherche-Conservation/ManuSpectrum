import type { InjectionKey, Ref } from "vue";

import type {
    Label,
    SynthesisResponse,
} from "@/manuspectrum/pages/AnalysisExplorer/api/types.ts";
import type { LinkedSelection } from "@/manuspectrum/pages/AnalysisExplorer/composables/useLinkedSelection.ts";
import type { RailWidth } from "@/manuspectrum/pages/AnalysisExplorer/composables/useRailWidth.ts";
import type { SelectionItems } from "@/manuspectrum/pages/AnalysisExplorer/composables/useSelectionItems.ts";
import type { WindowActionsHost } from "@/manuspectrum/pages/AnalysisExplorer/composables/useWindowActions.ts";
import type { TableFrame } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/table-frame.ts";

/** The last results shown (S1) and where the reader left them, to come back to them as they were. */
export interface ResultsMemo {
    /** The search query string of the page shown. */
    query: string;
    /** The filters it was reached with (query string at page 1), and its page. */
    filterKey: string;
    page: number;
    /** Number of results and grain of the page shown, for the way back from a document. */
    total: number;
    grain: "documents" | "analyses";
    /** Window scroll and id of the result opened, recorded when one is opened. */
    scroll: number;
    opened: string | null;
}

/** Labels of facet values seen in search payloads, keyed `${facetKey}:${valueId}`; filled by S1 and S0. */
export const FACET_LABELS_KEY: InjectionKey<Ref<Map<string, Label>>> =
    Symbol("facet-labels");

/** The facet values seen with a narrower term in their facet (`FacetValue.narrower`), keyed as `FACET_LABELS_KEY`; filled with it. */
export const FACET_NARROWER_KEY: InjectionKey<Ref<Set<string>>> =
    Symbol("facet-narrower");

/** Number of documents of the whole corpus, or null while it is unknown; provided by the shell from the home payload. */
export const CORPUS_COUNT_KEY: InjectionKey<Ref<number | null>> =
    Symbol("corpus-count");

/** Set when the heading of the screen or view shown next should take the focus; cleared by the heading that takes it. */
export const SCREEN_FOCUS_KEY: InjectionKey<Ref<boolean>> =
    Symbol("screen-focus");

/** Name of the document the document screen shows, or null while it is unknown; written by that screen, read by the shell for the page title. */
export const DOCUMENT_NAME_KEY: InjectionKey<Ref<string | null>> =
    Symbol("document-name");

/** Key of the imaging overlay under the curtain (`overlayKey`), or null; provided by the document screen. */
export const CURTAIN_KEY: InjectionKey<Ref<string | null>> = Symbol("curtain");

/** Analyses that have a rectangle or polygon on the page shown: an imaging layer can be laid only there. */
export const FOLIO_ZONES_KEY: InjectionKey<Ref<ReadonlySet<string>>> =
    Symbol("folio-zones");

/** Id of the canvas the document folio shows, or null before it shows one; provided by the document screen. */
export const FOLIO_CANVAS_KEY: InjectionKey<Readonly<Ref<string | null>>> =
    Symbol("folio-canvas");

/** A folio asked of the folio image tools of Compare; `count` grows with each request, so the same folio asked again is a new one. */
export interface FolioRequest {
    canvas: string;
    count: number;
}

/** Where the folio image tools of Compare take the folio asked of them. */
export interface FolioRequests {
    asked: Readonly<Ref<FolioRequest | null>>;
    /** Asks every folio image tool to show `canvas`, named `label` in the announcement. */
    show: (canvas: string, label: string) => void;
}

export const FOLIO_REQUEST_KEY: InjectionKey<FolioRequests> =
    Symbol("folio-request");

/** Speaks a message through the shell's polite live region. */
export const ANNOUNCE_KEY: InjectionKey<(message: string) => void> =
    Symbol("announce");

/** The last results shown; provided by the shell, read back by S1 and by the way back from S2. */
export const RESULTS_MEMO_KEY: InjectionKey<Ref<ResultsMemo | null>> =
    Symbol("results-memo");

/** What a card knew of an item it added to the Selection, shown until the item is read. */
export interface SelectionHint {
    title: Label;
    /** The kind of item, translated (« spectrum », « map layer »…). */
    kind: string;
    /** A part of the title's item, such as a map layer's label. */
    detail?: string;
}

/** Hints of the items added to the Selection, by key; provided by the shell. */
export const SELECTION_HINTS_KEY: InjectionKey<
    Ref<Map<string, SelectionHint>>
> = Symbol("selection-hints");

/** Whether the « Cite » block of the Analysis card is unfolded; kept by the shell for the tab (memory only), provided by the shell. */
export const CITE_OPEN_KEY: InjectionKey<Ref<boolean>> = Symbol("cite-open");

/** Address of the Mirador viewer the IIIF products open in (`EXPLORER_MIRADOR_URL`); empty: no viewer. */
export const MIRADOR_URL_KEY: InjectionKey<string> = Symbol("mirador-url");

/** Counts, debounced, the size changes of the Compare grid and its windows; a window redraws what depends on its size (Plotly resize) when it changes. */
export const WINDOW_RESIZE_KEY: InjectionKey<Readonly<Ref<number>>> =
    Symbol("window-resize");

/** The one reading of the Selection's items, shared by the Selection panel and the Compare view; created on first call. Provided by the shell. */
export const SELECTION_ITEMS_KEY: InjectionKey<() => SelectionItems> =
    Symbol("selection-items");

/** The linked selection of the Compare view shown (`useLinkedSelection`); provided by the Compare view. */
export const LINKED_SELECTION_KEY: InjectionKey<LinkedSelection> =
    Symbol("linked-selection");

/** Where the body of a Compare window declares its actions, shown in the window's header (`useWindowActions`); provided by the window. */
export const WINDOW_ACTIONS_KEY: InjectionKey<WindowActionsHost> =
    Symbol("window-actions");

/** How the Compare window holding a body is framed (its preset size, enlarged or not); provided by the window. */
export const WINDOW_FRAME_KEY: InjectionKey<Readonly<Ref<TableFrame>>> =
    Symbol("window-frame");

/** The synthesis of the Selection shown in the Compare view, null while it is read or after a failure; provided by the Compare view. */
export const SYNTHESIS_KEY: InjectionKey<
    Readonly<Ref<SynthesisResponse | null>>
> = Symbol("synthesis");

/** Opens the Selection drawer; provided by the shell, whose drawer holds the state. */
export interface SelectionDrawerHandle {
    open: () => void;
}

export const SELECTION_DRAWER_KEY: InjectionKey<SelectionDrawerHandle> =
    Symbol("selection-drawer");

/** The width mode of the filter column (`useRailWidth`), shared by the Corpus, document and Map rails; provided by the shell. */
export const RAIL_WIDTH_KEY: InjectionKey<RailWidth> = Symbol("rail-width");
