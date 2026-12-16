import { mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick, ref } from "vue";

import { useReferenceDrop } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/useReferenceDrop.ts";

import type { VueWrapper } from "@vue/test-utils";

let wrapper: VueWrapper | null = null;

function setup() {
    const onFiles = vi.fn();
    let dragging!: ReturnType<typeof useReferenceDrop>["dragging"];
    const host = defineComponent({
        setup() {
            const target = ref<HTMLElement | null>(null);
            dragging = useReferenceDrop(target, onFiles).dragging;
            return () =>
                h("div", { ref: target, class: "zone" }, [
                    h("span", { class: "inner" }),
                ]);
        },
    });
    wrapper = mount(host, { attachTo: document.body });
    return { onFiles, dragging, zone: wrapper.get(".zone") };
}

function dragEvent(type: string, types: string[], files: File[] = []) {
    const event = new Event(type, { bubbles: true, cancelable: true });
    Object.defineProperty(event, "dataTransfer", {
        value: { types, files },
    });
    return event;
}

afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
});

describe("useReferenceDrop", () => {
    it("ignores drags without files", async () => {
        const { onFiles, dragging, zone } = setup();
        await nextTick();
        const enter = dragEvent("dragenter", ["text/plain"]);
        const over = dragEvent("dragover", ["text/plain"]);
        const drop = dragEvent("drop", ["text/plain"]);
        for (const event of [enter, over, drop]) {
            zone.element.dispatchEvent(event);
            expect(event.defaultPrevented).toBe(false);
        }
        expect(dragging.value).toBe(false);
        expect(onFiles).not.toHaveBeenCalled();
    });

    it("sets dragging on a file drag and clears it on leave, nested elements counted", async () => {
        const { dragging, zone } = setup();
        await nextTick();
        const inner = zone.get(".inner").element;
        const enter = dragEvent("dragenter", ["Files"]);
        zone.element.dispatchEvent(enter);
        expect(enter.defaultPrevented).toBe(true);
        expect(dragging.value).toBe(true);
        inner.dispatchEvent(dragEvent("dragenter", ["Files"]));
        zone.element.dispatchEvent(dragEvent("dragleave", ["Files"]));
        expect(dragging.value).toBe(true);
        inner.dispatchEvent(dragEvent("dragleave", ["Files"]));
        expect(dragging.value).toBe(false);
        const over = dragEvent("dragover", ["Files"]);
        zone.element.dispatchEvent(over);
        expect(over.defaultPrevented).toBe(true);
    });

    it("passes every dropped file in one call and clears dragging", async () => {
        const { onFiles, dragging, zone } = setup();
        await nextTick();
        const files = [1, 2, 3].map((n) => new File(["x"], `f${n}.csv`));
        zone.element.dispatchEvent(dragEvent("dragenter", ["Files"]));
        const drop = dragEvent("drop", ["Files"], files);
        zone.element.dispatchEvent(drop);
        expect(drop.defaultPrevented).toBe(true);
        expect(onFiles).toHaveBeenCalledTimes(1);
        expect(onFiles.mock.calls[0][0]).toEqual(files);
        expect(dragging.value).toBe(false);
    });
});
