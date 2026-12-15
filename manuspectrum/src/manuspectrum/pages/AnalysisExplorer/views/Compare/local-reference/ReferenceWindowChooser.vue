<script setup lang="ts">
import { onBeforeUnmount, useId, useTemplateRef } from "vue";
import { useGettext } from "vue3-gettext";

/**
 * Asks which XY window takes the files dropped outside every window: one
 * button per window by its title, or, with none, a line saying to add a
 * spectrum to the Selection first. A native modal `<dialog>`, opened by
 * `show()` (the browser returns the focus to the element that had it) and
 * closed by a choice, « Cancel » or Escape, which emit `choose` or `cancel`.
 */
const props = defineProps<{
    targets: readonly { id: string; title: string }[];
}>();
const emit = defineEmits<{
    choose: [id: string];
    cancel: [];
}>();

const { $gettext } = useGettext();
const headingId = useId();
const dialog = useTemplateRef<HTMLDialogElement>("dialog");

function show(): void {
    if (dialog.value && !dialog.value.open) dialog.value.showModal();
}

function close(): void {
    if (dialog.value?.open) dialog.value.close();
}

onBeforeUnmount(close);

defineExpose({ show, close });
</script>

<template>
    <dialog
        ref="dialog"
        class="window-chooser"
        :aria-labelledby="headingId"
        @cancel.prevent="emit('cancel')"
    >
        <h3 :id="headingId">{{ $gettext("In which window?") }}</h3>
        <p v-if="props.targets.length === 0">
            {{ $gettext("Add a spectrum to the Selection first") }}
        </p>
        <ul v-else>
            <li
                v-for="target in props.targets"
                :key="target.id"
            >
                <button
                    type="button"
                    class="button"
                    @click="emit('choose', target.id)"
                >
                    {{ target.title }}
                </button>
            </li>
        </ul>
        <button
            type="button"
            class="button"
            @click="emit('cancel')"
        >
            {{ $gettext("Cancel") }}
        </button>
    </dialog>
</template>

<style scoped>
.window-chooser {
    max-inline-size: min(92vw, 28rem);
    padding: 1rem;
    border: 0.0625rem solid var(--border-hover);
    border-radius: var(--explorer-radius, 0.625rem);
    background: var(--surface);
    color: var(--ink);
}

.window-chooser::backdrop {
    background: color-mix(in srgb, var(--ink) 45%, transparent);
}

.window-chooser ul {
    display: grid;
    gap: 0.5rem;
    margin: 0 0 1rem;
    padding: 0;
    list-style: none;
}

.window-chooser .button {
    min-block-size: var(--explorer-target, 2.75rem);
    padding: 0 0.875rem;
    border: 0.0625rem solid var(--border-hover);
    border-radius: 0.5rem;
    background: var(--surface);
    color: var(--ink);
    font: inherit;
    cursor: pointer;
}

.window-chooser .button:focus-visible {
    outline: 0.125rem solid var(--blue-text);
    outline-offset: 0.125rem;
}
</style>
