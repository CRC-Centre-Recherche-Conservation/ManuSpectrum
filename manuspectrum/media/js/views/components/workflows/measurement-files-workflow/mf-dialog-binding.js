/**
 * `mfDialog: close` on the backdrop of the display menu: Escape calls `close`
 * and Tab stays inside the menu. Focus is the element's own `hasFocus`.
 */
import ko from "knockout";
import { tabTarget } from "utils/measurement-files/review-step";

const FOCUSABLE =
    'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])';

ko.bindingHandlers.mfDialog = {
    init: (element, valueAccessor) => {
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
            element.removeEventListener("keydown", onKeydown);
        });
    },
};
