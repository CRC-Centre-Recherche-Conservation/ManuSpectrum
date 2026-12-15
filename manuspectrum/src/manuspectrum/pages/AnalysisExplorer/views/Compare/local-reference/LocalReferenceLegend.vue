<script setup lang="ts">
import { computed, nextTick, ref, useId } from "vue";
import { useGettext } from "vue3-gettext";

import IconButton from "@/manuspectrum/pages/AnalysisExplorer/components/IconButton.vue";

import {
    ICONS,
    ICON_VIEW_BOX,
} from "@/manuspectrum/pages/AnalysisExplorer/components/icons.ts";
import { useAnchoredPopover } from "@/manuspectrum/pages/AnalysisExplorer/composables/useAnchoredPopover.ts";
import { useMenuButton } from "@/manuspectrum/pages/AnalysisExplorer/composables/useMenuButton.ts";
import { referenceDash } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/rules.ts";
import { dashArray } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/workshop.ts";

import type { IconName } from "@/manuspectrum/pages/AnalysisExplorer/components/icons.ts";
import type { LocalReference } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/references.ts";

const ADD_EVENT = "add" as const;
const READING_EVENT = "reading" as const;
const RENAME_EVENT = "rename" as const;
const REMOVE_EVENT = "remove" as const;
const TOGGLE_EVENT = "toggle" as const;

/**
 * The group of a window's local reference spectra, under the Selection's
 * legend: a dashed rule and a title naming them as local, outside
 * ManuSpectrum (both only while the window holds one), one entry each (an
 * eye, a dash-dot sample in the ink colour, **R n** and the name, then
 * « local file », plus « converted from % » when the percentage was declared, and a
 * « ⋯ » menu: Reading, Rename, Remove), then the « + Reference spectrum »
 * button, always shown. `addDisabledReason` (the parent's rule, such as the
 * limit) disables the button and is its description. The eye emits `toggle`
 * and never touches the Selection's curves. « Rename » turns the name into
 * a text field: Enter or leaving it commits, Escape cancels.
 */
const props = defineProps<{
    references: readonly LocalReference[];
    addDisabledReason: string | null;
    notice?: string;
}>();

const emit = defineEmits<{
    (event: typeof ADD_EVENT): void;
    (event: typeof READING_EVENT, id: string): void;
    (event: typeof RENAME_EVENT, id: string, name: string): void;
    (event: typeof REMOVE_EVENT, id: string): void;
    (event: typeof TOGGLE_EVENT, id: string): void;
}>();

const { $gettext, interpolate } = useGettext();
const menuId = useId();
const reasonId = useId();

const openId = ref<string | null>(null);
const editingId = ref<string | null>(null);
const draft = ref("");
const root = ref<HTMLElement | null>(null);
const menuRoot = ref<HTMLElement | null>(null);
const menuControl = ref<InstanceType<typeof IconButton> | null>(null);
const menuButton = computed(() => menuControl.value?.element ?? null);
const { expanded, closeMenu, toggle, onButtonKeydown, onMenuKeydown } =
    useMenuButton(menuRoot, menuButton);
const menuElement = ref<HTMLElement | null>(null);
const { style: menuStyle } = useAnchoredPopover(
    computed(() => expanded.value && openId.value !== null),
    menuElement,
    menuButton,
    { align: "end", onLost: () => closeMenu(false) },
);
let editor = null as HTMLInputElement | null;

const addDisabled = computed(() => props.addDisabledReason !== null);

function bindRoot(id: string, element: unknown): void {
    if (id === openId.value) menuRoot.value = element as HTMLElement | null;
}

function bindControl(id: string, element: unknown): void {
    if (id === openId.value) {
        menuControl.value = element as InstanceType<typeof IconButton> | null;
    }
}

function eyeIcon(reference: LocalReference): IconName {
    return reference.hidden ? "eye-slash" : "eye";
}

