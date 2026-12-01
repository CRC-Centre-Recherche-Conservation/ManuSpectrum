/**
 * `mfModal: close` on a `<dialog>` of the measurement workflow: opens it with
 * `showModal()` (inert page behind, focus kept inside), calls `close` on
 * Escape and on a click on the backdrop, and, once the dialog leaves the page,
 * closes it and gives the focus back to the element named by
 * `modalOpener` (observable or plain element), else to the one that had the
 * focus when the dialog opened.
 */
import ko from "knockout";

ko.bindingHandlers.mfModal = {
    init: (element, valueAccessor, allBindings) => {
        const opener =
            ko.unwrap(allBindings.get("modalOpener")) || document.activeElement;
        const close = () => valueAccessor()();
        const onCancel = (event) => {
            event.preventDefault();
            close();
        };
        const onClick = (event) => {
            if (event.target === element) close();
        };
        element.addEventListener("cancel", onCancel);
        element.addEventListener("click", onClick);
        element.showModal();
        ko.utils.domNodeDisposal.addDisposeCallback(element, () => {
            element.removeEventListener("cancel", onCancel);
            element.removeEventListener("click", onClick);
            if (element.open) element.close();
            if (opener && opener.isConnected) opener.focus();
        });
    },
};
