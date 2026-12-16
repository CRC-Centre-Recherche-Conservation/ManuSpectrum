import { onBeforeUnmount, ref, watch } from "vue";

import type { Ref } from "vue";

const taken = new WeakSet<Event>();

/** Whether a workshop took this drop event: the view above treats every other file drop as stray, whatever else prevented it. */
export function takenByWindow(event: Event): boolean {
    return taken.has(event);
}

function carriesFiles(event: DragEvent): boolean {
    return Array.from(event.dataTransfer?.types ?? []).includes("Files");
}

/**
 * Whether a file drag is over `target`, and the files dropped on it. Only
 * drags whose `dataTransfer.types` include « Files » are taken (and
 * `preventDefault`ed); any other drag, such as an imaging layer's, passes
 * untouched. Enter and leave events of nested elements are counted so
 * `dragging` does not flicker. Every dropped file reaches `onFiles` in one
 * call, in the order the browser lists them.
 */
export function useReferenceDrop(
    target: Ref<HTMLElement | null>,
    onFiles: (files: File[]) => void,
): { dragging: Ref<boolean> } {
    const dragging = ref(false);
    let depth = 0;

    function end(): void {
        depth = 0;
        dragging.value = false;
    }

    function onEnter(event: DragEvent): void {
        if (!carriesFiles(event)) return;
        event.preventDefault();
        depth += 1;
        dragging.value = true;
    }

    function onOver(event: DragEvent): void {
        if (!carriesFiles(event)) return;
        event.preventDefault();
    }

    function onLeave(event: DragEvent): void {
        if (!carriesFiles(event)) return;
        depth = Math.max(0, depth - 1);
        if (depth === 0) dragging.value = false;
    }

    function onDrop(event: DragEvent): void {
        if (!carriesFiles(event)) return;
        event.preventDefault();
        taken.add(event);
        end();
        const files = Array.from(event.dataTransfer?.files ?? []);
        if (files.length > 0) onFiles(files);
    }

    const handlers = [
        ["dragenter", onEnter],
        ["dragover", onOver],
        ["dragleave", onLeave],
        ["drop", onDrop],
    ] as const;

    function detach(element: HTMLElement | null): void {
        if (!element) return;
        for (const [name, handler] of handlers) {
            element.removeEventListener(name, handler as EventListener);
        }
    }

    watch(
        target,
        (element, previous) => {
            detach(previous ?? null);
            end();
            if (!element) return;
            for (const [name, handler] of handlers) {
                element.addEventListener(name, handler as EventListener);
            }
        },
        { immediate: true, flush: "post" },
    );

    onBeforeUnmount(() => detach(target.value));

    return { dragging };
}