function eyeLabel(reference: LocalReference): string {
    return interpolate(
        $gettext("Hide %{name}"),
        { name: `R${reference.number} · ${reference.name}` },
        true,
    );
}

function moreLabel(reference: LocalReference): string {
    return interpolate(
        $gettext("Actions for R%{number}"),
        { number: String(reference.number) },
        true,
    );
}

function sampleDash(reference: LocalReference): string {
    return dashArray(referenceDash(reference.number));
}

function toggleMenu(id: string): void {
    if (expanded.value && openId.value !== id) closeMenu(false);
    openId.value = id;
    void nextTick(toggle);
}

function choose(action: () => void, returnFocus = true): void {
    closeMenu(returnFocus);
    action();
}

/** Emits the removal, then moves the focus to the next entry's menu button (the previous one, else the add button). */
async function remove(reference: LocalReference): Promise<void> {
    const list = props.references;
    const index = list.findIndex((one) => one.id === reference.id);
    const neighbour = list[index + 1] ?? list[index - 1] ?? null;
    closeMenu(false);
    emit(REMOVE_EVENT, reference.id);
    await nextTick();
    const target = neighbour
        ? root.value?.querySelector<HTMLElement>(
              `[data-reference="${neighbour.id}"] [data-action="more"]`,
          )
        : root.value?.querySelector<HTMLElement>('[data-action="add"]');
    target?.focus();
}

async function startRename(reference: LocalReference): Promise<void> {
    closeMenu(false);
    editingId.value = reference.id;
    draft.value = reference.name;
    await nextTick();
    editor?.focus();
    editor?.select();
}

/** After a rename ends, the focus goes back to the entry's menu button unless the reader already moved it elsewhere. */
async function restoreFocus(id: string): Promise<void> {
    await nextTick();
    const active = document.activeElement;
    if (active && active !== document.body) return;
    root.value
        ?.querySelector<HTMLElement>(
            `[data-reference="${id}"] [data-action="more"]`,
        )
        ?.focus();
}

function commitRename(): void {
    const id = editingId.value;
    if (id === null) return;
    editingId.value = null;
    const name = draft.value.trim();
    if (name) emit(RENAME_EVENT, id, name);
    void restoreFocus(id);
}

function cancelRename(): void {
    const id = editingId.value;
    editingId.value = null;
    if (id !== null) void restoreFocus(id);
}
</script>

