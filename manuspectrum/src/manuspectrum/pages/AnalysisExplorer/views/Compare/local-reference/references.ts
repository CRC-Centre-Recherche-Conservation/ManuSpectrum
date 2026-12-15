import { computed, shallowReactive, type ComputedRef } from "vue";

import type {
    Reading,
    ReadSeries,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/read.ts";

export const MAX_REFERENCES = 5;
const MAX_NAME = 80;

export interface LocalReference {
    id: string;
    number: number;
    name: string;
    fileName: string;
    x: number[];
    y: number[];
    percent: boolean;
    reading: Reading;
    hidden: boolean;
}

const referencesByWindow = shallowReactive(new Map<string, LocalReference[]>());
const readingsByWindow = shallowReactive(new Map<string, Reading>());
let counter = 0;

function newId(): string {
    return typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `local-reference-${++counter}`;
}

const CONTROL =
    // eslint-disable-next-line no-control-regex
    /[\u0000-\u001f\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]/g;

function clean(text: string): string {
    return text.replace(CONTROL, "").trim();
}

function bound(text: string): string {
    return Array.from(text).slice(0, MAX_NAME).join("").trim();
}

function referenceName(fileName: string, series: ReadSeries[], i: number) {
    const dot = fileName.lastIndexOf(".");
    const base = clean(dot > 0 ? fileName.slice(0, dot) : fileName);
    const full =
        series.length > 1 ? `${base} · ${clean(series[i].name)}` : base;
    return bound(full);
}

function lowestFreeNumber(list: readonly LocalReference[]): number {
    const used = new Set(list.map((reference) => reference.number));
    let number = 1;
    while (used.has(number)) number += 1;
    return number;
}

export function useLocalReferences(windowId: () => string) {
    const current = () => referencesByWindow.get(windowId()) ?? [];
    const store = (list: LocalReference[]) =>
        referencesByWindow.set(windowId(), list);

    const references: ComputedRef<readonly LocalReference[]> =
        computed(current);
    const lastReading: ComputedRef<Reading | null> = computed(
        () => readingsByWindow.get(windowId()) ?? null,
    );

    function add(series: ReadSeries[], fileName: string, reading: Reading) {
        const list = [...current()];
        const added: LocalReference[] = [];
        let refused = 0;
        series.forEach((one, i) => {
            if (list.length >= MAX_REFERENCES) {
                refused += 1;
                return;
            }
            const reference: LocalReference = {
                id: newId(),
                number: lowestFreeNumber(list),
                name: referenceName(fileName, series, i),
                fileName,
                x: one.x,
                y: one.y,
                percent: reading.percent,
                reading,
                hidden: false,
            };
            list.push(reference);
            added.push(reference);
        });
        if (added.length) store(list);
        readingsByWindow.set(windowId(), reading);
        return { added, refused };
    }

    function change(id: string, patch: (r: LocalReference) => LocalReference) {
        store(current().map((r) => (r.id === id ? patch(r) : r)));
    }

    function replace(id: string, series: ReadSeries, reading: Reading) {
        change(id, (r) => ({
            ...r,
            x: series.x,
            y: series.y,
            percent: reading.percent,
            reading,
        }));
        readingsByWindow.set(windowId(), reading);
    }

    function rename(id: string, name: string) {
        const next = bound(clean(name));
        change(id, (r) => ({ ...r, name: next || r.name }));
    }

    function remove(id: string) {
        store(current().filter((r) => r.id !== id));
    }

    function toggle(id: string) {
        change(id, (r) => ({ ...r, hidden: !r.hidden }));
    }

    return {
        references,
        add,
        replace,
        rename,
        remove,
        toggle,
        lastReading,
    };
}

export function clearLocalReferences(): void {
    referencesByWindow.clear();
    readingsByWindow.clear();
}
