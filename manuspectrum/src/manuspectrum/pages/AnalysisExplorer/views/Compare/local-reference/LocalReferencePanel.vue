<script setup lang="ts">
import {
    computed,
    onBeforeUnmount,
    onMounted,
    ref,
    useId,
    useTemplateRef,
} from "vue";
import { useGettext } from "vue3-gettext";

import {
    MAX_FILE_BYTES,
    columnNames,
    readReference,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/read.ts";
import {
    cycleRole,
    dividedBy100,
    loadFile,
    miniPath as miniPathOf,
    otherColumns,
    rangeBars,
    rolesOf,
    splitPlaceholders,
    tableRows,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/panel-model.ts";
import {
    rangeFit,
    suggestPercent,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/rules.ts";
import { extent } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";

import type {
    ReadFailure,
    ReadSeries,
    Reading,
    Separator,
    Sniffed,
} from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/read.ts";
import type { Extent } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";

import type { Role } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/panel-model.ts";
type Failure = ReadFailure | "unreadable";

const MEGABYTE = 1024 * 1024;
const SIGNIFICANT_DIGITS = 5;
const REASON_DIGITS = 3;
const SKIP_CHOICES = 10;
const SEPARATORS: readonly Separator[] = [",", ";", "\t", "whitespace"];

/**
 * Shows how a local CSV or text file will be read as reference spectra, and
 * emits what to add. A native modal `<dialog>` opened on mount; Escape and
 * « Cancel » emit `cancel`, « Add » emits `add` with the series (Y divided by
 * 100 when « Percent (%) » is on) and the reading used. The file is read here, in
 * the browser, and never leaves it.
 *
 * `destination` titles the axes of the window the series join; `windowX` and
 * `windowYMax` describe its curves (null when it has none) and drive the
 * range line and the « Percent (%) » suggestion. `initial` is a reading applied as
 * it is (« Reading… » on a reference); `remembered` is the reading last used
 * in the window, of which a new file keeps the column roles only, when they
 * fit its width. `replacing` marks « Reading… » on a reference: the button
 * says « Update » and only the first Y column is kept. `notice` is a line shown above the buttons (files refused). `numbers` are the next free reference numbers (named on
 * the button); `free` is how many references the window can still take, the
 * Y columns beyond it are not added.
 */
const props = defineProps<{
    file: File;
    destination: { x: string; y: string };
    windowX: Extent | null;
    windowYMax: number | null;
    initial: Reading | null;
    remembered?: Reading | null;
    notice?: string;
    replacing?: boolean;
    free: number;
    numbers: number[];
}>();
const emit = defineEmits<{
    add: [series: ReadSeries[], reading: Reading];
    cancel: [];
}>();

const { $gettext, $ngettext, interpolate } = useGettext();
const titleId = useId();
const optionsId = useId();
const percentId = useId();

const dialog = useTemplateRef<HTMLDialogElement>("dialog");
const text = ref<string | null>(null);
const failure = ref<Failure | null>(null);
const sniffed = ref<Sniffed | null>(null);
const reading = ref<Reading | null>(null);
const percentChoice = ref<boolean | null>(null);
const optionsOpen = ref(false);
let settled = false;

const lang = document.documentElement.lang || "en";
const numberFormat = new Intl.NumberFormat(lang, {
    maximumSignificantDigits: SIGNIFICANT_DIGITS,
});
const countFormat = new Intl.NumberFormat(lang);
const cellFormat = new Intl.NumberFormat(lang, {
    maximumFractionDigits: 20,
    useGrouping: false,
});
const reasonFormat = new Intl.NumberFormat(lang, {
    maximumSignificantDigits: REASON_DIGITS,
});

const format = (value: number | null): string =>
    value === null ? "–" : numberFormat.format(value);
const reasonValue = (value: number | null): string =>
    value === null ? "–" : reasonFormat.format(value);
const span = (value: Extent | null): string =>
    value ? `${format(value.min)}–${format(value.max)}` : "–";

const columnName = (index: number): string =>
    interpolate($gettext("Column %{n}"), { n: index + 1 }, true);

/** Names follow the reading: its separator and skipped lines decide the header. */
const columns = computed(() => {
    if (text.value !== null && reading.value) {
        const names = columnNames(text.value, reading.value, columnName);
        if (names.length > 0) return names;
    }
    return sniffed.value?.columns ?? [];
});

/** The columns the reading selects, as series before any ÷100. */
const rawRead = computed(() => {
    const current = reading.value;
    if (text.value === null || !current) return null;
    return readReference(
        text.value,
        { ...current, percent: false },
        columnName,
    );
});
const rawSeries = computed(() =>
    rawRead.value && "series" in rawRead.value ? rawRead.value.series : [],
);
const readFailure = computed<Failure | null>(() =>
    rawRead.value && "failure" in rawRead.value ? rawRead.value.failure : null,
);

/** Every column but X read as Y, to fill the table whatever the roles. */
const tableRead = computed(() => {
    const current = reading.value;
    if (text.value === null || !current) return [];
    const result = readReference(
        text.value,
        {
            ...current,
            yColumns: otherColumns(current, columns.value.length),
            percent: false,
        },
        columnName,
    );
    return "series" in result ? result.series : [];
});

const rawYMax = computed(() => {
    let max: number | null = null;
    for (const series of rawSeries.value) {
        const found = extent(series.y);
        if (found && (max === null || found.max > max)) max = found.max;
    }
    return max;
});
const suggested = computed(() =>
    suggestPercent(rawYMax.value, props.windowYMax),
);
const percent = computed(() => percentChoice.value ?? suggested.value);

const allSeries = computed<ReadSeries[]>(() =>
    percent.value ? dividedBy100(rawSeries.value) : rawSeries.value,
);
const toAdd = computed(() => allSeries.value.slice(0, Math.max(0, props.free)));
const skipped = computed(() => allSeries.value.length - toAdd.value.length);
const first = computed(() => toAdd.value[0] ?? allSeries.value[0] ?? null);
const fileX = computed(() => (first.value ? extent(first.value.x) : null));
const fileY = computed(() => (first.value ? extent(first.value.y) : null));
const fit = computed(() => rangeFit(fileX.value, props.windowX));

const roles = computed<Role[]>(() =>
    reading.value ? rolesOf(reading.value, columns.value.length) : [],
);
const canAdd = computed(
    () => toAdd.value.length > 0 && readFailure.value === null,
);

const rows = computed(() =>
    reading.value
        ? tableRows(
              tableRead.value,
              reading.value,
              columns.value.length,
              cellFormat.format,
          )
        : [],
);

const detected = computed(() => {
    const current = sniffed.value;
    if (!current) return "";
    const separator = {
        ",": $gettext("comma"),
        ";": $gettext("semicolon"),
        "\t": $gettext("tab"),
        whitespace: $gettext("spaces"),
    }[current.reading.separator];
    const decimal = current.reading.decimalComma
        ? $gettext("decimal comma")
        : $gettext("decimal point");
    const parts = [separator, decimal];
    if (current.commentLines > 0) {
        parts.push(
            interpolate(
                $ngettext(
                    "%{n} comment line",
                    "%{n} comment lines",
                    current.commentLines,
                ),
                { n: current.commentLines },
                true,
            ),
        );
    }
    if (current.headerLine) parts.push($gettext("1 header line"));
    return parts.join(" · ");
});

const failureMessage = computed(() => {
    switch (failure.value ?? readFailure.value) {
        case "empty":
            return $gettext("This file is empty.");
        case "binary":
            return $gettext(
                "This looks like a binary file, which cannot be read here. Convert it to CSV or text first.",
            );
        case "too-large":
            return interpolate(
                $gettext("This file is larger than %{size} MB."),
                { size: MAX_FILE_BYTES / MEGABYTE },
                true,
            );
        case "no-numbers":
            return $gettext(
                "No columns of numbers were found with this reading.",
            );
        case "too-many-points":
            return interpolate(
                $gettext("This file holds more than %{count} points."),
                { count: countFormat.format(200_000) },
                true,
            );
        case "unreadable":
            return $gettext("This file could not be read.");
        default:
            return "";
    }
});

const rangeMessage = computed(() => {
    if (fit.value === "covers") return "";
    const context = { file: span(fileX.value), window: span(props.windowX) };
    return fit.value === "partial"
        ? interpolate(
              $gettext(
                  "This reference covers %{file}; the window's curves %{window}.",
              ),
              context,
              true,
          )
        : interpolate(
              $gettext(
                  "No X value in common with the window's curves (file %{file}, window %{window}): check the file's X unit.",
              ),
              context,
              true,
          );
});

const percentReason = computed(() =>
    suggested.value
        ? interpolate(
              $gettext(
                  "Suggested: the file reaches %{file}, the window's curves %{window}.",
              ),
              {
                  file: reasonValue(rawYMax.value),
                  window: reasonValue(props.windowYMax),
              },
              true,
          )
        : "",
);

const summary = computed(() =>
    interpolate(
        $gettext("%{points} points · X %{xmin}–%{xmax} · Y %{ymin}–%{ymax}"),
        {
            points: countFormat.format(first.value?.x.length ?? 0),
            xmin: format(fileX.value?.min ?? null),
            xmax: format(fileX.value?.max ?? null),
            ymin: format(fileY.value?.min ?? null),
            ymax: format(fileY.value?.max ?? null),
        },
        true,
    ),
);

const destinationParts = computed(() =>
    splitPlaceholders($gettext("This window plots %{y} against %{x}.")).map(
        (part) =>
            "name" in part
                ? {
                      title: true,
                      text:
                          part.name === "y"
                              ? props.destination.y || "Y"
                              : props.destination.x || "X",
                  }
                : { title: false, text: part.text },
    ),
);

const skippedNotice = computed(() => {
    if (props.replacing || skipped.value === 0) return "";
    if (props.free <= 0)
        return $gettext(
            "This window already holds as many references as it can take.",
        );
    return interpolate(
        $ngettext(
            "Only %{n} place is left in this window: the other Y columns are not added.",
            "Only %{n} places are left in this window: the other Y columns are not added.",
            props.free,
        ),
        { n: props.free },
        true,
    );
});

const addLabel = computed(() => {
    const names = props.numbers
        .slice(0, Math.max(1, toAdd.value.length))
        .map((number) => `R${number}`)
        .join(", ");
    const label = props.replacing
        ? $gettext("Update %{numbers}")
        : $ngettext(
              "Add %{numbers}",
              "Add %{numbers}",
              Math.max(1, toAdd.value.length),
          );
    return fit.value === "none" && canAdd.value
        ? $gettext("Add anyway")
        : interpolate(label, { numbers: names }, true);
});

const skipChoices = computed(() => {
    const current = reading.value?.skipLines ?? 0;
    return Array.from(
        { length: Math.max(SKIP_CHOICES, current) + 1 },
        (_, index) => index,
    );
});

const miniPath = computed(() =>
    miniPathOf(first.value, fileX.value, fileY.value),
);
const bars = computed(() => rangeBars(fileX.value, props.windowX));

onMounted(async () => {
    dialog.value?.showModal();
    const loaded = await loadFile(props.file, columnName);
    if ("failure" in loaded) {
        failure.value = loaded.failure;
        return;
    }
    const found = loaded.sniffed;
    text.value = loaded.text;
    sniffed.value = found;
    const width = found.columns.length;
    const fits = (candidate: Reading | null | undefined): boolean =>
        !!candidate &&
        candidate.xColumn < width &&
        candidate.yColumns.every((column) => column < width);
    const { initial, remembered } = props;
    if (initial) {
        reading.value = { ...initial };
        percentChoice.value = initial.percent;
    } else if (remembered && fits(remembered)) {
        reading.value = {
            ...found.reading,
            xColumn: remembered.xColumn,
            yColumns: [...remembered.yColumns],
        };
    } else {
        reading.value = { ...found.reading };
    }
});

onBeforeUnmount(() => {
    settled = true;
    if (dialog.value?.open) dialog.value.close();
});

function settle(): boolean {
    if (settled) return false;
    settled = true;
    return true;
}

function cancel(): void {
    if (settle()) emit("cancel");
    if (dialog.value?.open) dialog.value.close();
}

function add(): void {
    const current = reading.value;
    if (!current || !canAdd.value || !settle()) return;
    emit("add", toAdd.value, { ...current, percent: percent.value });
    if (dialog.value?.open) dialog.value.close();
}

function cycle(column: number): void {
    if (reading.value) reading.value = cycleRole(reading.value, column);
}

function roleLabel(role: Role): string {
    return role === "x" ? "X" : role === "y" ? "Y" : "–";
}

function roleName(role: Role): string {
    return role === "x"
        ? $gettext("X axis")
        : role === "y"
          ? $gettext("Y values")
          : $gettext("ignored");
}

function change(patch: Partial<Reading>): void {
    if (reading.value) reading.value = { ...reading.value, ...patch };
}

function setPercent(value: boolean): void {
    percentChoice.value = value;
}
</script>

<template>
    <dialog
        ref="dialog"
        class="local-reference-panel"
        :aria-labelledby="titleId"
        @cancel.prevent="cancel"
        @close="cancel"
    >
        <div class="body">
            <header class="head">
                <span class="eyebrow">{{
                    $gettext("Reference spectrum")
                }}</span>
                <h2
                    :id="titleId"
                    class="file-name"
                >
                    {{ props.file.name }}
                </h2>
            </header>

            <p
                v-if="failureMessage && !reading"
                class="refusal"
                role="alert"
            >
                {{ failureMessage }}
            </p>

            <template v-if="reading && sniffed">
                <p class="destination">
                    <template
                        v-for="(part, index) in destinationParts"
                        :key="index"
                        ><strong v-if="part.title">{{ part.text }}</strong
                        ><template v-else>{{ part.text }}</template></template
                    >
                </p>

                <div class="detect">
                    <span
                        >{{ $gettext("Detected reading:") }}
                        {{ detected }}</span
                    >
                    <button
                        type="button"
                        class="link"
                        :aria-expanded="optionsOpen"
                        :aria-controls="optionsId"
                        @click="optionsOpen = !optionsOpen"
                    >
                        {{ $gettext("Change") }}
                    </button>
                </div>

                <div
                    v-if="optionsOpen"
                    :id="optionsId"
                    class="options"
                >
                    <label class="field">
                        <span>{{ $gettext("Separator") }}</span>
                        <select
                            data-field="separator"
                            :value="reading.separator"
                            @change="
                                change({
                                    separator: (
                                        $event.target as HTMLSelectElement
                                    ).value as Separator,
                                })
                            "
                        >
                            <option
                                v-for="separator in SEPARATORS"
                                :key="separator"
                                :value="separator"
                            >
                                {{
                                    {
                                        ",": $gettext("comma"),
                                        ";": $gettext("semicolon"),
                                        "\t": $gettext("tab"),
                                        whitespace: $gettext("spaces"),
                                    }[separator]
                                }}
                            </option>
                        </select>
                    </label>
                    <label class="field">
                        <span>{{ $gettext("Decimal separator") }}</span>
                        <select
                            data-field="decimal"
                            :value="reading.decimalComma ? 'comma' : 'point'"
                            @change="
                                change({
                                    decimalComma:
                                        ($event.target as HTMLSelectElement)
                                            .value === 'comma',
                                })
                            "
                        >
                            <option value="point">
                                {{ $gettext("point") }}
                            </option>
                            <option value="comma">
                                {{ $gettext("comma") }}
                            </option>
                        </select>
                    </label>
                    <label class="field">
                        <span>{{ $gettext("Lines to skip") }}</span>
                        <select
                            data-field="skip"
                            :value="reading.skipLines"
                            @change="
                                change({
                                    skipLines: Number(
                                        ($event.target as HTMLSelectElement)
                                            .value,
                                    ),
                                })
                            "
                        >
                            <option
                                v-for="count in skipChoices"
                                :key="count"
                                :value="count"
                            >
                                {{ count }}
                            </option>
                        </select>
                    </label>
                </div>

                <p
                    v-if="readFailure && tableRead.length === 0"
                    class="refusal"
                    role="alert"
                >
                    {{ failureMessage }}
                </p>

                <template v-else>
                    <table class="preview">
                        <thead>
                            <tr>
                                <th
                                    v-for="(name, index) in columns"
                                    :key="index"
                                    scope="col"
                                >
                                    <button
                                        type="button"
                                        class="role"
                                        :class="roles[index]"
                                        :data-column="index"
                                        :aria-pressed="roles[index] !== 'off'"
                                        :aria-label="
                                            interpolate(
                                                $gettext(
                                                    '%{name}: %{role}. Activate to change.',
                                                ),
                                                {
                                                    name,
                                                    role: roleName(
                                                        roles[index],
                                                    ),
                                                },
                                                true,
                                            )
                                        "
                                        @click="cycle(index)"
                                    >
                                        {{ roleLabel(roles[index]) }}
                                    </button>
                                </th>
                            </tr>
                            <tr class="names">
                                <th
                                    v-for="(name, index) in columns"
                                    :key="index"
                                    scope="col"
                                >
                                    {{ name }}
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            <tr
                                v-for="(row, rowIndex) in rows"
                                :key="rowIndex"
                            >
                                <td
                                    v-for="(cell, index) in row"
                                    :key="index"
                                    :class="{ dim: roles[index] === 'off' }"
                                >
                                    {{ cell }}
                                </td>
                            </tr>
                        </tbody>
                    </table>
                    <p class="hint">
                        {{
                            $gettext(
                                "Use a column's tag to change it: X, Y or ignored. Several Y columns make several references.",
                            )
                        }}
                    </p>

                    <div class="percent">
                        <span :id="percentId">{{ $gettext("Y unit") }}</span>
                        <span
                            class="pill"
                            role="group"
                            :aria-labelledby="percentId"
                        >
                            <button
                                type="button"
                                data-percent="off"
                                :aria-pressed="!percent"
                                @click="setPercent(false)"
                            >
                                {{ $gettext("Fraction (0–1)") }}
                            </button>
                            <button
                                type="button"
                                data-percent="on"
                                :aria-pressed="percent"
                                @click="setPercent(true)"
                            >
                                {{ $gettext("Percent (%)") }}
                            </button>
                        </span>
                        <span
                            v-if="percentReason"
                            class="reason"
                            >{{ percentReason }}</span
                        >
                    </div>

                    <div class="figure">
                        <svg
                            class="mini"
                            viewBox="0 0 262 90"
                            aria-hidden="true"
                            focusable="false"
                        >
                            <rect
                                class="frame"
                                x="6"
                                y="4"
                                width="250"
                                height="64"
                            />
                            <path
                                class="curve"
                                :d="miniPath"
                            />
                            <template v-if="bars">
                                <rect
                                    v-if="bars.window"
                                    class="bar-window"
                                    :x="bars.window.x"
                                    y="74"
                                    :width="bars.window.width"
                                    height="5"
                                    rx="2.5"
                                />
                                <rect
                                    class="bar-file"
                                    :x="bars.file.x"
                                    y="74"
                                    :width="bars.file.width"
                                    height="5"
                                    rx="2.5"
                                />
                                <text
                                    class="tick"
                                    x="6"
                                    y="89"
                                >
                                    {{ format(bars.low) }}
                                </text>
                                <text
                                    class="tick"
                                    x="256"
                                    y="89"
                                    text-anchor="end"
                                >
                                    {{ format(bars.high) }}
                                </text>
                            </template>
                        </svg>
                        <div class="figure-text">
                            <p class="summary">{{ summary }}</p>
                            <p
                                v-if="rangeMessage"
                                class="range"
                                :data-fit="fit"
                            >
                                {{ rangeMessage }}
                            </p>
                        </div>
                    </div>

                    <p
                        v-if="skippedNotice"
                        class="notice"
                        role="status"
                    >
                        {{ skippedNotice }}
                    </p>
                </template>
            </template>

            <p
                v-if="props.notice"
                class="notice refused"
                role="status"
            >
                {{ props.notice }}
            </p>

            <p class="privacy">
                {{
                    $gettext(
                        "The file stays in your browser: it is neither sent nor saved. It is gone if you reload the page.",
                    )
                }}
            </p>

            <footer class="foot">
                <button
                    type="button"
                    class="button"
                    data-action="cancel"
                    @click="cancel"
                >
                    {{ $gettext("Cancel") }}
                </button>
                <button
                    v-if="reading"
                    type="button"
                    class="button primary"
                    data-action="add"
                    :disabled="!canAdd"
                    @click="add"
                >
                    {{ addLabel }}
                </button>
            </footer>
        </div>
    </dialog>
</template>

<style scoped>
.local-reference-panel {
    inline-size: min(92vw, 35rem);
    max-block-size: 90vh;
    margin: auto;
    padding: 0;
    overflow: auto;
    border: 0.0625rem solid var(--border-hover);
    border-radius: var(--explorer-radius, 0.625rem);
    background: var(--surface);
    box-shadow: var(--shadow-lg);
    color: var(--ink);
    font-size: 0.8125rem;
}

.local-reference-panel::backdrop {
    background: color-mix(in srgb, var(--ink) 45%, transparent);
}

.body {
    padding: 1.125rem 1.25rem;
}

.eyebrow {
    color: var(--ink-muted);
    font-size: 0.65rem;
    font-weight: 700;
    letter-spacing: 0.14em;
    text-transform: uppercase;
}

.file-name {
    margin: 0.125rem 0 0;
    overflow-wrap: anywhere;
    font-size: 0.9375rem;
    font-weight: 700;
}

.destination {
    margin: 0.625rem 0 0.5rem;
    color: var(--ink-muted);
}

.detect {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 0.25rem 0.5rem;
    padding: 0.4375rem 0.625rem;
    border-radius: 0.5rem;
    background: var(--bg-alt);
    color: var(--ink-muted);
}

.link {
    min-block-size: var(--explorer-target, 2.75rem);
    padding: 0 0.25rem;
    border: 0;
    background: none;
    color: var(--ink);
    font: inherit;
    text-decoration: underline;
    cursor: pointer;
}

.options {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem 1rem;
    margin-block-start: 0.5rem;
}

.field {
    display: flex;
    flex-direction: column;
    gap: 0.125rem;
    color: var(--ink-muted);
    font-size: 0.7188rem;
}

.field select {
    min-block-size: var(--explorer-target, 2.75rem);
    padding: 0.25rem 0.5rem;
    border: 0.0625rem solid var(--border-hover);
    border-radius: 0.375rem;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
}

.preview {
    inline-size: 100%;
    margin-block-start: 0.625rem;
    border-collapse: collapse;
    font-family: var(--font-mono);
    font-size: 0.75rem;
}

.preview th,
.preview td {
    padding: 0.125rem 0.5rem;
    text-align: start;
}

.preview td {
    border-block-start: 0.0625rem solid var(--border);
}

.preview .names th {
    color: var(--ink-muted);
    font-family: inherit;
    font-size: 0.7188rem;
    font-weight: 400;
}

.preview .dim {
    color: var(--ink-dim);
}

.role {
    min-inline-size: 1.375rem;
    min-block-size: var(--explorer-target, 2.75rem);
    padding: 0 0.5rem;
    border: 0.09375rem solid transparent;
    border-radius: 62.4375rem;
    background: transparent;
    color: var(--ink-dim);
    font-size: 0.6875rem;
    font-weight: 700;
    cursor: pointer;
}

.role.x {
    background: var(--ink);
    color: var(--surface);
}

.role.y {
    border-color: var(--ink);
    border-style: dashed;
    color: var(--ink);
}

.role.off {
    border: 0.0625rem solid var(--border);
}

.hint,
.reason {
    margin: 0.375rem 0 0.625rem;
    color: var(--ink-muted);
    font-size: 0.7188rem;
}

.percent {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.25rem 0.625rem;
}

.percent .reason {
    margin: 0;
}

.pill {
    display: inline-flex;
    padding: 0.125rem;
    border-radius: 62.4375rem;
    background: var(--bg-alt);
}

.pill button {
    min-block-size: var(--explorer-target, 2.75rem);
    padding: 0 0.75rem;
    border: 0.0625rem solid transparent;
    border-radius: 62.4375rem;
    background: transparent;
    color: var(--ink-muted);
    font: inherit;
    cursor: pointer;
}

.pill button[aria-pressed="true"] {
    border-color: var(--ink);
    background: var(--surface);
    color: var(--ink);
    font-weight: 600;
}

.figure {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem 0.875rem;
    margin-block: 0.75rem 0.25rem;
}

.mini {
    flex: none;
    inline-size: 16.375rem;
}

.mini .frame {
    fill: var(--bg-alt);
    stroke: var(--border);
}

.mini .curve {
    fill: none;
    stroke: var(--ink);
    stroke-dasharray: 6 2 1.5 2;
    stroke-width: 1.4;
}

.mini .bar-window {
    fill: var(--border-hover);
}

.mini .bar-file {
    fill: var(--ink);
    opacity: 0.75;
}

.mini .tick {
    fill: var(--ink-muted);
    font-size: 9px;
}

.figure-text {
    flex: 1;
    min-inline-size: 10rem;
}

.summary,
.range {
    margin: 0;
    line-height: 1.6;
}

.range {
    color: var(--ink-muted);
}

.notice,
.refusal {
    margin: 0.625rem 0 0;
    color: var(--ink);
}

.privacy {
    margin: 0.625rem 0 0;
    padding: 0.4375rem 0.625rem;
    border-radius: 0.5rem;
    background: var(--bg-alt);
    color: var(--ink-muted);
    font-size: 0.75rem;
}

.foot {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
    margin-block-start: 0.875rem;
}

.button {
    min-block-size: var(--explorer-target, 2.75rem);
    padding: 0 0.875rem;
    border: 0.0625rem solid var(--border-hover);
    border-radius: 0.5rem;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    cursor: pointer;
}

.button.primary {
    border-color: var(--ink);
    background: var(--ink);
    color: var(--surface);
    font-weight: 600;
}

.button:disabled {
    opacity: 0.45;
    cursor: default;
}

.local-reference-panel button:focus-visible,
.local-reference-panel select:focus-visible {
    outline: 0.125rem solid var(--blue-text);
    outline-offset: 0.125rem;
}
</style>