<template>
    <div
        ref="root"
        class="local-reference-legend"
    >
        <p
            v-if="props.notice"
            class="notice"
            role="status"
        >
            {{ props.notice }}
        </p>
        <div
            v-if="props.references.length > 0"
            class="head"
        >
            <hr class="rule" />
            <p class="title">
                {{ $gettext("Your references · local, outside ManuSpectrum") }}
            </p>
        </div>
        <ul
            v-if="props.references.length > 0"
            class="entries"
            :aria-label="$gettext('Local reference spectra')"
        >
            <li
                v-for="reference in props.references"
                :key="reference.id"
                class="entry"
                :class="{ 'eye-hidden': reference.hidden }"
                :data-reference="reference.id"
            >
                <IconButton
                    data-action="eye"
                    :icon="eyeIcon(reference)"
                    :label="eyeLabel(reference)"
                    :pressed="reference.hidden"
                    tip-placement="below"
                    tip-align="start"
                    @click="emit(TOGGLE_EVENT, reference.id)"
                />
                <svg
                    class="swatch"
                    viewBox="0 0 24 8"
                    aria-hidden="true"
                >
                    <line
                        x1="0"
                        y1="4"
                        x2="24"
                        y2="4"
                        :stroke-dasharray="sampleDash(reference)"
                    />
                </svg>
                <div class="text">
                    <span class="id">
                        <span class="number">R{{ reference.number }}</span>
                        <input
                            v-if="editingId === reference.id"
                            :ref="
                                (element) =>
                                    (editor =
                                        element as HTMLInputElement | null)
                            "
                            v-model="draft"
                            class="rename"
                            type="text"
                            data-action="rename-input"
                            :aria-label="$gettext('Reference name')"
                            @keydown.enter.prevent="commitRename"
                            @keydown.esc.prevent.stop="cancelRename"
                            @blur="commitRename"
                        />
                        <span
                            v-else
                            class="name"
                            :title="reference.name"
                            >{{ reference.name }}</span
                        >
                    </span>
                    <span class="ctx">
                        <span>{{ $gettext("local file") }}</span>
                        <template v-if="reference.percent">
                            <span aria-hidden="true">·</span>
                            <span data-part="percent">{{
                                $gettext("converted from %")
                            }}</span>
                        </template>
                    </span>
                </div>
                <div
                    :ref="(element) => bindRoot(reference.id, element)"
                    class="more"
                >
                    <IconButton
                        :ref="(element) => bindControl(reference.id, element)"
                        data-action="more"
                        icon="ellipsis-h"
                        aria-haspopup="menu"
                        :label="moreLabel(reference)"
                        :aria-expanded="
                            expanded && openId === reference.id
                                ? 'true'
                                : 'false'
                        "
                        :aria-controls="
                            expanded && openId === reference.id
                                ? menuId
                                : undefined
                        "
                        @click="toggleMenu(reference.id)"
                        @keydown="onButtonKeydown"
                    />
                    <ul
                        v-if="expanded && openId === reference.id"
                        :id="menuId"
                        :ref="
                            (element) =>
                                (menuElement = element as HTMLElement | null)
                        "
                        class="menu"
                        popover="manual"
                        :style="menuStyle"
                        role="menu"
                        :aria-label="moreLabel(reference)"
                        @keydown="onMenuKeydown"
                    >
                        <li role="none">
                            <button
                                type="button"
                                role="menuitem"
                                tabindex="-1"
                                data-action="reading"
                                @click="
                                    choose(() =>
                                        emit(READING_EVENT, reference.id),
                                    )
                                "
                            >
                                {{ $gettext("Reading…") }}
                            </button>
                        </li>
                        <li role="none">
                            <button
                                type="button"
                                role="menuitem"
                                tabindex="-1"
                                data-action="rename"
                                @click="startRename(reference)"
                            >
                                {{ $gettext("Rename") }}
                            </button>
                        </li>
                        <li role="none">
                            <button
                                type="button"
                                role="menuitem"
                                tabindex="-1"
                                data-action="remove"
                                @click="remove(reference)"
                            >
                                <svg
                                    :viewBox="ICON_VIEW_BOX"
                                    aria-hidden="true"
                                    focusable="false"
                                >
                                    <path
                                        v-for="(path, index) in ICONS.trash"
                                        :key="index"
                                        :d="path"
                                    />
                                </svg>
                                {{ $gettext("Remove") }}
                            </button>
                        </li>
                    </ul>
                </div>
            </li>
        </ul>
        <button
            type="button"
            class="add"
            data-action="add"
            :aria-disabled="addDisabled ? 'true' : undefined"
            :title="props.addDisabledReason ?? undefined"
            :aria-describedby="props.addDisabledReason ? reasonId : undefined"
            @click="!addDisabled && emit(ADD_EVENT)"
        >
            <span aria-hidden="true">+</span>
            {{ $gettext("Reference spectrum") }}
        </button>
        <span
            v-if="props.addDisabledReason"
            :id="reasonId"
            class="visually-hidden"
            data-part="add-reason"
            >{{ props.addDisabledReason }}</span
        >
    </div>
</template>

<style scoped>
.local-reference-legend {
    display: grid;
    gap: var(--focus-room);
    min-inline-size: 0;
    font-size: 0.8125rem;
}

.local-reference-legend .notice {
    margin: 0;
    color: var(--ink);
}

.local-reference-legend .rule {
    margin: 0;
    border: 0;
    border-block-start: 0.0625rem dashed var(--border-hover);
}

