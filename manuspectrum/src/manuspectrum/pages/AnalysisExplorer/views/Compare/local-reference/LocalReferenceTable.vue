<script setup lang="ts">
import { useGettext } from "vue3-gettext";

import type { Extent } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";

const SIGNIFICANT_DIGITS = 6;

interface Row {
    id: string;
    label: string;
    points: number;
    x: Extent | null;
    y: Extent | null;
}

/**
 * The local references of an XY window as a table (the Table layout), one
 * row per reference: its name, point count and X and Y ranges as read.
 * Nothing is drawn when there are none.
 */
const props = defineProps<{ rows: readonly Row[] }>();

const { $gettext } = useGettext();
const numberFormat = new Intl.NumberFormat(
    document.documentElement.lang || "en",
    { maximumSignificantDigits: SIGNIFICANT_DIGITS },
);

function range(span: Extent | null): string {
    return span
        ? `${numberFormat.format(span.min)}–${numberFormat.format(span.max)}`
        : "–";
}
</script>

<template>
    <table
        v-if="props.rows.length > 0"
        class="reference-list"
    >
        <caption>
            <span>{{ $gettext("Local references") }}</span>
        </caption>
        <thead>
            <tr>
                <th scope="col">
                    <span>{{ $gettext("Reference") }}</span>
                </th>
                <th scope="col">
                    <span>{{ $gettext("Points") }}</span>
                </th>
                <th scope="col">
                    <span>{{ $gettext("X range") }}</span>
                </th>
                <th scope="col">
                    <span>{{ $gettext("Y range") }}</span>
                </th>
            </tr>
        </thead>
        <tbody>
            <tr
                v-for="row in props.rows"
                :key="row.id"
            >
                <th scope="row">
                    <span>{{ row.label }}</span>
                </th>
                <td>
                    <span>{{ row.points }}</span>
                </td>
                <td>
                    <span>{{ range(row.x) }}</span>
                </td>
                <td>
                    <span>{{ range(row.y) }}</span>
                </td>
            </tr>
        </tbody>
    </table>
</template>

<style scoped>
.reference-list {
    inline-size: 100%;
    border-collapse: collapse;
    font-size: 0.8125rem;
}

.reference-list caption {
    color: var(--ink-muted);
    text-align: start;
}

.reference-list th,
.reference-list td {
    padding: 0.25rem 0.5rem;
    border-block-end: 0.0625rem solid var(--border-hover);
    text-align: start;
    vertical-align: baseline;
}
</style>
