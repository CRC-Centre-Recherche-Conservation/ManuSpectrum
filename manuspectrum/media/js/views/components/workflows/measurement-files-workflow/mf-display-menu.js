/**
 * Measurement files workflow: the display menu of the Review step.
 *
 * One instance, used by a row, the bulk bar and the preview. Params:
 * `configs` (the XY renderer list), `rows` (the files it applies to),
 * `tableRows` (the whole table, for « used in this batch »), `trigger` (the
 * element focus returns to and the menu is placed under), `onApply(choice)`
 * resolving to `{ok, text}` (`choice` is `"technique"` or a configuration
 * id), `onCreate(name)`, `onClose`.
 */
import ko from "knockout";
import { t, tv } from "utils/i18n";
import {
    displayGroups,
    flatOptions,
    menuPosition,
    moveActive,
} from "utils/measurement-files/displays";
import {
    MENU_SIZE,
    groupHeading,
    menuHeading,
    menuInputs,
    optionChoice,
} from "utils/measurement-files/display-step";
import "views/components/workflows/measurement-files-workflow/mf-dialog-binding";
import mfMenuTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-display-menu.htm";

ko.bindingHandlers.mfAutofocus = {
    init: (element) => {
        const timer = setTimeout(() => element.focus(), 0);
        ko.utils.domNodeDisposal.addDisposeCallback(element, () =>
            clearTimeout(timer),
        );
    },
};

const viewModel = function (params) {
    const self = this;
    const inputs = menuInputs({
        configs: params.configs,
        rows: params.rows,
        tableRows: params.tableRows,
    });
    const anchor = params.trigger
        ? params.trigger.getBoundingClientRect()
        : { top: 0, bottom: 0, left: 0 };
    const place = menuPosition(anchor, MENU_SIZE, {
        width: window.innerWidth,
        height: window.innerHeight,
    });
    const uid = Math.random().toString(36).slice(2);

    this.listId = `mf-dmenu-list-${uid}`;
    this.position = { top: `${place.top}px`, left: `${place.left}px` };
    this.heading = menuHeading(params.rows.length);
    this.q = ko.observable("");
    this.othersOpen = ko.observable(false);
    this.active = ko.observable(0);
    this.applying = ko.observable(false);
    this.error = ko.observable(null);

    const groups = ko.pureComputed(() =>
        displayGroups({
            configs: params.configs,
            techniquePreset: inputs.techniquePreset,
            usedIds: inputs.usedIds,
            fileFamily: inputs.fileFamily,
            query: self.q(),
            othersOpen: self.othersOpen(),
        }),
    );
    const options = ko.pureComputed(() => flatOptions(groups()));

    this.lines = ko.pureComputed(() => {
        let index = 0;
        return groups().map((group) => ({
            key: group.key,
            heading: groupHeading(group, inputs.fileFamily),
            foldable: group.key === "others" && !self.q().trim(),
            folded: group.folded,
            options: group.folded
                ? []
                : group.options.map((option) => {
                      const at = index++;
                      return {
                          index: at,
                          id: `mf-dmenu-opt-${uid}-${at}`,
                          name: option.name,
                          choice: optionChoice(group.key, option),
                          current:
                              group.key === "technique"
                                  ? inputs.techniqueCurrent ||
                                    option.configid === inputs.currentId
                                  : option.configid === inputs.currentId,
                          auto: group.key === "technique",
                      };
                  }),
        }));
    });
    this.empty = ko.pureComputed(
        () => Boolean(self.q().trim()) && !groups().length,
    );
    this.emptyText = ko.pureComputed(() =>
        tv("mfDisplayMenuEmpty", "No display for “{query}”", {
            query: self.q().trim(),
        }),
    );
    this.activeId = ko.pureComputed(() => {
        const at = options().length ? self.active() : -1;
        return at < 0 ? null : `mf-dmenu-opt-${uid}-${at}`;
    });
    this.searchLabel = t("mfDisplaySearchLabel", "Search a display");

    const flat = ko.pureComputed(() =>
        self.lines().flatMap((line) => line.options),
    );
    const startAt = () =>
        Math.max(
            flat().findIndex((o) => o.current),
            0,
        );
    this.active(startAt());
    this.q.subscribe(() => self.active(0));

    const apply = async (choice) => {
        if (self.applying()) return;
        self.applying(true);
        self.error(null);
        try {
            const outcome = await params.onApply(choice);
            if (outcome && outcome.ok) params.onClose();
            else if (outcome && outcome.text) self.error(outcome.text);
        } finally {
            self.applying(false);
        }
    };
    this.choose = (option) => apply(option.choice);
    this.reset = () => apply("technique");
    this.create = () => {
        if (!self.applying()) params.onCreate(self.q().trim());
    };
    this.toggleOthers = () => self.othersOpen(!self.othersOpen());
    this.hover = (option) => self.active(option.index);

    this.keydown = (data, event) => {
        const length = options().length;
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            self.active(
                moveActive(
                    length,
                    self.active(),
                    event.key === "ArrowDown" ? 1 : -1,
                ),
            );
            return false;
        }
        if (event.key === "Enter") {
            event.preventDefault();
            const option = flat()[self.active()];
            if (option) {
                apply(option.choice);
            } else if (self.q().trim()) {
                self.create();
            }
            return false;
        }
        return true;
    };
    this.close = () => params.onClose();
    this.backdrop = (data, event) => {
        if (event.target === event.currentTarget) params.onClose();
        return true;
    };

    this.dispose = () => {
        const trigger = params.trigger;
        if (trigger && trigger.isConnected) trigger.focus();
    };
};

ko.components.register("mf-display-menu", {
    viewModel: viewModel,
    template: mfMenuTemplate,
});

export default viewModel;
