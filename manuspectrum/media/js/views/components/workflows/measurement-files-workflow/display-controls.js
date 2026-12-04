/**
 * The display choice of a files list, shared by the Review step of « Fichiers
 * de mesure » and the files panel of « Campagne d'analyses »: the XY renderer
 * list, the display menu, the create panel and the preview of a file. The host
 * owns the decisions and the rows: it gives `perform`, `targets` and `allRows`.
 */
import ko from "knockout";
import { t } from "utils/i18n";
import {
    applyParams,
    savedConfigId,
} from "utils/measurement-files/display-step";
import { getRendererConfig, invalidate } from "utils/renderer-cache";
import { XY_RENDERER_ID } from "views/components/plugins/importer-configuration";

/**
 * @param {object} options
 * @param {Function} options.perform `(action, ids, params) => Promise<{ok, text?}>`, the host's decision call
 * @param {Function} options.targets `(rows) => rows` the display may be applied to (a CSV, not locked)
 * @param {Function} options.allRows `() => rows` of the whole list, for « used in this batch »
 * @param {Function} options.previewOf `(id) => Promise` the preview answer of a file
 * @param {Function} options.setError `(text) => void` shows an error on the host's screen
 * @param {Function} options.isDisposed `() => boolean`
 * @param {boolean} [options.restoreTechnique] false: the menu does not offer to restore the technique's display
 *
 * Returns the observables the templates bind (`configs`, `displayAvailable`,
 * `menu`, `createPanel`, `openPreview`) and `loadConfigs()`,
 * `chooseDisplay(rows, event)`, `openCreate(rows, name)`,
 * `togglePreview(row)`, `closePreview(row, event)`,
 * `previewParams(row, canChange)` and `clearPreviews()`.
 */
export const createDisplayControls = ({
    perform,
    targets,
    allRows,
    previewOf,
    setError,
    isDisposed,
    restoreTechnique = true,
}) => {
    const self = {};
    const previews = new Map();
    const idsOf = (rows) => rows.map((row) => row.id);

    self.configs = ko.observableArray([]);
    self.displayAvailable = ko.observable(false);
    self.menu = ko.observable(null);
    self.createPanel = ko.observable(null);
    self.openPreview = ko.observable(null);

    self.loadConfigs = async () => {
        const answer = await getRendererConfig(XY_RENDERER_ID);
        if (isDisposed()) return;
        self.configs(answer.configs || []);
        self.displayAvailable(true);
    };

    const refreshConfigs = () => {
        invalidate(XY_RENDERER_ID);
        return self.loadConfigs();
    };

    const applySaved = async (rows, saved) => {
        const id = savedConfigId(saved);
        if (!id) return;
        try {
            await refreshConfigs();
        } catch {
            setError(
                t("mfDisplaysFailed", "The displays could not be loaded."),
            );
            return;
        }
        await perform("apply_display", idsOf(rows), applyParams(id));
    };

    self.openCreate = (rows, name) => {
        self.menu(null);
        self.createPanel({
            initialName: name,
            count: rows.length,
            onSaved: (saved) => applySaved(rows, saved),
            onClose: () => self.createPanel(null),
        });
    };

    self.chooseDisplay = (rows, event) => {
        const chosen = targets(rows);
        if (!chosen.length || !self.displayAvailable()) return;
        const trigger = event && event.currentTarget;
        self.createPanel(null);
        self.menu({
            configs: self.configs(),
            rows: chosen,
            tableRows: allRows(),
            restoreTechnique,
            trigger,
            onApply: (choice) =>
                perform("apply_display", idsOf(chosen), applyParams(choice)),
            onCreate: (name) => self.openCreate(chosen, name),
            onClose: () => self.menu(null),
        });
    };

    self.togglePreview = (row) =>
        self.openPreview(self.openPreview() === row.id ? null : row.id);

    /**
     * The Close button goes with the preview: the focus returns to the row's
     * eye, which sits in the row above a table's detail row or, in a list, is
     * the one expandable button of the same item.
     */
    self.closePreview = (row, event) => {
        const detail = event.target.closest("tr");
        const eye = detail
            ? detail.previousElementSibling?.querySelector(".mf-eye")
            : event.target
                  .closest(".mf-pk-item")
                  ?.querySelector("[aria-expanded]");
        self.openPreview(null);
        eye?.focus();
    };

    const previewAnswer = (id) => {
        if (!previews.has(id)) {
            previews.set(
                id,
                previewOf(id).catch((error) => {
                    previews.delete(id);
                    throw error;
                }),
            );
        }
        return previews.get(id);
    };

    self.previewParams = (row, canChange) => ({
        load: () => previewAnswer(row.id),
        row,
        configs: self.configs(),
        canChange,
        onChoose: (event) => self.chooseDisplay([row], event),
        onCreate: () => self.openCreate([row], ""),
    });

    self.clearPreviews = () => previews.clear();

    return self;
};
