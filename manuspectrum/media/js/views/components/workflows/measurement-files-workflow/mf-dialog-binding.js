/**
 * `mfDialog: close` on the backdrop of a dialog of the measurement workflow:
 * focus goes into the `[role="dialog"]` once it is in the page, Escape calls
 * `close`, and Tab stays inside the dialog.
 */
import ko from "knockout";
import { tabTarget } from "utils/measurement-files/review-step";

const FOCUSABLE =
    'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])';

ko.bindingHandlers.mfDialog = {
    init: (element, valueAccessor) => {
        const dialog = element.querySelector('[role="dialog"]');
        const focus = setTimeout(() => dialog && dialog.focus(), 0);
        const onKeydown = (event) => {
            if (event.key === "Escape") {
                event.stopPropagation();
                event.preventDefault();
                valueAccessor()();
                return;
            }
            if (event.key !== "Tab") return;
            const items = [...element.querySelectorAll(FOCUSABLE)];
            const target = tabTarget(
                items.length,
                items.indexOf(document.activeElement),
                event.shiftKey,
            );
            if (target === null) return;
            event.preventDefault();
            items[target].focus();
        };
        element.addEventListener("keydown", onKeydown);
        ko.utils.domNodeDisposal.addDisposeCallback(element, () => {
            clearTimeout(focus);
            element.removeEventListener("keydown", onKeydown);
        });
    },
};
