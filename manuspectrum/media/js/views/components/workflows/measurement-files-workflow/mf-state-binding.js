import ko from "knockout";

/**
 * `mfState: "none" | "some" | "all"` on a checkbox: checked for `all`,
 * indeterminate for `some`. Shared by steps 2 and 3.
 */
ko.bindingHandlers.mfState = {
    update: (element, valueAccessor) => {
        const state = ko.unwrap(valueAccessor());
        element.checked = state === "all";
        element.indeterminate = state === "some";
    },
};
