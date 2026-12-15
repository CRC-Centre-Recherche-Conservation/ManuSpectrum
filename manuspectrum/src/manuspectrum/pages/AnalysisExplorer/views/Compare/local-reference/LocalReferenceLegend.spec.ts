import { mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";

import LocalReferenceLegend from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/LocalReferenceLegend.vue";

import type { VueWrapper } from "@vue/test-utils";
import type { LocalReference } from "@/manuspectrum/pages/AnalysisExplorer/views/Compare/local-reference/references.ts";

const READING = {} as LocalReference["reading"];

function reference(number: number, over: Partial<LocalReference> = {}) {
    return {
        id: `r${number}`,
        number,
        name: `Lapis ${number}`,
        fileName: `lapis-${number}.csv`,
        x: [1, 2],
        y: [0.1, 0.2],
        percent: false,
        column: 1,
        autoName: null,
        reading: READING,
        hidden: false,
        ...over,
    } satisfies LocalReference;
}

let wrapper: VueWrapper | null = null;

function mountLegend(
    references: LocalReference[],
    addDisabledReason: string | null = null,
) {
    wrapper = mount(LocalReferenceLegend, {
        attachTo: document.body,
        props: { references, addDisabledReason },
    });
    return wrapper;
}

afterEach(() => {
    wrapper?.unmount();
    wrapper = null;
});

describe("LocalReferenceLegend", () => {
    it("lists references with their label and file mention", () => {
        const view = mountLegend([reference(1), reference(2)]);
        const entries = view.findAll("[data-reference]");
        expect(entries).toHaveLength(2);
        expect(entries[0].text()).toContain("R1");
        expect(entries[0].text()).toContain("Lapis 1");
        expect(entries[0].text()).toContain("local file");
        expect(view.text()).toContain("local, outside ManuSpectrum");
        expect(
            entries[0].find("svg.swatch line").attributes("stroke-dasharray"),
        ).toBe("10 3 2 3");
    });

    it("shows converted from % when declared", () => {
        const view = mountLegend([
            reference(1, { percent: true }),
            reference(2),
        ]);
        const [first, second] = view.findAll("[data-reference]");
        expect(first.text()).toContain("converted from %");
        expect(second.text()).not.toContain("converted from %");
    });

    it("shows the add button alone, without a title, when there is no reference", () => {
        const view = mountLegend([]);
        expect(view.find(".title").exists()).toBe(false);
        expect(view.find("[data-action='add']").exists()).toBe(true);
    });

    it("the add button is disabled at 5 with its reason", async () => {
        const reason = "5 references per window at most";
        const view = mountLegend([reference(1)], reason);
        const add = view.get("[data-action='add']");
        expect(add.attributes("aria-disabled")).toBe("true");
        expect(add.attributes("title")).toBe(reason);
        await add.trigger("click");
        expect(view.emitted("add")).toBeUndefined();
    });

    it("emits add when enabled", async () => {
        const view = mountLegend([]);
        await view.get("[data-action='add']").trigger("click");
        expect(view.emitted("add")).toHaveLength(1);
    });

    it("toggling an eye hides only that reference", async () => {
        const view = mountLegend([reference(1), reference(2)]);
        await view
            .get("[data-reference='r2'] [data-action='eye']")
            .trigger("click");
        expect(view.emitted("toggle")).toEqual([["r2"]]);
    });

    it("the menu offers Reading, Rename and Remove for its own entry", async () => {
        const view = mountLegend([reference(1), reference(2)]);
        await view
            .get("[data-reference='r2'] [data-action='more']")
            .trigger("click");
        await view.vm.$nextTick();
        expect(view.findAll("[role='menuitem']")).toHaveLength(3);
        await view.get("[data-action='reading']").trigger("click");
        expect(view.emitted("reading")).toEqual([["r2"]]);
        expect(view.find("[role='menu']").exists()).toBe(false);
        await view
            .get("[data-reference='r1'] [data-action='more']")
            .trigger("click");
        await view.vm.$nextTick();
        await view.get("[data-action='remove']").trigger("click");
        expect(view.emitted("remove")).toEqual([["r1"]]);
    });

    it("renames inline: Enter commits, Escape cancels", async () => {
        const view = mountLegend([reference(1)]);
        await view.get("[data-action='more']").trigger("click");
        await view.vm.$nextTick();
        await view.get("[data-action='rename']").trigger("click");
        const input = view.get<HTMLInputElement>("input.rename");
        expect(input.element.value).toBe("Lapis 1");
        await input.setValue("Ultramarine");
        await input.trigger("keydown", { key: "Escape" });
        expect(view.find("input.rename").exists()).toBe(false);
        expect(view.emitted("rename")).toBeUndefined();

        await view.get("[data-action='more']").trigger("click");
        await view.vm.$nextTick();
        await view.get("[data-action='rename']").trigger("click");
        const again = view.get<HTMLInputElement>("input.rename");
        await again.setValue("Ultramarine");
        await again.trigger("keydown", { key: "Enter" });
        expect(view.emitted("rename")).toEqual([["r1", "Ultramarine"]]);
        expect(view.find("input.rename").exists()).toBe(false);
    });

    it("returns the focus to the entry's menu button after a rename ends", async () => {
        const view = mountLegend([reference(1)]);
        for (const key of ["Enter", "Escape"]) {
            await view.get("[data-action='more']").trigger("click");
            await view.vm.$nextTick();
            await view.get("[data-action='rename']").trigger("click");
            await view.vm.$nextTick();
            const input = view.get<HTMLInputElement>("input.rename");
            input.element.focus();
            await input.setValue("New");
            await input.trigger("keydown", { key });
            await view.vm.$nextTick();
            await view.vm.$nextTick();
            expect(document.activeElement).toBe(
                view.get("[data-action='more']").element,
            );
        }
    });

    it("moves the focus after Remove to the next entry's menu, else the add button", async () => {
        const view = mountLegend([reference(1), reference(2)]);
        await view
            .get("[data-reference='r1'] [data-action='more']")
            .trigger("click");
        await view.vm.$nextTick();
        await view.get("[data-action='remove']").trigger("click");
        await view.vm.$nextTick();
        expect(document.activeElement).toBe(
            view.get("[data-reference='r2'] [data-action='more']").element,
        );

        await view.setProps({ references: [reference(2)] });
        await view.get("[data-action='more']").trigger("click");
        await view.vm.$nextTick();
        const remove = view.get("[data-action='remove']");
        await view.setProps({ references: [] });
        await remove.trigger("click");
        await view.vm.$nextTick();
        expect(document.activeElement).toBe(
            view.get("[data-action='add']").element,
        );
    });

    it("renders the menu as a manual popover, shown in the top layer", async () => {
        const show = vi.fn();
        (HTMLElement.prototype as { showPopover?: () => void }).showPopover =
            show;
        try {
            const view = mountLegend([reference(1)]);
            await view.get("[data-action='more']").trigger("click");
            await view.vm.$nextTick();
            expect(view.get("[role='menu']").attributes("popover")).toBe(
                "manual",
            );
            expect(show).toHaveBeenCalledTimes(1);
        } finally {
            delete (HTMLElement.prototype as { showPopover?: () => void })
                .showPopover;
        }
    });

    it("opens the menu above its button when there is no room below", async () => {
        const view = mountLegend([reference(1)]);
        const button = view.get("[data-action='more']").element;
        button.getBoundingClientRect = () =>
            ({
                left: 100,
                right: 130,
                top: window.innerHeight - 40,
                bottom: window.innerHeight - 10,
                width: 30,
            }) as DOMRect;
        const proto = HTMLElement.prototype;
        Object.defineProperty(proto, "scrollHeight", {
            configurable: true,
            get: () => 120,
        });
        Object.defineProperty(proto, "offsetWidth", {
            configurable: true,
            get: () => 176,
        });
        try {
            await button.dispatchEvent(
                new MouseEvent("click", { bubbles: true }),
            );
            await view.vm.$nextTick();
            await view.vm.$nextTick();
            const top = parseFloat(
                (view.get("[role='menu']").element as HTMLElement).style
                    .insetBlockStart,
            );
            expect(top).toBeLessThan(window.innerHeight - 40);
            expect(top).toBe(window.innerHeight - 40 - 4 - 120);
        } finally {
            delete (proto as { scrollHeight?: number }).scrollHeight;
            delete (proto as { offsetWidth?: number }).offsetWidth;
        }
    });

    it("keeps the menu keyboard: arrows move, Escape closes and returns the focus", async () => {
        const view = mountLegend([reference(1)]);
        const more = view.get("[data-action='more']");
        await more.trigger("click");
        await view.vm.$nextTick();
        const items = view.findAll("[role='menuitem']");
        expect(document.activeElement).toBe(items[0].element);
        await view
            .get("[role='menu']")
            .trigger("keydown", { key: "ArrowDown" });
        expect(document.activeElement).toBe(items[1].element);
        await view.get("[role='menu']").trigger("keydown", { key: "Escape" });
        expect(view.find("[role='menu']").exists()).toBe(false);
        expect(document.activeElement).toBe(more.element);
    });

    describe("with the menu in the top layer", () => {
        function withPopover<T>(run: () => Promise<T>): Promise<T> {
            const proto = HTMLElement.prototype as {
                showPopover?: () => void;
                hidePopover?: () => void;
            };
            proto.showPopover = vi.fn();
            proto.hidePopover = vi.fn();
            return run().finally(() => {
                delete proto.showPopover;
                delete proto.hidePopover;
            });
        }

        async function openMenu(view: VueWrapper, id = 0) {
            await view.findAll("[data-action='more']")[id].trigger("click");
            await view.vm.$nextTick();
            await view.vm.$nextTick();
        }

        it("closes on a press outside the menu", () =>
            withPopover(async () => {
                const view = mountLegend([reference(1)]);
                await openMenu(view);
                expect(view.find("[role='menu']").exists()).toBe(true);
                document.body.dispatchEvent(
                    new Event("pointerdown", { bubbles: true }),
                );
                await view.vm.$nextTick();
                expect(view.find("[role='menu']").exists()).toBe(false);
            }));

        it("moves the focus to the next entry's menu button after Remove", () =>
            withPopover(async () => {
                const view = mountLegend([reference(1), reference(2)]);
                await openMenu(view);
                await view.get("[data-action='remove']").trigger("click");
                await view.vm.$nextTick();
                await view.vm.$nextTick();
                expect(view.find("[role='menu']").exists()).toBe(false);
                expect(document.activeElement).toBe(
                    view.get('[data-reference="r2"] [data-action="more"]')
                        .element,
                );
            }));

        it("puts the focus in the name field after Rename", () =>
            withPopover(async () => {
                const view = mountLegend([reference(1)]);
                await openMenu(view);
                await view.get("[data-action='rename']").trigger("click");
                await view.vm.$nextTick();
                await view.vm.$nextTick();
                expect(view.find("[role='menu']").exists()).toBe(false);
                expect(document.activeElement).toBe(
                    view.get("[data-action='rename-input']").element,
                );
            }));

        it("places the menu again when the window is resized", () =>
            withPopover(async () => {
                const view = mountLegend([reference(1)]);
                const button = view.get("[data-action='more']").element;
                let top = 100;
                button.getBoundingClientRect = () =>
                    ({
                        left: 100,
                        right: 130,
                        top,
                        bottom: top + 30,
                        width: 30,
                    }) as DOMRect;
                await openMenu(view);
                const menu = view.get("[role='menu']").element as HTMLElement;
                const before = menu.style.insetBlockStart;
                top = 200;
                window.dispatchEvent(new Event("resize"));
                await view.vm.$nextTick();
                expect(menu.style.insetBlockStart).not.toBe(before);
            }));

        it("closes when its button scrolls out of sight", () =>
            withPopover(async () => {
                let report: IntersectionObserverCallback = () => undefined;
                vi.stubGlobal(
                    "IntersectionObserver",
                    class {
                        constructor(callback: IntersectionObserverCallback) {
                            report = callback;
                        }
                        observe() {}
                        disconnect() {}
                    },
                );
                try {
                    const view = mountLegend([reference(1)]);
                    await openMenu(view);
                    report(
                        [
                            {
                                isIntersecting: false,
                            } as IntersectionObserverEntry,
                        ],
                        {} as IntersectionObserver,
                    );
                    await view.vm.$nextTick();
                    expect(view.find("[role='menu']").exists()).toBe(false);
                } finally {
                    vi.unstubAllGlobals();
                }
            }));
    });
});