.local-reference-legend .title {
    margin: 0.375rem 0 0;
    color: var(--ink-muted);
    font-size: 0.6875rem;
}

.local-reference-legend .entries {
    display: grid;
    gap: var(--focus-room);
    list-style: none;
}

.local-reference-legend .entry {
    display: flex;
    align-items: center;
    gap: 0.25rem;
    min-inline-size: 0;
    color: var(--ink);
}

.local-reference-legend .entry.eye-hidden {
    color: var(--ink-muted);
}

.local-reference-legend .entry.eye-hidden .swatch {
    opacity: 0.35;
}

.local-reference-legend .entry > :first-child,
.local-reference-legend .swatch,
.local-reference-legend .more {
    flex: none;
}

.local-reference-legend .swatch {
    inline-size: 1.5rem;
    block-size: 0.5rem;
    fill: none;
    stroke: var(--ink);
    stroke-width: 0.1875rem;
}

.local-reference-legend .text {
    display: grid;
    flex: 1 1 auto;
    min-inline-size: 0;
    padding-inline: 0.25rem;
}

.local-reference-legend .id,
.local-reference-legend .ctx {
    display: flex;
    align-items: baseline;
    gap: 0.375rem;
    min-inline-size: 0;
    white-space: nowrap;
}

.local-reference-legend .ctx {
    color: var(--ink-muted);
    font-size: 0.6875rem;
}

.local-reference-legend .number {
    font-family: var(--font-mono);
    font-weight: 700;
}

.local-reference-legend .name {
    min-inline-size: 0;
    overflow: hidden;
    text-overflow: ellipsis;
}

.local-reference-legend .rename {
    flex: 1 1 auto;
    min-inline-size: 0;
    min-block-size: 1.75rem;
    padding-inline: 0.375rem;
    border: 0.0625rem solid var(--border-hover);
    border-radius: 0.25rem;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
}

.local-reference-legend .rename:focus-visible,
.local-reference-legend .add:focus-visible {
    outline: 0.125rem solid var(--blue-text);
    outline-offset: 0.0625rem;
}

.local-reference-legend .menu {
    position: fixed;
    inset: auto;
    margin: 0;
    overflow: auto;
    min-inline-size: 11rem;
    padding: 0.25rem;
    border: 0.0625rem solid var(--border-hover);
    border-radius: 0.375rem;
    background: var(--surface);
    box-shadow: var(--shadow-md);
    list-style: none;
}

.local-reference-legend .menu:popover-open {
    display: grid;
}

.local-reference-legend .menu button {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    inline-size: 100%;
    min-block-size: var(--explorer-target, 2rem);
    padding-inline: 0.5rem;
    border: none;
    border-radius: 0.25rem;
    background: none;
    color: var(--ink);
    font: inherit;
    font-size: 0.875rem;
    text-align: start;
    cursor: pointer;
}

.local-reference-legend .menu button svg {
    flex: none;
    inline-size: 1rem;
    block-size: 1rem;
    fill: currentColor;
}

.local-reference-legend .menu button:hover,
.local-reference-legend .menu button:focus {
    background: var(--bg-alt);
}

.local-reference-legend .menu button:focus-visible {
    outline: 0.125rem solid var(--blue-text);
    outline-offset: -0.125rem;
}

.local-reference-legend .add {
    justify-self: start;
    min-block-size: var(--explorer-target, 2.75rem);
    padding-inline: 0.75rem;
    border: 0.0625rem dashed var(--border-hover);
    border-radius: 62.5rem;
    background: transparent;
    color: var(--blue-text);
    font: inherit;
    cursor: pointer;
}

.local-reference-legend .add:hover {
    background: var(--bg-alt);
}

.local-reference-legend .add[aria-disabled="true"] {
    color: var(--ink-dim);
    cursor: default;
}

.local-reference-legend .visually-hidden {
    position: absolute;
    inline-size: 0.0625rem;
    block-size: 0.0625rem;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
}
</style>
