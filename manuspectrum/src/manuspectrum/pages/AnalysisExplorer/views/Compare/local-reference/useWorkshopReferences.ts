import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import { useGettext } from "vue3-gettext";

import {
    MAX_REFERENCES,
    useLocalReferences,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/references.ts";
import {
    extent,
    treat,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";

import type { XyView } from "utils/xy-views";
import type {
    ReadSeries,
    Reading,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/read.ts";
import type { DrawnReference } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/reference-figure.ts";
import type { Extent } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";

interface SelectionCurve {
    x: number[];
    rawY: number[];
    xRange: Extent | null;
}

interface Options {
    windowId: () => string;
    view: () => XyView;
    curves: () => readonly SelectionCurve[];
    announce: (message: string) => void;
    shown: () => boolean;
}

/** The file each reference was read from, kept in memory for « Reading… » and gone with the page. */
const filesById = new Map<string, File>();

/** The windows whose workshop is mounted, each with whether it is rendered now: the places a dropped file can be offered to. */
const mountedWindows = reactive(new Map<string, () => boolean>());
/** Files offered to a window and not yet taken by its workshop; memory only. */
const offered = reactive(new Map<string, File[]>());

/** The ids of the XY windows whose workshop is mounted and rendered (not inside a folded body), in no order. */
export function referenceTargets(): string[] {
    return [...mountedWindows].flatMap(([id, shown]) => (shown() ? [id] : []));
}

/** Hands `files` to the workshop of `windowId`, which queues them as if picked there. */
export function offerFiles(windowId: string, files: readonly File[]): void {
    if (files.length === 0) return;
    offered.set(windowId, [...(offered.get(windowId) ?? []), ...files]);
}

function merged(extents: readonly (Extent | null)[]): Extent | null {
    let min = Infinity;
    let max = -Infinity;
    let count = 0;
    for (const found of extents) {
        if (!found) continue;
        min = Math.min(min, found.min);
        max = Math.max(max, found.max);
        count += found.count;
    }
    return count === 0 ? null : { min, max, count };
}

/**
 * What a XY window does with its local references: the ones it draws (the
 * window's view applied), the queue of files waiting to be read, the panel's
 * subject and the announcements. Several files, from the picker or a drop,
 * wait in a queue (files can also be offered from outside, `offerFiles`): the panel opens for the first, the next after Add or
 * Cancel; files beyond the places left are refused with an announcement.
 */
export function useWorkshopReferences(options: Options) {
    const { $gettext, interpolate } = useGettext();
    const store = useLocalReferences(options.windowId);
    const queue = ref<File[]>([]);
    const replacing = ref<string | null>(null);
    const panelKey = ref(0);

    const drawnReferences = computed<DrawnReference[]>(() =>
        store.references.value
            .filter((reference) => !reference.hidden)
            .map((reference) => ({
                number: reference.number,
                name: reference.name,
                x: reference.x,
                y: treat(reference.x, reference.y, options.view()),
                percent: reference.percent,
            })),
    );
    const floor = computed(() =>
        merged(drawnReferences.value.map((reference) => extent(reference.y))),
    );
    const full = computed(
        () => store.references.value.length >= MAX_REFERENCES,
    );
    const refusal = computed(() =>
        interpolate(
            $gettext("%{n} references per window at most"),
            { n: MAX_REFERENCES },
            true,
        ),
    );
    const addDisabledReason = computed(() =>
        full.value ? refusal.value : null,
    );
    const labels = computed(() => ({
        group: $gettext("Your references · local, outside ManuSpectrum"),
        hover: (number: number, name: string) => `R${number} · ${name}`,
    }));

    /** The panel's file: the head of the queue. */
    const file = computed(() => queue.value[0] ?? null);
    const windowX = computed(() =>
        merged(options.curves().map((curve) => curve.xRange)),
    );
    const windowYMax = computed(
        () =>
            merged(options.curves().map((curve) => extent(curve.rawY)))?.max ??
            null,
    );
    const numbers = computed(() => {
        const used = new Set(
            store.references.value.map((reference) => reference.number),
        );
        const free: number[] = [];
        for (let n = 1; free.length < MAX_REFERENCES; n += 1) {
            if (!used.has(n)) free.push(n);
        }
        return replacing.value === null
            ? free
            : [
                  store.references.value.find(
                      (reference) => reference.id === replacing.value,
                  )?.number ?? 1,
              ];
    });
    const free = computed(() =>
        replacing.value === null
            ? Math.max(0, MAX_REFERENCES - store.references.value.length)
            : 1,
    );
    const initial = computed(() =>
        replacing.value === null
            ? store.lastReading.value
            : store.references.value.find(
                  (reference) => reference.id === replacing.value,
              )?.reading ?? null,
    );

    function accept(files: readonly File[]): void {
        if (files.length === 0) return;
        const places = Math.max(
            0,
            MAX_REFERENCES - store.references.value.length - queue.value.length,
        );
        if (replacing.value !== null) return;
        queue.value = [...queue.value, ...files.slice(0, places)];
        if (files.length > places) options.announce(refusal.value);
    }

    watch(
        () => offered.get(options.windowId()),
        (files) => {
            if (!files) return;
            offered.delete(options.windowId());
            accept(files);
        },
        { immediate: true },
    );

    watch(
        () => options.windowId(),
        (id, previous) => {
            if (previous !== undefined) mountedWindows.delete(previous);
            mountedWindows.set(id, options.shown);
        },
        { immediate: true },
    );
    onBeforeUnmount(() => mountedWindows.delete(options.windowId()));

    function advance(): void {
        queue.value = queue.value.slice(1);
        replacing.value = null;
        panelKey.value += 1;
    }

    function onAdd(series: ReadSeries[], reading: Reading): void {
        const current = file.value;
        if (!current) return;
        if (replacing.value !== null) {
            const id = replacing.value;
            store.replace(id, series[0], reading);
            filesById.set(id, current);
            advance();
            return;
        }
        const { added } = store.add(series, current.name, reading);
        for (const reference of added) filesById.set(reference.id, current);
        if (added.length > 0) {
            options.announce(
                interpolate(
                    $gettext("%{names} added"),
                    { names: added.map((r) => `R${r.number}`).join(", ") },
                    true,
                ),
            );
        }
        advance();
    }

    function onCancel(): void {
        advance();
    }

    /** « Reading… »: the panel again on the file the reference came from. */
    function reopen(id: string): void {
        const source = filesById.get(id);
        if (!source) return;
        replacing.value = id;
        queue.value = [source, ...queue.value];
        panelKey.value += 1;
    }

    function remove(id: string): void {
        const reference = store.references.value.find((r) => r.id === id);
        store.remove(id);
        filesById.delete(id);
        if (reference) {
            options.announce(
                interpolate(
                    $gettext("R%{n} removed"),
                    { n: reference.number },
                    true,
                ),
            );
        }
    }

    const statusLine = computed(() => {
        const shown = drawnReferences.value;
        if (shown.length === 0) return null;
        const names = shown.map((r) => `R${r.number} · ${r.name}`).join(", ");
        const percent = shown
            .filter((r) => r.percent)
            .map((r) => `R${r.number}`);
        const line = interpolate(
            $gettext("Local references: %{names}, as supplied"),
            { names },
            true,
        );
        return percent.length === 0
            ? line
            : `${line} · ${percent.join(", ")}: ${$gettext("% → 0–1")}`;
    });
    const tableRows = computed(() =>
        store.references.value.map((reference) => ({
            id: reference.id,
            label: `R${reference.number} · ${reference.name}`,
            points: reference.x.length,
            x: extent(reference.x),
            y: extent(reference.y),
        })),
    );

    return {
        references: store.references,
        drawnReferences,
        floor,
        labels,
        addDisabledReason,
        file,
        panelKey,
        windowX,
        windowYMax,
        numbers,
        free,
        initial,
        statusLine,
        tableRows,
        accept,
        onAdd,
        onCancel,
        reopen,
        remove,
        rename: store.rename,
        toggle: store.toggle,
    };
}
