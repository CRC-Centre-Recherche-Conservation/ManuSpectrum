/**
 * `mfModal: close` on a `<dialog>` of the measurement workflow: opens it with
 * `showModal()` (inert page behind, focus kept inside), calls `close` on
 * Escape and on a click on the backdrop, and, once the dialog leaves the page,
 * closes it and gives the focus back to the element that had it.
 */
import ko from "knockout";

ko.bindingHandlers.mfModal = {
    init: (element, valueAccessor) => {
        const opener = document.activeElement;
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
