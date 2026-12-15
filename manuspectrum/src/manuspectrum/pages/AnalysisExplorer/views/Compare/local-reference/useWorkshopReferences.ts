import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useGettext } from "vue3-gettext";

import {
    MAX_REFERENCES,
    mountedWindows,
    offeredFiles,
    referenceFiles,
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

/** The ids of the XY windows whose workshop is mounted and rendered (not inside a folded body), in no order. */
export function referenceTargets(): string[] {
    return [...mountedWindows].flatMap(([id, shown]) => (shown() ? [id] : []));
}

/** Hands `files` to the workshop of `windowId`, which queues them as if picked there. */
export function offerFiles(windowId: string, files: readonly File[]): void {
    if (files.length === 0 || !referenceTargets().includes(windowId)) return;
    offeredFiles.set(windowId, [
        ...(offeredFiles.get(windowId) ?? []),
        ...files,
    ]);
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
 * `x`/`y` cut to the X extent `span`: the points inside, a point interpolated
 * where the line crosses an edge, and a gap (NaN) where a run outside is
 * skipped; no point is interpolated on an edge a point already sits on. A reference never widens the window's X axis, which autoranges on
 * every trace it draws.
 */
export function clipToExtent(
    x: readonly number[],
    y: readonly number[],
    span: Extent | null,
): { x: number[]; y: number[] } {
    if (!span) return { x: [...x], y: [...y] };
    const outX: number[] = [];
    const outY: number[] = [];
    const inside = (value: number) => value >= span.min && value <= span.max;
    const edge = (from: number, to: number) =>
        from < span.min || to < span.min ? span.min : span.max;
    let gap = false;
    for (let i = 0; i < x.length; i += 1) {
        if (!Number.isFinite(x[i]) || !Number.isFinite(y[i])) continue;
        const previous = i > 0 ? i - 1 : null;
        if (inside(x[i])) {
            if (previous !== null && !inside(x[previous])) {
                const at = edge(x[previous], x[i]);
                const t = (at - x[previous]) / (x[i] - x[previous]);
                if (gap && outX.length > 0) {
                    outX.push(Number.NaN);
                    outY.push(Number.NaN);
                }
                if (at !== x[i]) {
                    outX.push(at);
                    outY.push(y[previous] + t * (y[i] - y[previous]));
                }
            } else if (gap && outX.length > 0) {
                outX.push(Number.NaN);
                outY.push(Number.NaN);
            }
            gap = false;
            outX.push(x[i]);
            outY.push(y[i]);
        } else if (previous !== null && inside(x[previous])) {
            const at = edge(x[i], x[previous]);
            const t = (at - x[previous]) / (x[i] - x[previous]);
            if (at !== x[previous]) {
                outX.push(at);
                outY.push(y[previous] + t * (y[i] - y[previous]));
            }
            gap = true;
        } else if (
            previous !== null &&
            x[previous] < span.min !== x[i] < span.min &&
            x[previous] > span.max !== x[i] > span.max
        ) {
            const t0 = (span.min - x[previous]) / (x[i] - x[previous]);
            const t1 = (span.max - x[previous]) / (x[i] - x[previous]);
            const [first, second] = t0 < t1 ? [t0, t1] : [t1, t0];
            const from = x[previous] < x[i] ? span.min : span.max;
            const to = x[previous] < x[i] ? span.max : span.min;
            if (outX.length > 0) {
                outX.push(Number.NaN);
                outY.push(Number.NaN);
            }
            outX.push(from, to);
            outY.push(
                y[previous] + first * (y[i] - y[previous]),
                y[previous] + second * (y[i] - y[previous]),
            );
            gap = true;
        } else {
            gap = true;
        }
    }
    return { x: outX, y: outY };
}

/**
 * What a XY window does with its local references: the ones it draws (the
 * window's view applied), the queue of files waiting to be read, the panel's
 * subject and the announcements. Several files, from the picker or a drop,
 * wait in a queue (files can also be offered from outside, `offerFiles`): the panel opens for the first, the next after Add or
 * Cancel; files beyond the places left are refused with an announcement.
 */
export function useWorkshopReferences(options: Options) {
    const { $gettext, $ngettext, interpolate } = useGettext();
    const store = useLocalReferences(options.windowId);
    const queue = ref<File[]>([]);
    const replacing = ref<string | null>(null);
    const panelKey = ref(0);
    /** What the last refusal said, shown where the reader is until the next add or remove. */
    const notice = ref("");

    const windowX = computed(() =>
        merged(options.curves().map((curve) => curve.xRange)),
    );
    const drawnReferences = computed<DrawnReference[]>(() =>
        store.references.value
            .filter((reference) => !reference.hidden)
            .map((reference) => {
                const y = treat(reference.x, reference.y, options.view());
                const clipped = clipToExtent(reference.x, y, windowX.value);
                return {
                    number: reference.number,
                    name: reference.name,
                    x: clipped.x,
                    y: clipped.y,
                    percent: reference.percent,
                };
            }),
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
    /** « Reading… »: the reading of that reference, restricted to its own column. */
    const initial = computed(() => {
        const reference = store.references.value.find(
            (one) => one.id === replacing.value,
        );
        return reference
            ? { ...reference.reading, yColumns: [reference.column] }
            : null;
    });
    /** The window's last reading, of which a new file takes the column roles only. */
    const remembered = computed(() =>
        replacing.value === null ? store.lastReading.value : null,
    );

    function accept(files: readonly File[]): void {
        if (files.length === 0) return;
        const places = Math.max(
            0,
            MAX_REFERENCES -
                store.references.value.length -
                (queue.value.length - (replacing.value === null ? 0 : 1)),
        );
        queue.value = [...queue.value, ...files.slice(0, places)];
        if (files.length > places) {
            notice.value = interpolate(
                $ngettext(
                    "%{n} file not added: %{reason}",
                    "%{n} files not added: %{reason}",
                    files.length - places,
                ),
                { n: files.length - places, reason: refusal.value },
                true,
            );
            options.announce(refusal.value);
        }
    }

    watch(
        () => offeredFiles.get(options.windowId()),
        (files) => {
            if (!files) return;
            offeredFiles.delete(options.windowId());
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
        notice.value = "";
        if (replacing.value !== null) {
            const id = replacing.value;
            store.replace(id, series[0], reading);
            referenceFiles.set(id, current);
            advance();
            return;
        }
        const { added } = store.add(series, current.name, reading);
        for (const reference of added)
            referenceFiles.set(reference.id, current);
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
        const source = referenceFiles.get(id);
        if (!source) return;
        replacing.value = id;
        queue.value = [source, ...queue.value];
        panelKey.value += 1;
    }

    function remove(id: string): void {
        const reference = store.references.value.find((r) => r.id === id);
        store.remove(id);
        referenceFiles.delete(id);
        notice.value = "";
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
        replacing,
        remembered,
        notice,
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
