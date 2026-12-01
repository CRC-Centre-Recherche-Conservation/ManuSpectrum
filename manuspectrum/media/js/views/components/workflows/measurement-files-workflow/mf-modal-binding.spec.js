import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ko from "knockout";
import "views/components/workflows/measurement-files-workflow/mf-modal-binding";

// jsdom has the element without `showModal` and `close`.
const stubDialog = () => {
    const proto = window.HTMLDialogElement.prototype;
    proto.showModal = vi.fn(function () {
        this.open = true;
    });
    proto.close = vi.fn(function () {
        this.open = false;
    });
};

const mount = (close, opener = null) => {
    const host = document.createElement("div");
    host.innerHTML =
        '<!-- ko if: shown --><dialog data-bind="mfModal: close, modalOpener: opener"><button class="inside">in</button></dialog><!-- /ko -->';
    document.body.appendChild(host);
    const shown = ko.observable(true);
    ko.applyBindings({ shown, close, opener }, host);
    return { host, shown, dialog: () => host.querySelector("dialog") };
};

describe("mfModal", () => {
    beforeEach(() => {
        document.body.innerHTML = '<button id="opener">open</button>';
        stubDialog();
    });
    afterEach(() => {
        document.body.innerHTML = "";
    });

    it("opens with showModal", () => {
        const { dialog } = mount(vi.fn());
        expect(
            window.HTMLDialogElement.prototype.showModal,
        ).toHaveBeenCalledOnce();
        expect(dialog().open).toBe(true);
    });

    it("Escape (cancel) calls close and keeps the dialog for the owner to remove", () => {
        const close = vi.fn();
        const { dialog } = mount(close);
        const cancel = new Event("cancel", { cancelable: true });
        dialog().dispatchEvent(cancel);
        expect(cancel.defaultPrevented).toBe(true);
        expect(close).toHaveBeenCalledOnce();
        expect(dialog().open).toBe(true);
    });

    it("a backdrop click calls close and an inside click does not", () => {
        const close = vi.fn();
        const { dialog } = mount(close);
        dialog().querySelector(".inside").click();
        expect(close).not.toHaveBeenCalled();
        dialog().click();
        expect(close).toHaveBeenCalledOnce();
    });

    it("dispose closes the dialog and returns the focus", () => {
        const opener = document.getElementById("opener");
        opener.focus();
        const { shown, dialog } = mount(vi.fn());
        const node = dialog();
        opener.blur();
        shown(false);
        expect(window.HTMLDialogElement.prototype.close).toHaveBeenCalledOnce();
        expect(node.open).toBe(false);
        expect(document.activeElement).toBe(opener);
    });

    it("gives the focus back to the named opener, not to the body it opened from", () => {
        const opener = document.getElementById("opener");
        document.body.focus();
        const { shown } = mount(vi.fn(), opener);
        shown(false);
        expect(document.activeElement).toBe(opener);
    });

    it("gives no focus back to an opener that left the page", () => {
        const opener = document.getElementById("opener");
        opener.focus();
        const { shown } = mount(vi.fn());
        opener.remove();
        expect(() => shown(false)).not.toThrow();
        expect(document.activeElement).toBe(document.body);
    });

    it("stops listening once disposed", () => {
        const close = vi.fn();
        const { shown, dialog } = mount(close);
        const node = dialog();
        shown(false);
        node.click();
        node.dispatchEvent(new Event("cancel", { cancelable: true }));
        expect(close).not.toHaveBeenCalled();
    });
});
