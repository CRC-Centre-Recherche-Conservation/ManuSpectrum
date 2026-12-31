/**
 * Measurement files workflow: the preview detail row of the Review step.
 *
 * Params: `load()` (resolves to the preview answer; the step memoises it
 * until the run is re-read), `row` (the table row), `configs` (the XY renderer
 * list, an array), `canChange` (the display may be changed), `onChoose(event)`
 * and `onCreate(event)` (open the shared display menu or the create panel for
 * this row). Nothing is requested before the component exists: the eye opens it.
 */
import ko from "knockout";
import arches from "arches";
import { t } from "utils/i18n";
import { displayCell } from "utils/measurement-files/display-step";
import { errorText } from "utils/measurement-files/messages";
import {
    descriptionOf,
    factsView,
    firstLanguage,
    plotOf,
    previewConfig,
    previewNote,
    warningText,
} from "utils/measurement-files/preview-view";
import { csvExcerpt } from "utils/measurement-files/preview";
import {
    languageCodes,
    languageLabel,
} from "utils/measurement-files/reference";
import "bindings/plotly";
import mfPreviewTemplate from "templates/views/components/workflows/measurement-files-workflow/mf-file-preview.htm";

const TITLE_SIZE = 15;
const AXIS_SIZE = 13;

const chartConfig = (plot, title) => ({
    traces: ko.observable(plot.traces),
    title: ko.observable(title),
    titleSize: ko.observable(TITLE_SIZE),
    xAxisLabel: ko.observable(plot.xLabel),
    xAxisLabelSize: ko.observable(AXIS_SIZE),
    yAxisLabel: ko.observable(plot.yLabel),
    yAxisLabelSize: ko.observable(AXIS_SIZE),
    xReversed: plot.xReversed,
});

const viewModel = function (params) {
    const self = this;
    let disposed = false;

    this.loading = ko.observable(true);
    this.error = ko.observable(null);
    this.csv = ko.observable("");
    this.csvHeading = t("mfPreviewCsv", "CSV attached (new file entry)");
    this.description = ko.observable(null);
    this.language = ko.observable("en");
    this.facts = ko.observable([]);
    this.warnings = ko.observable([]);
    this.note = ko.observable("");
    this.cell = ko.observable(displayCell(params.row));
    this.plot = ko.observable(null);
    this.canChange = params.canChange;

    this.charts = ko.pureComputed(() => (self.plot() ? [self.plot()] : []));
    this.excerpt = ko.pureComputed(() => csvExcerpt(self.csv()));
    this.descriptionText = ko.pureComputed(() =>
        descriptionOf(self.description(), self.language()),
    );
    this.hasDescription = ko.pureComputed(() =>
        Boolean(self.descriptionText()),
    );
    this.languages = languageCodes().map((code) => ({
        key: code,
        label: languageLabel(code),
    }));
    this.setLanguage = (language) => self.language(language.key);
    this.choose = (data, event) => params.onChoose(event);
    this.create = (data, event) => params.onCreate(event);

    const text = () => ({
        xAxis: arches.translations && arches.translations.xAxis,
        xAxisPoint: arches.translations && arches.translations.xAxisPoint,
        yAxis: arches.translations && arches.translations.yAxis,
    });

    const load = async () => {
        try {
            const answer = await params.load();
            if (disposed) return;
            self.csv(answer.csv || "");
            self.description(answer.description || null);
            self.language(
                firstLanguage(answer.description, arches.activeLanguage),
            );
            self.facts(factsView(answer.facts));
            self.warnings((answer.warnings || []).map(warningText));
            self.cell(displayCell({ ...params.row, display: answer.display }));
            const plot = plotOf({
                csv: answer.csv,
                config: previewConfig(answer, params.configs),
                text: text(),
            });
            self.note(previewNote({ plot, row: params.row }));
            self.plot(
                plot.state === "ok"
                    ? chartConfig(
                          plot,
                          (arches.translations && arches.translations.data) ||
                              "",
                      )
                    : null,
            );
        } catch (error) {
            if (!disposed) self.error(errorText(error));
        } finally {
            if (!disposed) self.loading(false);
        }
    };

    this.dispose = () => {
        disposed = true;
    };

    load();
};

ko.components.register("mf-file-preview", {
    viewModel: viewModel,
    template: mfPreviewTemplate,
});

export default viewModel;
